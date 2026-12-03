"""A case's files on the admin site (epic-clinical-ops 11.14; mytp_core 0.51.0, resource
`case_file`): the signed start, complete and remove writes and the list, with the plan's
matrix (the roles, the stages, the types, the wrong size, the replay of a start), the scan
result in the list, the sweep keeping a linked file, and no patient or file name in a log
line (AD-23). The admin site is played by its signing key (a fixed, non-secret test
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
from mytp_core.contracts import CaseFileData, RemoteRecord
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)
from patients.tests.conftest import IN_HOUSE, ODB_ONE, SPARK_ONE, VO_ONE, VO_TWIN
from case_files import service
from case_files.models import CaseFile
from storage import purposes, s3, sweep, tasks
from storage import service as storage_service
from storage.models import DeletionTrace, StoredObject

pytestmark = [pytest.mark.django_db,
              pytest.mark.usefixtures('portal_urls', 'admin_site', 'fake_bucket')]

URL = '/api/v1/remote/case-files'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
OTHER = '0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d'
FIELDS = ['complete_upload', 'files', 'remove', 'start_upload', 'upload']
NAME = 'Case Ñ "study".PDF'
PDF = 'application/pdf'
START = {'start_upload': {'size': 7, 'content_type': PDF, 'kind': 'case_study',
                         'name': NAME}}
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


def finish_upload(stubber, capture, row_id, size=7):
    """The background step of a completion (`service.finish`): the server-side copy, the
    copy's HeadObject, then (after commit) the deletion of the upload key."""
    stubber.add_response('copy_object', {}, None)
    stubber.add_response('head_object', {'ContentLength': size}, None)
    stubber.add_response('delete_object', {}, {'Bucket': STORAGE_BUCKET,
                                               'Key': f'quarantine/{row_id}'})
    with capture(execute=True):
        return service.finish(row_id)


def stored_of(row_id):
    return CaseFile.objects.get(pk=row_id).stored_object


def started(client, wo, **kwargs):
    answer = post(client, body(wo, START), **kwargs)
    assert answer.status_code == 200, answer.content
    return answer.json()['data']['upload']


def attached(client, wo, stubber, capture, size=7):
    """A file started and completed: its object uuid."""
    upload = started(client, wo)
    head(stubber, upload['object_id'], size)
    with capture(execute=True):
        response = post(client, body(wo, {'complete_upload': upload['object_id']}))
    assert response.status_code == 200, response.content
    assert finish_upload(stubber, capture, upload['object_id'], size) == 'linked'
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
    data = CaseFileData.model_validate(answer['data'])
    assert data.files is None
    row = CaseFile.objects.get()
    assert row.pk == data.upload.object_id
    assert (row.size, row.content_type, str(row.started_by_uuid), row.started_by_role) == (
        7, PDF, ME, 'clinical_manager')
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
    for secret in ('Pérez', patient_name(case), 'Ana', 'study'):
        assert secret not in response.content.decode() and secret not in caplog.text


def patient_name(case):
    return case.patient.code


def test_a_replay_of_the_same_start_gets_the_stored_answer_with_its_url(client, case):
    request = body(case, START)
    first = post(client, request).json()
    again = post(client, request)
    assert again.status_code == 200
    assert again.json() == first
    assert CaseFile.objects.count() == 1 and RemoteWrite.objects.count() == 1
    assert [r.access_reason for r in rows()] == ['write:start_upload', 'replay:start_upload']


def test_a_read_lists_nothing_for_a_started_upload(client, case):
    started(client, case)
    response = read(client, case)
    assert response.status_code == 200
    answer = response.json()
    assert answer['fields'] == FIELDS and answer['data']['files'] == []
    assert CaseFileData.model_validate(answer['data']).upload is None


@pytest.mark.parametrize('stage', [stages.PENDING_PAYMENT, stages.CANCELLED])
def test_an_unpaid_or_cancelled_case_gives_409_and_creates_nothing(client, patient, stage):
    wo = make_case(patient, stage=stage)
    response = post(client, body(wo, START))
    assert response.status_code == 409
    error = response.json()['error']
    assert error['code'] == 'refused' and 'not paid' in error['message']
    assert not CaseFile.objects.exists() and not RemoteWrite.objects.exists()


@pytest.mark.parametrize('stage', [s for s in stages.STAGES
                                   if s not in (stages.PENDING_PAYMENT, stages.CANCELLED)])
def test_every_paid_stage_takes_files(client, patient, stage):
    wo = make_case(patient, stage=stage)
    assert post(client, body(wo, START)).status_code == 200


@pytest.mark.parametrize('product', [VO_ONE['medium'], IN_HOUSE['medium'], None])
def test_any_product_category_takes_files(client, patient, product):
    wo = make_case(patient, product=product)
    assert post(client, body(wo, START)).status_code == 200


def test_a_stale_version_is_409(client, case):
    response = post(client, body(case, START, expected=2))
    assert response.status_code == 409 and response.json()['current_version'] == 3
    assert not CaseFile.objects.exists()


def test_a_site_without_the_bucket_answers_503(client, case, settings):
    settings.STORAGE_BUCKET = ''
    response = post(client, body(case, START))
    assert response.status_code == 503 and response.json()['error']['code'] == 'unavailable'
    assert not CaseFile.objects.exists() and not RemoteWrite.objects.exists()


def test_the_changes_are_closed(client, case):
    start = START['start_upload']
    for changes in ({}, {'start_upload': {**start, 'size': -1}},
                    {'start_upload': {**start, 'kind': 'video'}},
                    {'start_upload': {k: v for k, v in start.items() if k != 'name'}},
                    {**START, 'remove': str(uuid.uuid4())}, {'files': []}):
        response = post(client, body(case, changes))
        assert response.status_code in (400, 403), changes
    assert not CaseFile.objects.exists()


@pytest.mark.parametrize('name, content_type, size', [
    ('study.exe', 'application/x-msdownload', 7), ('study.stl', 'model/stl', 7),
    ('study', PDF, 7), ('study.pdf', 'application/zip', 7),
    ('study.zip', 'application/octet-stream', 7), ('study.pdf', '', 7),
    ('study.mp3', 'audio/mpeg', 7), ('study.pdf', PDF, 1024 ** 3 + 1), ('study.pdf', PDF, 0)])
def test_a_type_or_size_that_is_not_allowed_is_409_refused_with_a_message(
        client, case, name, content_type, size):
    changes = {'start_upload': {'size': size, 'content_type': content_type,
                                'kind': 'case_study', 'name': name}}
    response = post(client, body(case, changes))
    assert response.status_code == 409
    error = response.json()['error']
    assert error['code'] == 'refused' and error['message']
    assert not CaseFile.objects.exists() and not RemoteWrite.objects.exists()


@pytest.mark.parametrize('name, content_type', [
    ('a.pdf', 'application/pdf'), ('a.ppt', 'application/vnd.ms-powerpoint'),
    ('a.PPTX', 'application/vnd.openxmlformats-officedocument.presentationml.presentation'),
    ('a.key', 'application/x-iwork-keynote-sffkey'), ('a.doc', 'application/msword'),
    ('a.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
    ('a.zip', 'application/zip'), ('a.zip', 'application/x-zip-compressed'),
    ('a.mp4', 'video/mp4'), ('a.MOV', 'video/quicktime')])
def test_every_allowed_type_starts(client, case, name, content_type):
    changes = {'start_upload': {'size': 7, 'content_type': content_type,
                                'kind': 'case_study', 'name': name}}
    assert post(client, body(case, changes)).status_code == 200


def test_the_name_loses_path_parts_and_control_characters(client, case):
    changes = {'start_upload': {'size': 7, 'content_type': PDF, 'kind': 'case_study',
                                'name': 'C:\\\\docs/..\\x\x00y\n.pdf'}}
    assert post(client, body(case, changes)).status_code == 200
    assert CaseFile.objects.get().original_name == 'xy.pdf'


def test_a_stale_unfinished_start_is_dropped_by_the_next_start(client, case):
    started(client, case)
    CaseFile.objects.update(started_at=timezone.now() - timedelta(days=2))
    old = CaseFile.objects.get().pk
    started(client, case)
    assert not CaseFile.objects.filter(pk=old).exists() and CaseFile.objects.count() == 1


# --- Complete ---------------------------------------------------------------------------

def test_complete_answers_at_once_without_copying_and_lists_the_file_as_checking(
        client, case, stubber, django_capture_on_commit_callbacks):
    upload = started(client, case)
    head(stubber, upload['object_id'], 7)      # the only bucket call: any copy would not be stubbed
    with django_capture_on_commit_callbacks(execute=True):
        response = post(client, body(case, {'complete_upload': upload['object_id']}))
    assert response.status_code == 200 and response.json()['version'] == 4
    assert not StoredObject.objects.exists()
    row = CaseFile.objects.get()
    assert row.stored_object is None and row.attached_at is not None
    assert (str(row.completed_by_uuid), row.completed_by_role) == (ME, 'clinical_manager')
    assert DBTaskResult.objects.filter(
        task_path='case_files.tasks.finish_case_file_task').count() == 1
    listed = read(client, case).json()['data']['files']
    assert [(f['object_id'], f['state']) for f in listed] == [(upload['object_id'], 'checking')]
    case.refresh_from_db()
    assert (case.version, case.stage, case.actor_type, str(case.actor_uuid)) == (
        4, stages.IN_DEVELOPMENT, 'admin', ME)


def test_the_task_links_the_object_for_the_doctor_and_queues_the_scan(
        client, case, doctor, stubber, django_capture_on_commit_callbacks):
    upload = started(client, case)
    head(stubber, upload['object_id'], 7)
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(case, {'complete_upload': upload['object_id']}))
    assert finish_upload(stubber, django_capture_on_commit_callbacks,
                         upload['object_id']) == 'linked'
    obj = StoredObject.objects.get()
    assert str(obj.pk) != upload['object_id'] and obj.purpose == 'case_file'
    assert (obj.owner_id, obj.uploaded_by_id, obj.size, obj.state) == (
        doctor.pk, None, 7, StoredObject.QUARANTINE)
    assert CaseFile.objects.get().stored_object_id == obj.pk
    assert DBTaskResult.objects.filter(task_path=tasks.scan_object_task.module_path).count() == 1
    # Running it again changes nothing and calls no bucket.
    assert service.finish(upload['object_id']) == 'skipped'
    assert StoredObject.objects.count() == 1
    assert not any(r.resource == 'stored_object' for r in rows())


def test_a_copy_failure_leaves_the_row_refused_and_a_rerun_is_harmless(
        client, case, stubber, monkeypatch, django_capture_on_commit_callbacks):
    from botocore.exceptions import ClientError
    upload = started(client, case)
    head(stubber, upload['object_id'], 7)
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(case, {'complete_upload': upload['object_id']}))
    dropped = []

    def fail(*args, **kwargs):
        raise ClientError({'Error': {'Code': '500'}, 'ResponseMetadata': {
            'HTTPStatusCode': 500}}, 'CopyObject')
    monkeypatch.setattr(s3, 'copy_object', fail)
    monkeypatch.setattr(s3, 'delete_keys', lambda keys, client=None: dropped.append(keys))
    assert service.finish(upload['object_id']) == 'refused'
    assert not StoredObject.objects.exists()
    assert CaseFile.objects.get().failed_at is not None
    (listed,) = read(client, case).json()['data']['files']
    assert (listed['object_id'], listed['state']) == (upload['object_id'], 'refused')
    assert len(dropped) == 2        # the failed copy's key and the upload key
    assert service.finish(upload['object_id']) == 'skipped' and len(dropped) == 2


def test_a_copy_of_another_size_is_refused(client, case, stubber,
                                           django_capture_on_commit_callbacks):
    upload = started(client, case)
    head(stubber, upload['object_id'], 7)
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(case, {'complete_upload': upload['object_id']}))
    stubber.add_response('copy_object', {}, None)
    stubber.add_response('head_object', {'ContentLength': 9}, None)
    stubber.add_response('delete_object', {}, None)
    stubber.add_response('delete_object', {}, None)
    assert service.finish(upload['object_id']) == 'refused'
    assert not StoredObject.objects.exists()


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
    assert CaseFile.objects.get().stored_object is None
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


def test_completing_after_the_case_was_cancelled_is_409(client, case, stubber):
    upload = started(client, case)
    request = body(case, {'complete_upload': upload['object_id']})
    WorkOrder.objects.filter(pk=case.pk).update(stage=stages.CANCELLED)
    head(stubber, upload['object_id'], 7)
    assert post(client, request).status_code == 409
    assert not StoredObject.objects.exists()


# --- The scan ---------------------------------------------------------------------------

UNSCANNABLE = b'stream: Heuristics.Limits.Exceeded.MaxFiles FOUND\0'


@pytest.mark.parametrize('reply, state', [
    (b'stream: OK\0', 'clean'), (VIRUS, 'refused'), (UNSCANNABLE, 'refused'),
    (b'INSTREAM size limit exceeded. ERROR\0', 'refused')])
def test_the_scan_decides_the_listed_state(client, case, stubber, fake_clamd,
                                           django_capture_on_commit_callbacks, reply, state):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    scan(stubber, fake_clamd, object_id, b'pdf-bin', reply, django_capture_on_commit_callbacks)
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
    assert CaseFile.objects.count() == 2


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
    row = CaseFile.objects.get()
    assert (str(row.removed_by_uuid), row.removed_by_role) == (OTHER, 'clinical_manager')
    assert row.removed_at is not None
    # The object is marked at once; the task removes the bucket objects and the row.
    assert StoredObject.objects.get().delete_requested_at is not None
    assert not CaseFile.objects.filter(removed_at__isnull=True).exists()
    run_deletions()
    assert not StoredObject.objects.exists()
    assert CaseFile.objects.get().stored_object is None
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
    response = portal.post('/storage/sign/', {'purpose': 'case_file', 'method': 'POST',
                                             'size': 5}, content_type='application/json')
    assert response.status_code == 403
    assert not purposes.may_upload(purposes.get('case_file'), doctor)
    assert purposes.get('case_file').max_size == 1024 ** 3


# --- The upload key is not the stored object's key -------------------------------------

def test_the_copy_is_what_is_scanned_and_carries_the_download_name_as_metadata(
        client, case, stubber, monkeypatch, django_capture_on_commit_callbacks):
    copies = []
    monkeypatch.setattr(s3, 'copy_object', lambda src, dst, client=None, **kw: copies.append(
        (src, dst, kw)))
    upload = started(client, case)
    put_key = urlsplit(upload['url']).path.lstrip('/')
    head(stubber, upload['object_id'], 7)
    with django_capture_on_commit_callbacks(execute=True):
        assert post(client, body(case, {'complete_upload': upload['object_id']})
                    ).status_code == 200
    assert copies == []                      # complete does not copy
    stubber.add_response('head_object', {'ContentLength': 7}, None)
    stubber.add_response('delete_object', {}, {'Bucket': STORAGE_BUCKET, 'Key': put_key})
    with django_capture_on_commit_callbacks(execute=True):
        assert service.finish(upload['object_id']) == 'linked'
    obj = StoredObject.objects.get()
    # The scanned key is a new one the presigned PUT does not name; the PUT's key got copied
    # from, then deleted, and holds no stored object (the orphan sweep takes it).
    (src, dst, kwargs), = copies
    assert (src, dst) == (put_key, s3.quarantine_key(obj.pk))
    assert put_key != obj.key and put_key == f'quarantine/{upload["object_id"]}'
    assert kwargs['content_type'] == PDF
    assert kwargs['content_disposition'] == s3.content_disposition(NAME)
    assert not StoredObject.objects.filter(pk=upload['object_id']).exists()


def test_the_orphan_sweep_removes_an_abandoned_upload_key(client, case, stubber):
    upload = started(client, case)
    now = timezone.now()
    key = f'quarantine/{upload["object_id"]}'
    stubber.add_response('list_objects_v2', {
        'Contents': [{'Key': key, 'LastModified': now - timedelta(days=2), 'Size': 7}],
        'IsTruncated': False}, {'Bucket': STORAGE_BUCKET, 'Prefix': 'quarantine/'})
    stubber.add_response('delete_object', {}, {'Bucket': STORAGE_BUCKET, 'Key': key})
    assert sweep.delete_orphans(now) == 1


def test_the_object_keeps_the_name_and_the_type(client, case, stubber,
                                                django_capture_on_commit_callbacks):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    obj = stored_of(object_id)
    assert (obj.original_name, obj.content_type, obj.purpose) == (NAME, PDF, 'case_file')


# --- Removal, uploading and the log ----------------------------------------------------

def test_a_removal_is_allowed_on_a_cancelled_case(client, case, stubber,
                                                  django_capture_on_commit_callbacks):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    WorkOrder.objects.filter(pk=case.pk).update(stage=stages.CANCELLED)
    expect_rejection(stubber, StoredObject.objects.get())
    with django_capture_on_commit_callbacks(execute=True):
        response = post(client, body(case, {'remove': object_id}))
    assert response.status_code == 200
    assert CaseFile.objects.get().removed_at is not None
    run_deletions()
    # ...but nothing new starts there.
    assert post(client, body(case, START)).status_code == 409


def test_a_completed_row_whose_object_is_gone_is_not_an_upload(client, case, stubber,
                                                               django_capture_on_commit_callbacks):
    object_id = attached(client, case, stubber, django_capture_on_commit_callbacks)
    StoredObject.objects.all().delete()
    CaseFile.objects.update(started_at=timezone.now() - timedelta(days=3))
    # Completed, so never dropped as a stale upload by the next start.
    started(client, case)
    assert CaseFile.objects.filter(pk=object_id).exists()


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
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(case, {'complete_upload': upload['object_id']}))
    finish_upload(stubber, django_capture_on_commit_callbacks, upload['object_id'])
    expect_rejection(stubber, stored_of(upload['object_id']))
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(case, {'remove': upload['object_id']}))
    run_deletions()
    assert caplog.text
    for secret in (patient.code, 'Pérez', 'Ana', 'X-Amz-', '://', upload['url']):
        assert secret not in caplog.text


# --- Treatment videos (11.15) ---------------------------------------------------------

MP4 = 'video/mp4'


def video(label='Plan #1', name='plan1.mp4', content_type=MP4, size=7, **extra):
    return {'start_upload': {'size': size, 'content_type': content_type,
                             'kind': 'treatment_video', 'name': name, 'label': label,
                             **extra}}


@pytest.mark.parametrize('product', [VO_ONE['medium'], VO_TWIN['short'], ODB_ONE, SPARK_ONE])
def test_a_video_starts_on_every_virtuaortho_category(client, patient, advanced, product):
    wo = make_case(patient, product=product)
    response = post(client, body(wo, video()))
    assert response.status_code == 200, response.content
    row = CaseFile.objects.get()
    assert (row.kind, row.label, row.original_name) == ('treatment_video', 'Plan #1',
                                                        'plan1.mp4')


def test_a_video_on_a_tps_case_is_409_and_nothing_is_created(client, case):
    response = post(client, body(case, video()))
    assert response.status_code == 409 and response.json()['error']['code'] == 'refused'
    assert response.json()['error']['message']
    assert not CaseFile.objects.exists() and not RemoteWrite.objects.exists()


@pytest.mark.parametrize('name, content_type', [
    ('plan.pdf', PDF), ('plan.zip', 'application/zip'), ('plan.avi', 'video/x-msvideo'),
    ('plan.mp4', 'application/pdf'), ('plan.mkv', 'video/x-matroska'), ('plan', MP4)])
def test_a_file_that_is_not_a_video_is_409(client, patient, advanced, name, content_type):
    wo = make_case(patient, product=VO_ONE['medium'])
    response = post(client, body(wo, video(name=name, content_type=content_type)))
    assert response.status_code == 409 and response.json()['error']['code'] == 'refused'
    assert not CaseFile.objects.exists()


@pytest.mark.parametrize('name, content_type', [
    ('a.mp4', 'video/mp4'), ('a.MOV', 'video/quicktime'), ('a.m4v', 'video/x-m4v'),
    ('a.m4v', 'video/mp4'), ('a.webm', 'video/webm')])
def test_every_video_type_starts(client, patient, advanced, name, content_type):
    wo = make_case(patient, product=VO_ONE['medium'])
    assert post(client, body(wo, video(name=name, content_type=content_type))
                ).status_code == 200


def test_a_video_type_is_not_a_case_study_type_and_the_other_way_round(
        client, patient, advanced):
    wo = make_case(patient, product=VO_ONE['medium'])
    assert post(client, body(wo, video(name='a.pdf', content_type=PDF))).status_code == 409
    study = {'start_upload': {'size': 7, 'content_type': 'video/webm',
                              'kind': 'case_study', 'name': 'a.webm'}}
    assert post(client, body(wo, study)).status_code == 409       # webm is a video-only type


@pytest.mark.parametrize('label', ['', '   ', 'x' * 41, None, ' ' + 'x' * 41])
def test_a_video_without_a_valid_label_is_refused(client, patient, advanced, label):
    wo = make_case(patient, product=VO_ONE['medium'])
    response = post(client, body(wo, video(label=label)))
    assert response.status_code in (400, 409)
    assert not CaseFile.objects.exists()


def test_a_label_of_whitespace_that_passes_the_contract_is_refused_by_the_region(
        client, patient, advanced):
    wo = make_case(patient, product=VO_ONE['medium'])
    response = post(client, body(wo, video(label=' \t')))
    assert response.status_code == 409 and response.json()['error']['code'] == 'refused'


def test_a_case_study_with_a_label_is_refused(client, case):
    study = {'start_upload': {**START['start_upload'], 'label': 'Plan #1'}}
    assert post(client, body(case, study)).status_code == 400
    assert not CaseFile.objects.exists()


def test_the_label_is_listed_to_staff_and_never_logged_or_in_the_url(
        client, patient, advanced, stubber, caplog, django_capture_on_commit_callbacks):
    caplog.set_level(logging.INFO)
    wo = make_case(patient, product=VO_ONE['medium'])
    upload = post(client, body(wo, video(label='Plan <b>#1</b>'))).json()['data']['upload']
    head(stubber, upload['object_id'], 7)
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(wo, {'complete_upload': upload['object_id']}))
    finish_upload(stubber, django_capture_on_commit_callbacks, upload['object_id'])
    files = read(client, wo).json()['data']['files']
    assert [(f['kind'], f['label'], f['name']) for f in files] == [
        ('treatment_video', 'Plan <b>#1</b>', 'plan1.mp4')]
    assert 'label' in CaseFileData.model_validate({'files': files}).files[0].model_fields_set
    assert 'Plan' not in upload['url'] and 'plan1' not in upload['url']
    for secret in ('Plan', 'plan1', '#1'):
        assert secret not in caplog.text
    assert not any('Plan' in str(getattr(r, 'access_reason', '')) for r in rows())
    # A case study lists a null label.
    study = post(client, body(wo, START)).json()['data']['upload']
    head(stubber, study['object_id'], 7)
    with django_capture_on_commit_callbacks(execute=True):
        post(client, body(wo, {'complete_upload': study['object_id']}))
    listed = read(client, wo).json()['data']['files']
    assert sorted(f['label'] is None for f in listed) == [False, True]


def test_a_clinical_user_scope_and_a_manager_start_a_video(client, patient, advanced):
    wo = make_case(patient, product=VO_ONE['medium'], assignee=ME)
    assert post(client, body(wo, video()), role='clinical_user').status_code == 200
    WorkOrder.objects.filter(pk=wo.pk).update(assignee_uuid=OTHER)
    assert post(client, body(wo, video()), role='clinical_user').status_code == 403
    assert post(client, body(wo, video()), role='financial_manager').status_code == 403


def test_a_label_over_40_characters_is_refused_not_cut(patient, advanced):
    wo = make_case(patient, product=VO_ONE['medium'])
    from types import SimpleNamespace
    actor = SimpleNamespace(type='admin', uuid=uuid.uuid4())
    with pytest.raises(service.FileRefused):
        service.start(wo, wo.version, actor, 'clinical_manager', 7, MP4, 'treatment_video',
                      'a.mp4', 'x' * 41)
    assert not CaseFile.objects.exists()
