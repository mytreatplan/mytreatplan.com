"""The background `finish` of an STL or case file never deletes a live object's bytes (a second
or overlapping run), and the storage sweep recovers a lost task (epic-clinical-ops 11.4,
review): re-queued after 15 minutes, given up (`refused`) after 2 hours."""
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from case_files import service as case_service
from case_files.models import CaseFile
from conftest import STORAGE_BUCKET
from mytp_core import stages
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403
from patients.tests.conftest import IN_HOUSE
from stl import service as stl_service
from stl.models import CaseStlFile
from storage import s3, sweep
from storage.models import StoredObject

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'fake_bucket')]


@pytest.fixture
def work_order(patient):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                    product_id=IN_HOUSE['medium'], stage=stages.IN_DEVELOPMENT,
                                    actor_type='system', code='TPS-1', version=3)


def make_row(kind, wo, age=timedelta(minutes=1), **extra):
    common = dict(work_order=wo, size=7, content_type='model/stl',
                  attached_at=timezone.now() - age, **extra)
    return (CaseStlFile if kind == 'stl' else CaseFile).objects.create(**common)


MODULES = {'stl': stl_service, 'case': case_service}


def finish_stubs(stubber, row_id):
    stubber.add_response('copy_object', {}, None)
    stubber.add_response('head_object', {'ContentLength': 7}, None)
    stubber.add_response('delete_object', {}, {'Bucket': STORAGE_BUCKET,
                                               'Key': f'quarantine/{row_id}'})


@pytest.mark.parametrize('kind', ['stl', 'case'])
def test_a_second_finish_is_a_no_op_and_keeps_the_objects_bytes(
        kind, work_order, stubber, monkeypatch, django_capture_on_commit_callbacks):
    row = make_row(kind, work_order)
    module = MODULES[kind]
    finish_stubs(stubber, row.pk)
    with django_capture_on_commit_callbacks(execute=True):
        assert module.finish(row.pk) == 'linked'
    deleted = []
    monkeypatch.setattr(s3, 'delete_keys', lambda keys, client=None: deleted.append(keys))
    assert module.finish(row.pk) == 'skipped'
    assert deleted == [] and StoredObject.objects.count() == 1


@pytest.mark.parametrize('kind', ['stl', 'case'])
def test_an_overlapping_run_that_finds_the_row_linked_keeps_the_live_key(
        kind, work_order, monkeypatch, django_capture_on_commit_callbacks):
    row = make_row(kind, work_order)
    module = MODULES[kind]
    new_id = module._object_id_of(row)
    deleted = []

    def copy_then_the_other_run_links(src, dst, **kwargs):
        # The other run finishes first: the object exists and the row is linked.
        obj = StoredObject.objects.create(id=new_id, purpose=module.PURPOSE, size=7,
                                          owner=work_order.patient.doctor)
        type(row).objects.filter(pk=row.pk).update(stored_object=obj)
    monkeypatch.setattr(s3, 'copy_object', copy_then_the_other_run_links)
    monkeypatch.setattr(s3, 'head_size', lambda key, client=None: 7)
    monkeypatch.setattr(s3, 'delete_keys', lambda keys, client=None: deleted.append(keys))
    with django_capture_on_commit_callbacks(execute=True):
        assert module.finish(row.pk) == 'skipped'
    assert [s3.quarantine_key(new_id)] not in deleted
    assert all(s3.quarantine_key(new_id) not in keys for keys in deleted)


@pytest.mark.parametrize('kind', ['stl', 'case'])
def test_a_refusal_after_the_row_was_linked_keeps_the_live_key(kind, work_order, monkeypatch):
    row = make_row(kind, work_order)
    module = MODULES[kind]
    new_id = module._object_id_of(row)
    obj = StoredObject.objects.create(id=new_id, purpose=module.PURPOSE, size=7,
                                      owner=work_order.patient.doctor)
    type(row).objects.filter(pk=row.pk).update(stored_object=obj)
    deleted = []
    monkeypatch.setattr(s3, 'delete_keys', lambda keys, client=None: deleted.append(keys))
    assert module._refuse(row, new_id) == 'skipped'
    assert deleted == [] and type(row).objects.get(pk=row.pk).failed_at is None


# --- The sweep recovers a lost finish task ------------------------------------------------

@pytest.mark.parametrize('kind, path', [('stl', 'stl.tasks.finish_stl_task'),
                                        ('case', 'case_files.tasks.finish_case_file_task')])
def test_the_sweep_requeues_after_15_minutes_and_gives_up_after_2_hours(
        kind, path, work_order):
    now = timezone.now()
    model = CaseStlFile if kind == 'stl' else CaseFile
    fresh = make_row(kind, work_order, age=timedelta(minutes=5))
    stuck = make_row(kind, work_order, age=timedelta(minutes=20))
    old = make_row(kind, work_order, age=timedelta(hours=3))
    gone = make_row(kind, work_order, age=timedelta(minutes=30), removed_at=now)
    linked = make_row(kind, work_order, age=timedelta(minutes=30),
                      stored_object=StoredObject.objects.create(
                          purpose='case_stl', size=7, owner=work_order.patient.doctor))
    assert sweep.recover_finishes(now) == (1, 1)
    queued = [r.args_kwargs['args'][0] for r in DBTaskResult.objects.filter(task_path=path)]
    assert queued == [str(stuck.pk)]
    assert model.objects.get(pk=old.pk).failed_at is not None
    for row in (fresh, stuck, gone, linked):
        assert model.objects.get(pk=row.pk).failed_at is None
    assert (stl_service if kind == 'stl' else case_service).state_of(
        model.objects.get(pk=old.pk)) == 'refused'
    # A second run later gives the stuck one up too and requeues nothing already failed.
    assert sweep.recover_finishes(now + timedelta(hours=3))[1] >= 1


def test_the_sweep_command_counts_the_recovery(work_order, stubber):
    from django.core.management import call_command
    import io
    make_row('stl', work_order, age=timedelta(minutes=20))
    stubber.add_response('list_objects_v2', {'IsTruncated': False},
                         {'Bucket': STORAGE_BUCKET, 'Prefix': 'quarantine/'})
    out = io.StringIO()
    call_command('sweep_storage', stdout=out)
    assert '1 STL or case file completions enqueued again' in out.getvalue()
