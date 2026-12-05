"""A case's records file on the admin site (epic-case-lifecycle 10.6; mytp_core 0.37.0,
resource `case_records`): the signed read with a logged, 5-minute download URL, and the
"uploaded to the maker" mark over the remote write (one service call, versioned,
idempotent), with every refusal of the plan's matrix and its access log rows, and no
patient or file name in an answer or a log line (AD-23). The admin site is played by its
signing key (a fixed, non-secret test seed); the bucket is the fake one (a presigned URL
is computed locally); no test reaches the network."""
import logging
import uuid
from datetime import timedelta
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from django.test import Client
from django.utils import timezone

from integration.models import RemoteAccess, RemoteWrite
from integration.tests.snapshot_rows import ADMIN
from mytp_core import interface
from mytp_core.contracts import CaseRecordsData, RemoteRecord, utc_text
from patients.models import StageChange, WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)
from records import service as records_service
from records.models import CaseRecords
from storage import s3
from storage.models import StoredObject

pytestmark = [pytest.mark.django_db,
              pytest.mark.usefixtures('portal_urls', 'admin_site', 'fake_bucket')]

URL = '/api/v1/remote/case-records'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
OTHER = '0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d'
NAME = 'Pérez molar scans.zip'
FIELDS = ['delete_after', 'download_url', 'expires_at', 'marked_at', 'marked_by_role',
          'state', 'uploaded_to_maker']
MARK = {'uploaded_to_maker': True}


@pytest.fixture
def admin_site(interface_settings):
    interface_settings.INTERFACE_ADMIN_SITE = 'admindev'
    return interface_settings


@pytest.fixture
def client():
    return Client()


def make_case(doctor, patient, *, state=StoredObject.CLEAN, completed=True, assignee=None):
    stage = 'processing_prescription' if completed else 'pending_registers_upload'
    wo = WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage=stage,
                                  actor_type='system', code='TPS-1',
                                  version=2 if completed else 1, assignee_uuid=assignee)
    obj = StoredObject.objects.create(purpose=records_service.PURPOSE, uploaded_by=doctor,
                                      owner=doctor, size=3, state=state,
                                      content_type='application/zip', original_name=NAME)
    CaseRecords.objects.create(work_order=wo, stored_object=obj, actor_type='doctor',
                               actor_uuid=doctor.uid)
    if completed:
        StageChange.objects.create(work_order=wo, move='records_complete',
                                   from_stage='pending_registers_upload', to_stage=stage,
                                   version=2, actor_type='doctor', actor_uuid=doctor.uid)
    return wo, obj


@pytest.fixture
def case(doctor, patient):
    return make_case(doctor, patient)


def scope(role='clinical_manager', sub=ME, regions=('ae', 'eu')):
    return {'sub': sub, 'role': role, 'regions': list(regions)}


def _headers(method, url, raw, extra):
    token = interface.sign_request(method, url, raw, audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=extra)
    return {'HTTP_AUTHORIZATION': interface.authorization_header(token),
            'REMOTE_ADDR': '203.0.113.9', 'HTTP_USER_AGENT': 'mytp-admindev-test'}


def read(client, wo, reason='upload_to_maker', text=None, **kwargs):
    """A read; `reason` None asks no download (the state only)."""
    url = f'{URL}?id={wo.pk}'
    if reason is not None:
        url += f'&reason={reason}'
    if text is not None:
        url += '&reason_text=' + quote(text)
    return client.get(url, **_headers('GET', url, b'', scope(**kwargs)))


def body(wo, changes=None, expected=None, key=None):
    return {'idempotency_key': key or str(uuid.uuid4()),
            'expected_version': wo.version if expected is None else expected,
            'object_id': str(wo.pk), 'changes': MARK if changes is None else changes}


def post(client, request, **kwargs):
    raw = interface.json_body(request)
    return client.generic('POST', URL, raw, content_type='application/json',
                          **_headers('POST', URL, raw, scope(**kwargs)))


def rows(**filters):
    return list(RemoteAccess.objects.filter(**filters).order_by('at', 'id'))


# --- Download ---------------------------------------------------------------------------

def test_a_clinical_manager_reads_a_clean_file_with_a_logged_5_minute_url(
        client, case, patient, caplog):
    caplog.set_level(logging.DEBUG)
    wo, obj = case
    before = timezone.now()
    response = read(client, wo)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    data = CaseRecordsData.model_validate(answer['data'])
    assert answer['object_id'] == str(wo.pk) and answer['version'] == 2
    assert answer['fields'] == FIELDS
    assert (data.state, data.uploaded_to_maker, data.marked_at, data.delete_after) == (
        'clean', False, None, None)
    url = urlsplit(data.download_url)
    query = parse_qs(url.query)
    assert url.path == f'/clean/{obj.pk}' and query['X-Amz-Expires'] == ['300']
    assert s3.DOWNLOAD_URL_EXPIRES <= 300
    assert query['response-content-disposition'] == [f'attachment; filename="{obj.pk}.zip"']
    assert before + timedelta(seconds=299) <= data.expires_at <= (
        timezone.now() + timedelta(seconds=300))
    # The read's row, then the download's row (staff UUID, role, reason), both granted.
    read_row, download_row = rows()
    assert (read_row.resource, read_row.object_id, read_row.role, read_row.outcome) == (
        'case_records', str(wo.pk), 'clinical_manager', 'granted')
    assert (download_row.resource, download_row.object_id, download_row.actor_type,
            str(download_row.actor_uuid), download_row.role, download_row.access_reason,
            download_row.purpose, download_row.source_site, download_row.outcome) == (
        'stored_object', str(obj.pk), 'admin', ME, 'clinical_manager', 'upload_to_maker',
        'case_records', 'admindev', 'granted')
    assert read_row.access_reason == 'upload_to_maker'
    # AD-23: no patient or file name in the answer or the logs.
    text = response.content.decode()
    for secret in (NAME, 'Pérez', 'molar', patient.code, 'Ana'):
        assert secret not in text and secret not in caplog.text


def test_the_download_is_logged_before_the_url_is_made(client, case, monkeypatch):
    wo, _obj = case
    seen = []

    def presign_download(key, **kwargs):
        seen.append([(r.resource, r.outcome) for r in rows()])
        return 'https://signed.example/'
    monkeypatch.setattr(s3, 'presign_download', presign_download)
    assert read(client, wo).json()['data']['download_url'] == 'https://signed.example/'
    assert seen == [[('case_records', 'granted'), ('stored_object', 'granted')]]


def test_no_download_record_means_no_url(client, case, monkeypatch):
    wo, _obj = case
    from integration import access_log
    real = access_log.record_granted

    def granted(**values):
        if values['resource'] == 'stored_object':
            raise access_log.AccessLogUnavailable('down')
        return real(**values)
    monkeypatch.setattr(access_log, 'record_granted', granted)
    monkeypatch.setattr(s3, 'presign_download',
                        lambda *a, **k: pytest.fail('no URL may be made'))
    response = read(client, wo)
    assert response.status_code == 503
    assert response.json()['error']['code'] == 'access_log_unavailable'
    assert 'no-store' in response['Cache-Control']


def test_a_site_without_the_bucket_answers_503(client, case, settings):
    settings.STORAGE_BUCKET = ''
    response = read(client, case[0])
    assert response.status_code == 503 and response.json()['error']['code'] == 'unavailable'


def test_a_clinical_user_reads_their_own_case_only(client, doctor, patient):
    wo, _obj = make_case(doctor, patient, assignee=ME)
    assert read(client, wo, role='clinical_user').json()['data']['download_url']
    WorkOrder.objects.filter(pk=wo.pk).update(assignee_uuid=OTHER)
    response = read(client, wo, role='clinical_user')
    assert response.status_code == 403
    assert [(r.resource, r.outcome, r.reason) for r in rows()][-1] == (
        'case_records', 'refused', 'assigned')
    WorkOrder.objects.filter(pk=wo.pk).update(assignee_uuid=None)
    assert read(client, wo, role='clinical_user').status_code == 403


@pytest.mark.parametrize('role', ['commercial_manager', 'financial_manager',
                                  'commercial_regional_manager'])
def test_other_roles_get_403_and_no_data(client, case, role, monkeypatch):
    monkeypatch.setattr(s3, 'presign_download',
                        lambda *a, **k: pytest.fail('no URL may be made'))
    response = read(client, case[0], role=role)
    assert response.status_code == 403 and 'data' not in response.json()
    assert {(r.resource, r.outcome, r.reason) for r in rows()} == {
        ('case_records', 'refused', 'role')}


def test_a_case_without_records_or_unknown_is_not_found(client, patient):
    wo = WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                  stage='assigned', actor_type='system')
    assert read(client, wo).status_code == 404
    url = f'{URL}?id={uuid.uuid4()}'
    assert client.get(url, **_headers('GET', url, b'', scope())).status_code == 404


@pytest.mark.parametrize('state, deleting, expected', [
    (StoredObject.QUARANTINE, False, 'checking'),
    (StoredObject.REJECTED, False, 'refused'),
    (StoredObject.CLEAN, True, 'deleting'),
])
def test_no_url_without_a_clean_file(client, doctor, patient, monkeypatch, state, deleting,
                                     expected):
    wo, obj = make_case(doctor, patient, state=state)
    if deleting:
        StoredObject.objects.filter(pk=obj.pk).update(delete_requested_at=timezone.now())
    monkeypatch.setattr(s3, 'presign_download',
                        lambda *a, **k: pytest.fail('no URL may be made'))
    response = read(client, wo)
    assert response.status_code == 200
    data = response.json()['data']
    assert (data['state'], data['download_url'], data['expires_at']) == (expected, None, None)
    assert [r.resource for r in rows()] == ['case_records']


def test_a_deletion_asked_after_the_row_was_loaded_gives_no_url(client, case, monkeypatch):
    wo, obj = case
    from integration import case_records
    real = case_records._row
    calls = []

    def row_then_deletion(work_order):
        row = real(work_order)
        if not calls:
            StoredObject.objects.filter(pk=obj.pk).update(delete_requested_at=timezone.now())
        calls.append(1)
        return row
    monkeypatch.setattr(case_records, '_row', row_then_deletion)
    monkeypatch.setattr(s3, 'presign_download',
                        lambda *a, **k: pytest.fail('no URL may be made'))
    response = read(client, wo)
    assert response.status_code == 200
    data = response.json()['data']
    assert (data['state'], data['download_url'], data['expires_at']) == (
        'deleting', None, None)
    assert [(r.resource, r.outcome) for r in rows()] == [
        ('case_records', 'granted'), ('stored_object', 'refused')]


def test_no_file_at_all_reads_none(client, case):
    wo, _obj = case
    CaseRecords.objects.update(stored_object=None)
    data = read(client, wo).json()['data']
    assert (data['state'], data['download_url']) == ('none', None)


# --- The mark ---------------------------------------------------------------------------

def test_staff_mark_the_file_and_read_its_deletion_date(client, case):
    wo, _obj = case
    response = post(client, body(wo))
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    assert answer['version'] == 3
    data = answer['data']
    row = CaseRecords.objects.get()
    assert (row.marked_by_uuid, row.marked_by_role) == (uuid.UUID(ME), 'clinical_manager')
    assert data['uploaded_to_maker'] is True
    assert data['marked_at'] == utc_text(row.marked_at)
    assert data['marked_by_role'] == 'clinical_manager'
    assert data['delete_after'] == utc_text(row.marked_at + timedelta(days=7))
    # A write's answer (stored for replays) never carries a URL.
    assert (data['state'], data['download_url'], data['expires_at']) == ('clean', None, None)
    assert [(r.operation, r.outcome, r.access_reason) for r in rows()] == [
        ('write', 'granted', 'write:uploaded_to_maker')]
    wo.refresh_from_db()
    assert (wo.version, wo.actor_type, str(wo.actor_uuid)) == (3, 'admin', ME)
    again = read(client, wo).json()['data']
    assert again['uploaded_to_maker'] is True and again['download_url']


def test_a_clinical_user_marks_their_own_case_only(client, doctor, patient):
    wo, _obj = make_case(doctor, patient, assignee=OTHER)
    response = post(client, body(wo), role='clinical_user')
    assert response.status_code == 403
    assert CaseRecords.objects.get().marked_at is None
    WorkOrder.objects.filter(pk=wo.pk).update(assignee_uuid=ME)
    assert post(client, body(wo), role='clinical_user').status_code == 200
    assert CaseRecords.objects.get().marked_by_role == 'clinical_user'


@pytest.mark.parametrize('role', ['commercial_manager', 'financial_manager'])
def test_other_roles_cannot_mark(client, case, role):
    assert post(client, body(case[0]), role=role).status_code == 403
    assert CaseRecords.objects.get().marked_at is None


def test_the_mark_too_early_is_409_and_stores_nothing(client, doctor, patient):
    wo, _obj = make_case(doctor, patient, completed=False)
    response = post(client, body(wo))
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'stale_version'
    assert response.json()['current_version'] == 1
    assert CaseRecords.objects.get().marked_at is None
    assert not RemoteWrite.objects.exists()
    assert [(r.operation, r.outcome, r.reason) for r in rows()] == [
        ('write', 'granted', ''), ('write', 'refused', 'stale_version')]


@pytest.mark.parametrize('state', [StoredObject.QUARANTINE, StoredObject.REJECTED])
def test_the_mark_without_a_clean_file_is_409(client, doctor, patient, state):
    wo, _obj = make_case(doctor, patient, state=state)
    assert post(client, body(wo)).status_code == 409
    assert CaseRecords.objects.get().marked_at is None


def test_marking_again_answers_the_current_state(client, case):
    wo, _obj = case
    first = post(client, body(wo)).json()
    marked_at = CaseRecords.objects.get().marked_at
    again = post(client, body(wo, expected=3), sub=OTHER)
    assert again.status_code == 200
    assert again.json()['version'] == 3 and again.json()['data'] == first['data']
    row = CaseRecords.objects.get()
    assert (row.marked_at, str(row.marked_by_uuid)) == (marked_at, ME)


def test_the_same_key_and_body_replays_the_stored_answer(client, case):
    wo, _obj = case
    request = body(wo)
    first = post(client, request)
    again = post(client, request)
    assert again.status_code == 200 and again.json() == first.json()
    assert RemoteWrite.objects.count() == 1
    assert [r.access_reason for r in rows()] == ['write:uploaded_to_maker',
                                                 'replay:uploaded_to_maker']


def test_a_stale_version_is_409(client, case):
    wo, _obj = case
    response = post(client, body(wo, expected=1))
    assert response.status_code == 409 and response.json()['current_version'] == 2
    assert CaseRecords.objects.get().marked_at is None


@pytest.mark.parametrize('changes, status, reason', [
    ({'uploaded_to_maker': False}, 400, 'invalid_body'),
    ({'uploaded_to_maker': 1}, 400, 'invalid_body'),
    ({'marked_at': '2026-11-29T10:00:00Z'}, 403, 'field'),
    ({'state': 'deleted'}, 403, 'field'),
])
def test_bad_changes_are_refused(client, case, changes, status, reason):
    response = post(client, body(case[0], changes))
    assert response.status_code == status
    assert {(r.outcome, r.reason) for r in rows()} == {('refused', reason)}
    assert CaseRecords.objects.get().marked_at is None


def test_an_unsigned_request_is_refused(client, case):
    assert client.get(f'{URL}?id={case[0].pk}').status_code == 401


# --- The staff reason (0.61.0, epic-clinical-ops 11.4) -------------------------------------

def test_a_read_without_a_reason_answers_the_state_and_no_url_and_logs_no_download(
        client, case, monkeypatch):
    wo, _obj = case
    monkeypatch.setattr(s3, 'presign_download',
                        lambda *a, **k: pytest.fail('no URL may be made'))
    response = read(client, wo, reason=None)
    data = response.json()['data']
    assert response.status_code == 200 and data['state'] == 'clean'
    assert data['download_url'] is None and data['expires_at'] is None
    (row,) = rows()
    assert (row.resource, row.outcome, row.access_reason) == ('case_records', 'granted', '')


@pytest.mark.parametrize('reason, text, stored', [
    ('upload_to_maker', None, 'upload_to_maker'),
    ('specialist_review', None, 'specialist_review'),
    ('other', 'Asked by the maker', 'other: Asked by the maker'),
    ('other', 'x' * 40, 'other: ' + 'x' * 40),
])
def test_the_reason_is_stored_on_both_access_rows(client, case, reason, text, stored):
    wo, obj = case
    response = read(client, wo, reason=reason, text=text)
    assert response.status_code == 200 and response.json()['data']['download_url']
    read_row, download_row = rows()
    assert (read_row.resource, read_row.access_reason) == ('case_records', stored)
    assert (download_row.resource, download_row.object_id, download_row.access_reason) == (
        'stored_object', str(obj.pk), stored)
    assert len(stored) <= 50


@pytest.mark.parametrize('reason, text', [
    ('curiosity', None), ('', None), ('other', None), ('other', ''), ('other', 'x' * 41),
    ('upload_to_maker', 'text'), ('Other', 'x'), ('other', 'bad\nline'),
])
def test_a_bad_reason_is_404_no_url_and_a_refused_row(client, case, monkeypatch, reason, text):
    wo, _obj = case
    monkeypatch.setattr(s3, 'presign_download',
                        lambda *a, **k: pytest.fail('no URL may be made'))
    response = read(client, wo, reason=reason, text=text)
    assert response.status_code == 404
    (row,) = rows()
    assert (row.resource, row.outcome, row.reason) == ('case_records', 'refused', 'context')
    assert row.access_reason == reason[:50] and (text or 'zzz') not in row.access_reason


def test_a_clinical_user_not_assigned_is_403_with_any_reason(client, doctor, patient):
    wo, _obj = make_case(doctor, patient, assignee=OTHER)
    for reason in ('upload_to_maker', None):
        assert read(client, wo, role='clinical_user', reason=reason).status_code == 403
    assert not [r for r in rows() if r.outcome == 'granted']
