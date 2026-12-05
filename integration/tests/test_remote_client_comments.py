"""A doctor's free comment on the admin site (epic-clinical-ops 11.9; mytp_core 0.62.0, resource
`client_comment`, area `clients`): the signed read and the versioned, idempotent write keyed by
the doctor's uid, every role of decision 2a (the Financial Manager reads but never writes, a
Clinical User only for a doctor with a live case assigned to them, the Commercial Regional Manager
by home region), the stale-version conflict, the access log rows, the encrypted storage and that
no comment text reaches a log line (AD-23). The admin site is played by its signing key (a fixed,
non-secret test seed); no test reaches the network."""
import logging
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client
from django.utils import timezone

from accounts.models import ClientComment
from integration.models import RemoteAccess, RemoteWrite
from integration.tests.snapshot_rows import ADMIN
from integration.tests.test_remote_patients import ME, OTHER, admin_site, scope  # noqa: F401
from mytp_core import interface
from mytp_core.contracts import ClientCommentData, RemoteRecord
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'admin_site')]

URL = '/api/v1/remote/client-comments'
FIELDS = ['comment', 'comment_at', 'comment_by', 'comment_by_role']
TEXT = 'Prefiere WhatsApp; no llamar por la tarde'


@pytest.fixture
def client():
    return Client()


def _headers(method, url, raw, extra):
    token = interface.sign_request(method, url, raw, audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=extra)
    return {'HTTP_AUTHORIZATION': interface.authorization_header(token),
            'REMOTE_ADDR': '203.0.113.9', 'HTTP_USER_AGENT': 'mytp-admindev-test'}


def read(client, uid, **kwargs):
    url = f'{URL}?id={uid}'
    return client.get(url, **_headers('GET', url, b'', scope(**kwargs)))


def request(doctor, comment=TEXT, expected=1, key=None, **extra):
    return {'idempotency_key': key or str(uuid.uuid4()), 'expected_version': expected,
            'object_id': str(doctor.uid), 'changes': {'comment': comment}, **extra}


def post(client, body, **kwargs):
    raw = interface.json_body(body)
    return client.generic('POST', URL, raw, content_type='application/json',
                          **_headers('POST', URL, raw, scope(**kwargs)))


def rows(**filters):
    return list(RemoteAccess.objects.filter(**filters).order_by('at', 'id'))


def live_case(patient, assignee=ME, stage='in_development'):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage=stage,
                                    actor_type='system', code='TPS-1',
                                    assignee_uuid=uuid.UUID(assignee))


# --- Read -------------------------------------------------------------------------------

def test_a_doctor_with_no_comment_reads_an_empty_text_at_version_1(client, doctor):
    response = read(client, doctor.uid)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    assert answer['object_id'] == str(doctor.uid) and answer['version'] == 1
    assert answer['fields'] == FIELDS
    assert answer['data'] == {'comment': '', 'comment_by': None, 'comment_by_role': '',
                              'comment_at': None}
    [row] = rows()
    assert (row.resource, row.object_id, row.role, row.outcome, row.fields) == (
        'client_comment', str(doctor.uid), 'clinical_manager', 'granted', FIELDS)


@pytest.mark.parametrize('role', ['sysadmin', 'financial_manager', 'commercial_manager',
                                  'commercial_regional_manager', 'clinical_manager'])
def test_every_role_that_opens_the_client_page_reads_it(client, doctor, role):
    ClientComment.objects.create(user=doctor, comment=TEXT, comment_by_uuid=uuid.UUID(OTHER),
                                 comment_by_role='sysadmin', version=3)
    response = read(client, doctor.uid, role=role)
    assert response.status_code == 200
    data = ClientCommentData.model_validate(response.json()['data'])
    assert (data.comment, data.comment_by_role, str(data.comment_by)) == (TEXT, 'sysadmin', OTHER)
    assert response.json()['version'] == 3


def test_an_unknown_erased_or_staff_account_is_a_404(client, doctor, other_doctor):
    assert read(client, uuid.uuid4()).status_code == 404
    assert read(client, 'not-a-uuid').status_code == 404
    type(other_doctor).objects.filter(pk=other_doctor.pk).update(erased_at=timezone.now())
    assert read(client, other_doctor.uid).status_code == 404
    assert {r.reason for r in rows()} == {'not_found'}


def test_another_region_is_refused(client, doctor):
    response = read(client, doctor.uid, regions=('ae',))
    assert response.status_code == 403 and 'data' not in response.json()
    assert [(r.outcome, r.reason) for r in rows()] == [('refused', 'region')]


# --- The scopes -------------------------------------------------------------------------

def test_a_clinical_user_reads_only_a_doctor_with_a_live_case_assigned_to_them(
        client, doctor, patient, other_doctor):
    live_case(patient)
    assert read(client, doctor.uid, role='clinical_user').status_code == 200
    refused = read(client, other_doctor.uid, role='clinical_user')
    assert refused.status_code == 403 and 'data' not in refused.json()
    assert [r.reason for r in rows(outcome='refused')] == ['assigned']


def test_a_case_assigned_to_someone_else_or_closed_does_not_count(client, doctor, patient):
    live_case(patient, assignee=OTHER)
    live_case(patient, stage='closed')
    assert read(client, doctor.uid, role='clinical_user').status_code == 403


def test_the_regional_commercial_manager_reads_by_the_clients_home_region(client, doctor):
    type(doctor).objects.filter(pk=doctor.pk).update(home_region='ae')
    assert read(client, doctor.uid, role='commercial_regional_manager',
                regions=('ae',)).status_code == 200
    refused = read(client, doctor.uid, role='commercial_regional_manager', regions=('eu',))
    assert refused.status_code == 403
    assert [r.reason for r in rows(outcome='refused')] == ['region']


# --- Write ------------------------------------------------------------------------------

@pytest.mark.parametrize('role', ['sysadmin', 'commercial_manager', 'clinical_manager'])
def test_a_writer_stores_the_text_with_author_role_and_time_and_raises_the_version(
        client, doctor, role, caplog):
    caplog.set_level(logging.DEBUG)
    response = post(client, request(doctor), role=role)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    assert answer['version'] == 2 and answer['object_id'] == str(doctor.uid)
    assert answer['data']['comment'] == TEXT
    assert answer['data']['comment_by'] == ME and answer['data']['comment_by_role'] == role
    assert answer['data']['comment_at']
    row = ClientComment.objects.get(user=doctor)
    assert (row.comment, str(row.comment_by_uuid), row.comment_by_role, row.version) == (
        TEXT, ME, role, 2)
    # The text is stored encrypted and in no log line (AD-23).
    with connection.cursor() as cursor:
        cursor.execute('select comment from accounts_clientcomment')
        assert TEXT not in cursor.fetchone()[0]
    assert TEXT not in caplog.text
    [granted] = rows(outcome='granted')
    assert (granted.operation, granted.access_reason) == ('write', 'write:comment')
    # A second write continues from the new version.
    again = post(client, request(doctor, comment='Otro', expected=2), role=role)
    assert again.status_code == 200 and again.json()['version'] == 3
    assert read(client, doctor.uid).json()['data']['comment'] == 'Otro'


def test_the_text_is_trimmed_and_line_ends_normalised_and_an_empty_text_clears(client, doctor):
    assert post(client, request(doctor, comment='  uno\r\ndos \r\n')).status_code == 200
    assert ClientComment.objects.get(user=doctor).comment == 'uno\ndos'
    assert post(client, request(doctor, comment='', expected=2)).status_code == 200
    row = ClientComment.objects.get(user=doctor)
    assert (row.comment, row.version) == ('', 3)
    assert row.comment_by_uuid is not None


def test_a_stale_version_is_a_409_with_the_current_one_and_changes_nothing(client, doctor):
    assert post(client, request(doctor)).status_code == 200
    stale = post(client, request(doctor, comment='Late', expected=1))
    assert stale.status_code == 409
    assert stale.json()['error']['code'] == 'stale_version' and stale.json()['current_version'] == 2
    assert ClientComment.objects.get(user=doctor).comment == TEXT
    assert [(r.outcome, r.reason) for r in rows(outcome='refused')] == [
        ('refused', 'stale_version')]
    # The first write of a doctor with no row must also name version 1.
    assert post(client, request(doctor, expected=7)).status_code == 409


def test_the_same_key_and_body_is_applied_once_and_answered_again(client, doctor):
    body = request(doctor)
    first = post(client, body)
    again = post(client, body)
    assert first.status_code == again.status_code == 200
    assert first.json()['version'] == again.json()['version'] == 2
    assert ClientComment.objects.get(user=doctor).version == 2
    assert RemoteWrite.objects.filter(resource='client_comment').count() == 1
    assert {r.access_reason for r in rows(outcome='granted', operation='write')} == {
        'write:comment', 'replay:comment'}


def test_the_same_key_with_another_text_is_422_and_changes_nothing(client, doctor):
    key = str(uuid.uuid4())
    assert post(client, request(doctor, key=key)).status_code == 200
    response = post(client, request(doctor, comment='Other', expected=2, key=key))
    assert response.status_code == 422
    assert response.json()['error']['code'] == 'idempotency_key_reused'
    assert ClientComment.objects.get(user=doctor).comment == TEXT


def test_the_financial_manager_may_not_write_and_nothing_changes(client, doctor):
    response = post(client, request(doctor), role='financial_manager')
    assert response.status_code == 403
    assert not ClientComment.objects.exists()
    assert [(r.outcome, r.reason) for r in rows(operation='write')] == [('refused', 'field')]


@pytest.mark.parametrize('changes', [
    {}, {'comment': None}, {'comment': 5}, {'comment': 'x' * 4001}, {'comment_by': ME},
    {'comment': 'a', 'comment_at': '2026-12-05T10:00:00Z'}])
def test_a_body_outside_the_closed_changes_is_refused(client, doctor, changes):
    body = request(doctor)
    body['changes'] = changes
    assert post(client, body).status_code in (400, 403)
    assert not ClientComment.objects.exists()


def test_a_clinical_user_writes_only_for_a_doctor_with_a_live_case_assigned_to_them(
        client, doctor, patient, other_doctor):
    live_case(patient)
    ok = post(client, request(doctor), role='clinical_user')
    assert ok.status_code == 200 and ok.json()['data']['comment_by_role'] == 'clinical_user'
    refused = post(client, request(other_doctor), role='clinical_user')
    assert refused.status_code == 403
    assert not ClientComment.objects.filter(user=other_doctor).exists()


def test_the_regional_manager_writes_only_for_their_home_region(client, doctor):
    type(doctor).objects.filter(pk=doctor.pk).update(home_region='ae')
    refused = post(client, request(doctor), role='commercial_regional_manager',
                   regions=('eu',))
    assert refused.status_code == 403 and not ClientComment.objects.exists()
    ok = post(client, request(doctor), role='commercial_regional_manager', regions=('ae',))
    assert ok.status_code == 200


def test_a_write_naming_another_record_or_an_unknown_doctor_is_a_404(client, doctor):
    body = request(doctor)
    body['object_id'] = str(uuid.uuid4())
    assert post(client, body).status_code == 404
    assert not ClientComment.objects.exists()


def test_a_write_with_no_object_id_is_a_404_not_a_default_record(client, doctor):
    body = request(doctor)
    del body['object_id']
    assert post(client, body).status_code == 404


def test_the_erasure_deletes_the_comment(client, doctor, settings):
    settings.ACCOUNT_ERASURE_RETENTION_DAYS = 30
    from accounts.erasure import erase_user
    assert post(client, request(doctor)).status_code == 200
    staff = get_user_model().objects.create_superuser('staff@example.net', 'pw-for-tests-Only1!')
    erase_user(doctor, by=staff)
    assert not ClientComment.objects.exists()
