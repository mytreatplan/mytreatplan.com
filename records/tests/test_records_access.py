"""Staff access to records and their deletion 7 days later (epic-case-lifecycle 10.6): the
"uploaded to the maker" mark (`records.service.mark_uploaded`), the hourly deletion job
(`delete_due`, `delete_marked_records`, deploy/jobs.conf) and the patient file's two new
statuses, one test per row of the plan's matrix that lives in the portal. The remote
route is tested in integration/tests/test_remote_case_records.py. Times are moved with
`now=`; the bucket is the root conftest's botocore Stubber."""
import logging
import uuid
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from conftest import STORAGE_BUCKET
from mytp_core import jobs, stages
from patients import service as patients_service
from patients.models import StageChange, WorkOrder
from records import service
from records.models import CaseRecords
from storage import purposes, service as storage_service, tasks
from storage.models import DeletionTrace, StoredObject

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'fake_bucket')]
NAME = 'Pérez scans.zip'
STAFF = uuid.UUID('6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c')


@pytest.fixture(autouse=True)
def deletions_enqueued_at_once(monkeypatch):
    monkeypatch.setattr(storage_service, 'enqueue_on_commit',
                        lambda task, *args: task.enqueue(*args))


@pytest.fixture(autouse=True)
def purpose_registered():
    purposes.unregister(service.PURPOSE)
    service.register()
    yield


def staff():
    return patients_service.Actor('admin', STAFF)


def records_case(doctor, patient, *, state=StoredObject.CLEAN, completed=True):
    """A work order with a records file of `state`; `completed`: Records complete was done
    (the doctor's move and its history row), else still waiting for records."""
    stage = stages.PROCESSING_PRESCRIPTION if completed else stages.PENDING_REGISTERS_UPLOAD
    wo = WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage=stage,
                                  actor_type='system', version=2 if completed else 1)
    obj = StoredObject.objects.create(purpose=service.PURPOSE, uploaded_by=doctor,
                                      owner=doctor, size=3, state=state,
                                      content_type='application/zip', original_name=NAME)
    CaseRecords.objects.create(work_order=wo, stored_object=obj, actor_type='doctor',
                               actor_uuid=doctor.uid)
    if completed:
        StageChange.objects.create(work_order=wo, move=service.MOVE,
                                   from_stage=stages.PENDING_REGISTERS_UPLOAD,
                                   to_stage=stage, version=2, actor_type='doctor',
                                   actor_uuid=doctor.uid)
    return wo, obj


def statuses_on_page(doctor, patient):
    client = Client()
    client.force_login(doctor)
    page = client.get(f'/en/patients/{patient.code}/').content.decode()
    found = [part.split('"', 1)[0] for part in page.split('data-records-status="')[1:]]
    return found, page


def expect_object_deleted(stubber, obj):
    for key in (f'quarantine/{obj.pk}', f'clean/{obj.pk}'):
        stubber.add_response('delete_object', {}, {'Bucket': STORAGE_BUCKET, 'Key': key})


def run_deletion_tasks():
    """Run the enqueued storage deletion tasks (as the worker would)."""
    results = []
    for row in DBTaskResult.objects.filter(task_path__endswith='delete_object_task'):
        results.append(tasks.delete_object_task.call(*row.args_kwargs['args']))
    return results


# --- The mark ---------------------------------------------------------------------------

def test_staff_mark_a_clean_file_and_the_page_shows_the_deletion_date(doctor, patient):
    wo, _obj = records_case(doctor, patient)
    before = timezone.now()
    marked = service.mark_uploaded(wo, 2, staff(), role='clinical_manager')
    assert marked.version == 3
    row = CaseRecords.objects.get()
    assert row.marked_at >= before and row.marked_by_uuid == STAFF
    assert row.marked_by_role == 'clinical_manager' and row.deleted_at is None
    assert service.delete_after(row) == row.marked_at + timedelta(days=7)
    wo.refresh_from_db()
    assert (wo.version, wo.actor_type, wo.actor_uuid) == (3, 'admin', STAFF)
    # No stage change and no history row: the mark is not a move.
    assert wo.stage == stages.PROCESSING_PRESCRIPTION
    assert StageChange.objects.filter(work_order=wo).count() == 1
    found, page = statuses_on_page(doctor, patient)
    day = timezone.localtime(row.marked_at + timedelta(days=7)).date()
    assert found == ['queued'] and 'Queued for deletion on' in page
    assert f'data-records-date="{day.isoformat()}"' in page


@pytest.mark.parametrize('completed, state', [
    (False, StoredObject.CLEAN),          # still in pending_registers_upload
    (True, StoredObject.QUARANTINE),
    (True, StoredObject.REJECTED),
])
def test_the_mark_is_refused_too_early_or_without_a_clean_file(doctor, patient, completed,
                                                                state):
    wo, _obj = records_case(doctor, patient, state=state, completed=completed)
    with pytest.raises(service.NotMarkable):
        service.mark_uploaded(wo, wo.version, staff(), role='clinical_manager')
    row = CaseRecords.objects.get()
    assert row.marked_at is None and row.marked_by_uuid is None
    version = wo.version
    wo.refresh_from_db()
    assert wo.version == version


def test_the_mark_is_refused_for_a_file_being_deleted_or_gone(doctor, patient):
    wo, obj = records_case(doctor, patient)
    StoredObject.objects.filter(pk=obj.pk).update(delete_requested_at=timezone.now())
    with pytest.raises(service.NotMarkable):
        service.mark_uploaded(wo, 2, staff())
    CaseRecords.objects.update(stored_object=None)
    with pytest.raises(service.NotMarkable):
        service.mark_uploaded(wo, 2, staff())
    assert not CaseRecords.objects.filter(marked_at__isnull=False).exists()


def test_the_mark_without_records_is_refused(doctor, patient):
    wo = WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                  stage=stages.PROCESSING_PRESCRIPTION, actor_type='system')
    with pytest.raises(service.NotMarkable):
        service.mark_uploaded(wo, 1, staff())


def test_a_stale_version_marks_nothing(doctor, patient):
    wo, _obj = records_case(doctor, patient)
    with pytest.raises(patients_service.StaleVersion) as stale:
        service.mark_uploaded(wo, 1, staff())
    assert stale.value.current == 2
    assert CaseRecords.objects.get().marked_at is None


def test_marking_again_changes_nothing(doctor, patient):
    wo, _obj = records_case(doctor, patient)
    service.mark_uploaded(wo, 2, staff(), role='clinical_manager')
    first = CaseRecords.objects.get()
    other = patients_service.Actor('admin', uuid.uuid4())
    for version in (3, 2):        # the current version, and the one read before the mark
        again = service.mark_uploaded(wo, version, other, role='sysadmin')
        assert again.version == 3
    row = CaseRecords.objects.get()
    assert (row.marked_at, row.marked_by_uuid, row.marked_by_role) == (
        first.marked_at, STAFF, 'clinical_manager')


@pytest.mark.parametrize('actor', [
    patients_service.SYSTEM_ACTOR, patients_service.Actor('doctor', uuid.uuid4()), None])
def test_only_an_admin_actor_marks(doctor, patient, actor):
    wo, _obj = records_case(doctor, patient)
    with pytest.raises(patients_service.InvalidActor):
        service.mark_uploaded(wo, 2, actor)
    assert CaseRecords.objects.get().marked_at is None


def test_the_doctor_still_has_no_download(doctor, patient):
    _wo, obj = records_case(doctor, patient)
    assert not purposes.may_download(purposes.get(service.PURPOSE), doctor, obj)
    with pytest.raises(storage_service.DownloadRefused):
        storage_service.download_url(obj, doctor, 'doctor_view')


# --- The deletion job -------------------------------------------------------------------

def test_the_job_before_7_days_deletes_nothing(doctor, patient):
    wo, obj = records_case(doctor, patient)
    service.mark_uploaded(wo, 2, staff())
    row = CaseRecords.objects.get()
    assert service.delete_due(now=row.marked_at + timedelta(days=6, hours=23)) == 0
    obj.refresh_from_db()
    assert obj.delete_requested_at is None
    assert CaseRecords.objects.get().deleted_at is None
    assert not DBTaskResult.objects.exists()


def test_the_job_after_7_days_deletes_the_file_and_leaves_the_trace(
        doctor, patient, stubber, caplog):
    caplog.set_level(logging.DEBUG)
    wo, obj = records_case(doctor, patient)
    service.mark_uploaded(wo, 2, staff(), role='clinical_manager')
    marked_at = CaseRecords.objects.get().marked_at
    later = marked_at + timedelta(days=7)
    assert service.delete_due(now=later) == 1
    row = CaseRecords.objects.get()
    assert row.deleted_at == later
    obj.refresh_from_db()
    assert obj.delete_requested_at is not None
    (task,) = DBTaskResult.objects.filter(task_path__endswith='delete_object_task')
    args = task.args_kwargs['args']
    # Only the object's UUID, the system and the patient's code go into the task.
    assert args == [str(obj.pk), 'system', '', 1, patient.code]
    expect_object_deleted(stubber, obj)
    assert run_deletion_tasks() == ['deleted']
    assert not StoredObject.objects.filter(pk=obj.pk).exists()
    trace = DeletionTrace.objects.get(object_id=obj.pk)
    assert (trace.actor_type, trace.actor_uuid, trace.patient_code) == (
        'system', None, patient.code)
    assert trace.deleted_at is not None
    assert not any(NAME in str(getattr(trace, f.attname))
                   for f in DeletionTrace._meta.concrete_fields)
    # The row stays, with the mark, after the object went (SET_NULL).
    row.refresh_from_db()
    assert row.stored_object is None and row.marked_by_uuid == STAFF
    found, page = statuses_on_page(doctor, patient)
    assert found == ['deleted'] and 'Deleted on' in page
    day = timezone.localtime(later).date()
    assert f'data-records-date="{day.isoformat()}"' in page
    assert NAME not in caplog.text and 'Pérez' not in caplog.text


def test_the_job_twice_does_nothing_more(doctor, patient):
    wo, _obj = records_case(doctor, patient)
    service.mark_uploaded(wo, 2, staff())
    later = CaseRecords.objects.get().marked_at + timedelta(days=8)
    assert service.delete_due(now=later) == 1
    assert service.delete_due(now=later + timedelta(days=1)) == 0
    assert CaseRecords.objects.get().deleted_at == later
    assert DBTaskResult.objects.filter(task_path__endswith='delete_object_task').count() == 1


def test_the_job_leaves_unmarked_files(doctor, patient):
    records_case(doctor, patient)
    assert service.delete_due(now=timezone.now() + timedelta(days=365)) == 0
    assert StoredObject.objects.get().delete_requested_at is None


def test_the_command_and_its_hourly_job(doctor, patient):
    wo, _obj = records_case(doctor, patient)
    service.mark_uploaded(wo, 2, staff())
    CaseRecords.objects.update(marked_at=timezone.now() - timedelta(days=7, minutes=1))
    out = StringIO()
    call_command('delete_marked_records', stdout=out)
    assert out.getvalue().strip() == 'delete_marked_records: 1 records files deleted'
    assert CaseRecords.objects.get().deleted_at is not None
    from pathlib import Path
    deploy = Path(__file__).resolve().parents[2] / 'deploy'
    job = jobs.load_jobs(deploy / 'jobs.conf')['deleterecords']
    assert (job.command, job.args, job.schedule, job.sites) == (
        'delete_marked_records', (), '*-*-* *:50:00 UTC', ())
    assert job.crontab == '50 * * * *'


# --- The page before the mark -----------------------------------------------------------

def test_the_earlier_statuses_are_unchanged_until_the_mark(doctor, patient):
    wo, _obj = records_case(doctor, patient)
    found, page = statuses_on_page(doctor, patient)
    assert found == ['waiting'] and 'Queued for deletion' not in page
    assert 'data-records-date' not in page


def test_the_statuses_in_spanish(doctor, patient):
    wo, _obj = records_case(doctor, patient)
    service.mark_uploaded(wo, 2, staff())
    client = Client()
    client.force_login(doctor)
    page = client.get(f'/es/patients/{patient.code}/').content.decode()
    assert 'Se eliminará el' in page
    service.delete_due(now=CaseRecords.objects.get().marked_at + timedelta(days=7))
    page = client.get(f'/es/patients/{patient.code}/').content.decode()
    assert 'Eliminado el' in page
