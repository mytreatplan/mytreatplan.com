"""A case's STL files on the admin site (epic-case-lifecycle 10.9; mytp_core 0.38.0, resource
`case_stl`): the signed start, complete and remove writes and the list, with the plan's
matrix (the roles, the wrong case, the wrong size, the replay of a start), the scan result
in the list, the sweep keeping a linked file, and no patient or file name in an answer or a
log line (AD-23). The admin site is played by its signing key (a fixed, non-secret test
seed); the bucket is a botocore Stubber (a presigned URL is computed locally); no test
reaches the network."""
import logging
import uuid
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from conftest import STORAGE_BUCKET, expect_get, expect_promotion, expect_rejection
from integration.models import RemoteAccess, RemoteWrite
from integration.tests.snapshot_rows import ADMIN
from mytp_core import interface, stages
from mytp_core.contracts import CaseStlData, RemoteRecord
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)
from patients.tests.conftest import IN_HOUSE, VO_ONE
from stl import service
from stl.models import CaseStlFile
from storage import purposes, s3, sweep, tasks
from storage import service as storage_service
from storage.models import DeletionTrace, StoredObject

pytestmark = [pytest.mark.django_db,
              pytest.mark.usefixtures('portal_urls', 'admin_site', 'fake_bucket')]

URL = '/api/v1/remote/case-stl'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
OTHER = '0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d'
FIELDS = ['complete_upload', 'files', 'remove', 'start_upload', 'upload']
START = {'start_upload': {'size': 7, 'content_type': 'model/stl'}}
VIRUS = b'stream: Win.Test.EICAR_HDB-1 FOUND\0'


@pytest.fixture
def admin_site(interface_settings):
    interface_settings.INTERFACE_ADMIN_SITE = 'admindev'
    return interface_settings


@pytest.fixture(autouse=True)
def deletions_enqueued_at_once(monkeypatch):
    monkeypatch.setattr(storage_service, 'enqueue_on_commit',
                        lambda task, *args: task.enqueue(*args))


@pytest.fixture(autouse=True)
def purpose_registered():
    purposes.unregister(service.PURPOSE)
    service.register()
    yield


@pytest.fixture
def client():
    return Client()


def make_case(patient, *, product=IN_HOUSE['medium'], stage=stages.IN_DEVELOPMENT,
              assignee=None):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                    product_id=product, stage=stage, actor_type='system',
                                    code='TPS-1', version=3, assignee_uuid=assignee)


@pytest.fixture
def case(patient):
    return make_case(patient)


def scope(role='clinical_manager', sub=ME, regions=('ae', 'eu')):
    return {'sub': sub, 'role': role, 'regions': list(regions)}


def _headers(method, url, raw, extra):
    token = interface.sign_request(method, url, raw, audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=extra)
    return {'HTTP_AUTHORIZATION': interface.authorization_header(token),
            'REMOTE_ADDR': '203.0.113.9', 'HTTP_USER_AGENT': 'mytp-admindev-test'}


def read(client, wo, **kwargs):
    url = f'{URL}?id={wo.pk}'
    return client.get(url, **_headers('GET', url, b'', scope(**kwargs)))


def body(wo, changes, expected=None, key=None):
    wo.refresh_from_db()
    return {'idempotency_key': key or str(uuid.uuid4()),
            'expected_version': wo.version if expected is None else expected,
            'object_id': str(wo.pk), 'changes': changes}


def post(client, request, **kwargs):
    raw = interface.json_body(request)
    return client.generic('POST', URL, raw, content_type='application/json',
                          **_headers('POST', URL, raw, scope(**kwargs)))


def rows(**filters):
    return list(RemoteAccess.objects.filter(**filters).order_by('at', 'id'))


def head(stubber, row_id, size):
    stubber.add_response('head_object', {'ContentLength': size},
                         {'Bucket': STORAGE_BUCKET, 'Key': f'quarantine/{row_id}'})


def expect_copy(stubber, row_id):
    """The completion's server-side copy to the new object's key, then (after commit) the
    deletion of the upload key."""
    stubber.add_response('copy_object', {}, None)
    stubber.add_response('delete_object', {}, {'Bucket': STORAGE_BUCKET,
                                               'Key': f'quarantine/{row_id}'})


def stored_of(row_id):
    return CaseStlFile.objects.get(pk=row_id).stored_object


def started(client, wo, **kwargs):
    answer = post(client, body(wo, START), **kwargs)
    assert answer.status_code == 200, answer.content
    return answer.json()['data']['upload']


def attached(client, wo, stubber, capture, size=7):
    """A file started and completed: its object uuid."""
    upload = started(client, wo)
    head(stubber, upload['object_id'], size)
    expect_copy(stubber, upload['object_id'])
    with capture(execute=True):
        response = post(client, body(wo, {'complete_upload': upload['object_id']}))
    assert response.status_code == 200, response.content
    return upload['object_id']


def scan(stubber, fake_clamd, object_id, data, reply, capture):
    obj = stored_of(object_id)
    fake_clamd.reply = reply
    expect_get(stubber, obj, data)
    if reply == b'stream: OK\0':
        expect_promotion(stubber, obj)
    else:
        expect_rejection(stubber, obj)
    with capture(execute=True):
        return tasks.scan_object_task.call(str(obj.pk))


def run_deletions():
    for row in DBTaskResult.objects.filter(task_path__endswith='delete_object_task'):
        assert tasks.delete_object_task.call(*row.args_kwargs['args']) == 'deleted'


# --- Start ------------------------------------------------------------------------------

def test_a_clinical_manager_starts_an_upload_and_gets_a_15_minute_put_url(
        client, case, caplog):
    caplog.set_level(logging.DEBUG)
    before = timezone.now()
    response = post(client, body(case, START))
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    assert answer['fields'] == FIELDS and answer['version'] == 3
    data = CaseStlData.model_validate(answer['data'])
    assert data.files is None
    row = CaseStlFile.objects.get()
    assert row.pk == data.upload.object_id
    assert (row.size, row.content_type, str(row.started_by_uuid), row.started_by_role) == (
        7, 'model/stl', ME, 'clinical_manager')
    assert row.stored_object is None and row.attached_at is None
    url = urlsplit(data.upload.url)
    query = parse_qs(url.query)
    assert url.path == f'/quarantine/{row.pk}' and query['X-Amz-Expires'] == ['900']
    signed = query['X-Amz-SignedHeaders'][0].split(';')
    assert 'content-length' in signed and 'content-type' in signed
    assert before + timedelta(minutes=14) <= data.upload.expires_at <= (
        timezone.now() + timedelta(minutes=15))
    assert not StoredObject.objects.exists()
    case.refresh_from_db()
    assert case.version == 3
    assert [(r.operation, r.outcome, r.access_reason) for r in rows()] == [
        ('write', 'granted', 'write:start_upload')]
    # AD-23: no patient name, code or file name anywhere.
    for secret in ('Pérez', patient_name(case), 'Ana'):
        assert secret not in response.content.decode() and secret not in caplog.text


def patient_name(case):
    return case.patient.code


def test_a_replay_of_the_same_start_gets_the_stored_answer_with_its_url(client, case):
    request = body(case, START)
    first = post(client, request).json()
    again = post(client, request)
    assert again.status_code == 200
    assert again.json() == first
    assert CaseStlFile.objects.count() == 1 and RemoteWrite.objects.count() == 1
    assert [r.access_reason for r in rows()] == ['write:start_upload', 'replay:start_upload']


def test_a_read_lists_nothing_for_a_started_upload(client, case):
    started(client, case)
    response = read(client, case)
    assert response.status_code == 200
    answer = response.json()
    assert answer['fields'] == FIELDS and answer['data']['files'] == []
    assert CaseStlData.model_validate(answer['data']).upload is None


@pytest.mark.parametrize('product, stage', [
    (VO_ONE['medium'], stages.IN_DEVELOPMENT),        # a VirtuaOrtho case
    (IN_HOUSE['medium'], stages.PENDING_REGISTERS_UPLOAD),   # a stage that takes no files
    (IN_HOUSE['medium'], stages.CANCELLED),
    (None, stages.IN_DEVELOPMENT),
])
def test_the_wrong_case_gives_409_and_creates_nothing(client, patient, product, stage):
    wo = make_case(patient, product=product, stage=stage)
    response = post(client, body(wo, START))
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'stale_version'
    assert not CaseStlFile.objects.exists() and not RemoteWrite.objects.exists()


@pytest.mark.parametrize('stage', [stages.IN_DEVELOPMENT, stages.PENDING_REVIEW,
                                   stages.PENDING_APPROVAL, stages.APPROVED])
def test_every_allowed_stage_takes_files(client, patient, stage):
    wo = make_case(patient, stage=stage)
    assert post(client, body(wo, START)).status_code == 200


def test_a_stale_version_is_409(client, case):
    response = post(client, body(case, START, expected=2))
    assert response.status_code == 409 and response.json()['current_version'] == 3
    assert not CaseStlFile.objects.exists()


def test_a_site_without_the_bucket_answers_503(client, case, settings):
    settings.STORAGE_BUCKET = ''
    response = post(client, body(case, START))
    assert response.status_code == 503 and response.json()['error']['code'] == 'unavailable'
    assert not CaseStlFile.objects.exists() and not RemoteWrite.objects.exists()


def test_the_changes_are_closed(client, case):
    for changes in ({}, {'start_upload': {'size': 0, 'content_type': 'model/stl'}},
                    {'start_upload': {'size': 1024 ** 3 + 1, 'content_type': 'model/stl'}},
                    {**START, 'remove': str(uuid.uuid4())}, {'files': []}):
        response = post(client, body(case, changes))
        assert response.status_code in (400, 403), changes
    assert not CaseStlFile.objects.exists()


def test_a_stale_unfinished_start_is_dropped_by_the_next_start(client, case):
    started(client, case)
    CaseStlFile.objects.update(started_at=timezone.now() - timedelta(days=2))
    old = CaseStlFile.objects.get().pk
    started(client, case)
    assert not CaseStlFile.objects.filter(pk=old).exists() and CaseStlFile.objects.count() == 1


# --- Complete ---------------------------------------------------------------------------

def test_complete_links_the_object_for_the_doctor_and_queues_the_scan(
        client, case, patient, doctor, stubber, django_capture_on_commit_callbacks):
    upload = started(client, case)
    head(stubber, upload['object_id'], 7)
    expect_copy(stubber, upload['object_id'])
    with django_capture_on_commit_callbacks(execute=True):
        response = post(client, body(case, {'complete_upload': upload['object_id']}))
    assert response.status_code == 200
    answer = response.json()
    assert answer['version'] == 4 and answer['data']['upload'] is None
    obj = StoredObject.objects.get()
    assert str(obj.pk) != upload['object_id'] and obj.purpose == 'case_stl'
    assert (obj.owner_id, obj.uploaded_by_id, obj.size, obj.state) == (
        doctor.pk, None, 7, StoredObject.QUARANTINE)
    row = CaseStlFile.objects.get()
    assert row.stored_object_id == obj.pk and row.attached_at is not None
    assert (str(row.completed_by_uuid), row.completed_by_role) == (ME, 'clinical_manager')
    case.refresh_from_db()
    assert (case.version, case.stage, case.actor_type, str(case.actor_uuid)) == (
        4, stages.IN_DEVELOPMENT, 'admin', ME)
    assert DBTaskResult.objects.filter(task_path=tasks.scan_object_task.module_path).count() == 1
    listed = read(client, case).json()['data']['files']
    assert listed == [{'object_id': upload['object_id'], 'state': 'checking', 'size': 7,
                       'attached_at': listed[0]['attached_at']}]
    assert not any(r.resource == 'stored_object' for r in rows())


def test_a_second_complete_changes_nothing(client, case, stubber,
                                           django_capture_on_commit_callbacks):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    case.refresh_from_db()
    response = post(client, body(case, {'complete_upload': object_id}))
    assert response.status_code == 200 and response.json()['version'] == 4
    assert StoredObject.objects.count() == 1


def test_a_wrong_size_is_409_nothing_is_linked_and_the_object_is_deleted(
        client, case, stubber):
    upload = started(client, case)
    head(stubber, upload['object_id'], 9)
    stubber.add_response('delete_object', {}, {
        'Bucket': STORAGE_BUCKET, 'Key': f'quarantine/{upload["object_id"]}'})
    response = post(client, body(case, {'complete_upload': upload['object_id']}))
    assert response.status_code == 409
    assert not StoredObject.objects.exists()
    assert CaseStlFile.objects.get().stored_object is None
    case.refresh_from_db()
    assert case.version == 3


def test_a_missing_object_is_409_nothing_is_linked(client, case, stubber):
    upload = started(client, case)
    stubber.add_client_error('head_object', service_error_code='404', http_status_code=404,
                             expected_params={'Bucket': STORAGE_BUCKET,
                                              'Key': f'quarantine/{upload["object_id"]}'})
    assert post(client, body(case, {'complete_upload': upload['object_id']})
                ).status_code == 409
    assert not StoredObject.objects.exists()


def test_a_bucket_error_is_503_and_applies_nothing(client, case, stubber):
    upload = started(client, case)
    stubber.add_client_error('head_object', service_error_code='500', http_status_code=500,
                             expected_params={'Bucket': STORAGE_BUCKET,
                                              'Key': f'quarantine/{upload["object_id"]}'})
    response = post(client, body(case, {'complete_upload': upload['object_id']}))
    assert response.status_code == 503
    assert not StoredObject.objects.exists() and RemoteWrite.objects.count() == 1


def test_completing_a_file_that_was_never_started_is_409(client, case):
    assert post(client, body(case, {'complete_upload': str(uuid.uuid4())})
                ).status_code == 409


def test_completing_after_the_case_left_the_allowed_stages_is_409(client, case, stubber):
    upload = started(client, case)
    request = body(case, {'complete_upload': upload['object_id']})
    WorkOrder.objects.filter(pk=case.pk).update(stage=stages.CANCELLED)
    head(stubber, upload['object_id'], 7)
    assert post(client, request).status_code == 409
    assert not StoredObject.objects.exists()


# --- The scan ---------------------------------------------------------------------------

@pytest.mark.parametrize('reply, state', [(b'stream: OK\0', 'clean'), (VIRUS, 'refused')])
def test_the_scan_decides_the_listed_state(client, case, stubber, fake_clamd,
                                           django_capture_on_commit_callbacks, reply, state):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    scan(stubber, fake_clamd, object_id, b'stl-bin', reply, django_capture_on_commit_callbacks)
    (listed,) = read(client, case).json()['data']['files']
    assert (listed['object_id'], listed['state']) == (object_id, state)


# --- Roles ------------------------------------------------------------------------------

def test_the_roles(client, patient):
    wo = make_case(patient, assignee=ME)
    assert post(client, body(wo, START), role='clinical_user').status_code == 200
    assert read(client, wo, role='clinical_user').status_code == 200
    # Another clinical user's case, and a clinical user with no case assigned.
    WorkOrder.objects.filter(pk=wo.pk).update(assignee_uuid=OTHER)
    assert post(client, body(wo, START), role='clinical_user').status_code == 403
    assert read(client, wo, role='clinical_user').status_code == 403
    WorkOrder.objects.filter(pk=wo.pk).update(assignee_uuid=None)
    assert post(client, body(wo, START), role='clinical_user').status_code == 403
    assert post(client, body(wo, START), role='sysadmin').status_code == 200
    for role in ('commercial_manager', 'financial_manager', 'commercial_regional_manager'):
        assert post(client, body(wo, START), role=role).status_code == 403
        assert read(client, wo, role=role).status_code == 403
    assert CaseStlFile.objects.count() == 2


# --- Remove -----------------------------------------------------------------------------

def test_remove_deletes_the_object_and_keeps_who_and_when(
        client, case, patient, stubber, django_capture_on_commit_callbacks):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    case.refresh_from_db()
    object_pk = StoredObject.objects.get().pk
    expect_rejection(stubber, StoredObject.objects.get())
    with django_capture_on_commit_callbacks(execute=True):
        response = post(client, body(case, {'remove': object_id}), sub=OTHER)
    assert response.status_code == 200 and response.json()['version'] == 5
    row = CaseStlFile.objects.get()
    assert (str(row.removed_by_uuid), row.removed_by_role) == (OTHER, 'clinical_manager')
    assert row.removed_at is not None
    # The object is marked at once; the task removes the bucket objects and the row.
    assert StoredObject.objects.get().delete_requested_at is not None
    assert not CaseStlFile.objects.filter(removed_at__isnull=True).exists()
    run_deletions()
    assert not StoredObject.objects.exists()
    assert CaseStlFile.objects.get().stored_object is None
    trace = DeletionTrace.objects.get()
    assert (trace.object_id, trace.patient_code, trace.actor_type) == (
        object_pk, patient.code, 'system')
    assert read(client, case).json()['data']['files'] == []


def test_removing_twice_changes_nothing(client, case, stubber,
                                        django_capture_on_commit_callbacks):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    case.refresh_from_db()
    expect_rejection(stubber, StoredObject.objects.get())
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(case, {'remove': object_id}))
    run_deletions()
    again = post(client, body(case, {'remove': object_id}))
    assert again.status_code == 200 and again.json()['version'] == 5


def test_removing_an_unknown_file_is_409(client, case):
    assert post(client, body(case, {'remove': str(uuid.uuid4())})).status_code == 409


# --- The sweep --------------------------------------------------------------------------

def test_the_sweep_keeps_a_linked_file_and_removes_an_unclaimed_one(
        client, case, doctor, stubber, django_capture_on_commit_callbacks):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    linked = StoredObject.objects.get()
    # Even without its owner a linked file stays in use.
    StoredObject.objects.filter(pk=linked.pk).update(owner=None)
    loose = StoredObject.objects.create(purpose=service.PURPOSE, size=1)
    later = timezone.now() + timedelta(days=2)
    assert sweep.delete_unclaimed(later) == 1
    linked.refresh_from_db()
    assert linked.delete_requested_at is None
    loose.refresh_from_db()
    assert loose.delete_requested_at is not None


def test_no_portal_user_may_upload_the_purpose(client, doctor):
    portal = Client()
    portal.force_login(doctor)
    response = portal.post('/storage/sign/', {'purpose': 'case_stl', 'method': 'POST',
                                             'size': 5}, content_type='application/json')
    assert response.status_code == 403
    assert not purposes.may_upload(purposes.get('case_stl'), doctor)
    assert purposes.get('case_stl').max_size == 1024 ** 3


# --- The upload key is not the stored object's key -------------------------------------

def test_a_put_after_complete_cannot_change_what_the_stored_key_holds(
        client, case, stubber, monkeypatch, django_capture_on_commit_callbacks):
    copies = []
    monkeypatch.setattr(s3, 'copy_object', lambda src, dst, client=None: copies.append(
        (src, dst)))
    upload = started(client, case)
    put_key = urlsplit(upload['url']).path.lstrip('/')
    head(stubber, upload['object_id'], 7)
    stubber.add_response('delete_object', {}, {'Bucket': STORAGE_BUCKET, 'Key': put_key})
    with django_capture_on_commit_callbacks(execute=True):
        assert post(client, body(case, {'complete_upload': upload['object_id']})
                    ).status_code == 200
    obj = StoredObject.objects.get()
    # The scanned key is a new one the presigned PUT does not name; the PUT's key got
    # copied from, then deleted, and holds no stored object (the orphan sweep takes it).
    assert copies == [(put_key, s3.quarantine_key(obj.pk))]
    assert put_key != obj.key and put_key == f'quarantine/{upload["object_id"]}'
    assert not StoredObject.objects.filter(pk=upload['object_id']).exists()


def test_a_copy_failure_is_503_and_links_nothing(client, case, stubber):
    upload = started(client, case)
    head(stubber, upload['object_id'], 7)
    stubber.add_client_error('copy_object', service_error_code='500', http_status_code=500)
    response = post(client, body(case, {'complete_upload': upload['object_id']}))
    assert response.status_code == 503
    assert not StoredObject.objects.exists()
    assert CaseStlFile.objects.get().attached_at is None


def test_the_orphan_sweep_removes_an_abandoned_upload_key(client, case, stubber):
    upload = started(client, case)
    now = timezone.now()
    key = f'quarantine/{upload["object_id"]}'
    stubber.add_response('list_objects_v2', {
        'Contents': [{'Key': key, 'LastModified': now - timedelta(days=2), 'Size': 7}],
        'IsTruncated': False}, {'Bucket': STORAGE_BUCKET, 'Prefix': 'quarantine/'})
    stubber.add_response('delete_object', {}, {'Bucket': STORAGE_BUCKET, 'Key': key})
    assert sweep.delete_orphans(now) == 1


def test_the_extension_and_an_empty_type(client, case, doctor, stubber,
                                         django_capture_on_commit_callbacks):
    answer = post(client, body(case, {'start_upload': {
        'size': 7, 'content_type': '', 'extension': 'obj'}}))
    assert answer.status_code == 200
    upload = answer.json()['data']['upload']
    row = CaseStlFile.objects.get()
    assert (row.content_type, row.extension) == ('application/octet-stream', 'obj')
    assert parse_qs(urlsplit(upload['url']).query)['X-Amz-SignedHeaders'][0].count(
        'content-type') == 1
    head(stubber, upload['object_id'], 7)
    expect_copy(stubber, upload['object_id'])
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(case, {'complete_upload': upload['object_id']}))
    obj = stored_of(upload['object_id'])
    assert storage_service.download_filename(obj) == f'{obj.pk}.obj'


# --- Removal, uploading and the log ----------------------------------------------------

def test_a_removal_is_allowed_on_a_cancelled_case(client, case, stubber,
                                                  django_capture_on_commit_callbacks):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    WorkOrder.objects.filter(pk=case.pk).update(stage=stages.CANCELLED)
    expect_rejection(stubber, StoredObject.objects.get())
    with django_capture_on_commit_callbacks(execute=True):
        response = post(client, body(case, {'remove': object_id}))
    assert response.status_code == 200
    assert CaseStlFile.objects.get().removed_at is not None
    run_deletions()
    # ...but nothing new starts there.
    assert post(client, body(case, START)).status_code == 409


def test_a_completed_row_whose_object_is_gone_is_not_an_upload(client, case, stubber,
                                                               django_capture_on_commit_callbacks):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    StoredObject.objects.all().delete()
    CaseStlFile.objects.update(started_at=timezone.now() - timedelta(days=3))
    assert read(client, case).json()['data']['files'] == []
    started(client, case)
    assert CaseStlFile.objects.filter(pk=object_id).exists()


def test_no_patient_name_code_or_url_in_the_log(client, case, patient, stubber, caplog,
                                                django_capture_on_commit_callbacks):
    caplog.set_level(logging.INFO)
    request = body(case, START)
    upload = post(client, request).json()['data']['upload']
    post(client, request)                                  # a replayed start
    # A wrong size, then a good completion, then a removal.
    wrong = started(client, case)
    head(stubber, wrong['object_id'], 9)
    stubber.add_response('delete_object', {}, {
        'Bucket': STORAGE_BUCKET, 'Key': f'quarantine/{wrong["object_id"]}'})
    post(client, body(case, {'complete_upload': wrong['object_id']}))
    head(stubber, upload['object_id'], 7)
    expect_copy(stubber, upload['object_id'])
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(case, {'complete_upload': upload['object_id']}))
    expect_rejection(stubber, stored_of(upload['object_id']))
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(case, {'remove': upload['object_id']}))
    run_deletions()
    assert caplog.text
    for secret in (patient.code, 'Pérez', 'Ana', 'X-Amz-', '://', upload['url']):
        assert secret not in caplog.text
