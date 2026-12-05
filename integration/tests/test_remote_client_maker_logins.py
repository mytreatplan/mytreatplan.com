"""A doctor's maker logins, listed (epic-clinical-ops 11.9; mytp_core 0.62.0, resource
`client_maker_login`, area `work_orders`): `GET /api/v1/remote/client-maker-logins?client_uid=`,
the list of the client page's Maker logins section. It carries the maker, the other name and the
saved date, never a username or a password (which are not even decrypted); every listed login is
logged; a Clinical User lists only the logins of a doctor with a live case assigned to them. The
admin site is played by its signing key (a fixed, non-secret test seed); no test reaches the
network."""
import logging
import uuid
from unittest import mock

import pytest
from django.test import Client

from accounts import makers
from integration import remote as remote_module
from integration.models import RemoteAccess
from integration.tests.snapshot_rows import ADMIN
from integration.tests.test_remote_patients import ME, OTHER, admin_site, scope  # noqa: F401
from mytp_core import interface
from mytp_core.contracts import ClientMakerLoginData, RemoteList
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'admin_site')]

URL = '/api/v1/remote/client-maker-logins'
USERNAME = 'dr.espuny.aux77'
SECRET = 'S3cr3t-Pa55word!zq'
FIELDS = ['maker', 'other_name', 'saved_at']


@pytest.fixture
def client():
    return Client()


@pytest.fixture
def logins(doctor):
    return {
        'spark': makers.save(doctor, 'spark', {'username': USERNAME, 'password': SECRET}),
        'invisalign': makers.save(doctor, 'invisalign',
                                  {'username': USERNAME, 'password': SECRET}),
        'other': makers.save(doctor, 'other', {'username': USERNAME, 'password': SECRET},
                             other_name='Clearcorrect'),
    }


def listing(client, query, **kwargs):
    url = f'{URL}?{query}' if query else URL
    token = interface.sign_request('GET', url, b'', audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=scope(**kwargs))
    return client.get(url, HTTP_AUTHORIZATION=interface.authorization_header(token),
                      REMOTE_ADDR='203.0.113.9', HTTP_USER_AGENT='mytp-admindev-test')


def of(client, doctor, **kwargs):
    return listing(client, f'client_uid={doctor.uid}', **kwargs)


def rows(**filters):
    return list(RemoteAccess.objects.filter(**filters).order_by('at', 'id'))


@pytest.mark.parametrize('role', ['sysadmin', 'clinical_manager'])
def test_a_manager_lists_the_doctors_logins_without_a_secret(client, doctor, logins, role,
                                                              caplog):
    caplog.set_level(logging.DEBUG)
    response = of(client, doctor, role=role)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    listed = RemoteList.model_validate(answer)
    assert answer['fields'] == FIELDS and not answer.get('truncated')
    # The named makers in their order, then the others by name.
    assert [record['data']['maker'] for record in answer['records']] == [
        'invisalign', 'spark', 'other']
    assert [str(record.object_id) for record in listed.records] == [
        str(logins['invisalign']), str(logins['spark']), str(logins['other'])]
    last = answer['records'][-1]['data']
    assert last['other_name'] == 'Clearcorrect' and last['saved_at'].endswith('Z')
    for record in listed.records:
        ClientMakerLoginData.model_validate(record.data)
    text = response.content.decode()
    for secret in (USERNAME, SECRET, 'username', 'password'):
        assert secret not in text and secret not in caplog.text
    granted = rows(outcome='granted')
    assert len(granted) == 3
    assert {(r.resource, r.role, r.access_reason, tuple(r.fields)) for r in granted} == {
        ('client_maker_login', role, 'list', tuple(FIELDS))}
    assert {r.object_id for r in granted} == {str(login) for login in logins.values()}


def test_no_secret_is_decrypted_to_list(client, doctor, logins):
    from mytp_core import crypto
    seen = []
    real = crypto.EncryptedFieldMixin.from_db_value

    def counting(self, value, expression, connection):
        seen.append(self.name)
        return real(self, value, expression, connection)
    with mock.patch.object(crypto.EncryptedFieldMixin, 'from_db_value', counting):
        assert of(client, doctor).status_code == 200
    assert 'username' not in seen and 'password' not in seen


def test_a_doctor_with_no_login_lists_nothing_and_logs_one_row(client, doctor):
    response = of(client, doctor)
    assert response.status_code == 200 and response.json()['records'] == []
    [row] = rows()
    assert (row.outcome, row.object_id) == ('granted', '')


def test_another_doctors_logins_are_not_listed(client, doctor, other_doctor, logins):
    makers.save(other_doctor, 'angel', {'username': 'x', 'password': 'y'})
    makes = [r['data']['maker'] for r in of(client, other_doctor).json()['records']]
    assert makes == ['angel']
    assert len(of(client, doctor).json()['records']) == 3


def test_an_unknown_doctor_lists_nothing(client, logins):
    response = listing(client, f'client_uid={uuid.uuid4()}')
    assert response.status_code == 200 and response.json()['records'] == []


@pytest.mark.parametrize('query', ['', 'client_uid=nope', 'client_uid=', 'x=1',
                                   'client_uid=1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b&x=1',
                                   'client_uid=1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b'
                                   '&client_uid=1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b'])
def test_a_bad_filter_is_a_400_and_logged_refused(client, logins, query):
    response = listing(client, query)
    assert response.status_code == 400 and 'records' not in response.json()
    assert [(r.outcome, r.reason) for r in rows()] == [('refused', 'query')]


@pytest.mark.parametrize('role', ['financial_manager', 'commercial_manager',
                                  'commercial_regional_manager'])
def test_the_sales_and_finance_roles_are_refused(client, doctor, logins, role):
    response = of(client, doctor, role=role)
    assert response.status_code == 403 and 'records' not in response.json()
    assert [(r.outcome, r.reason) for r in rows()] == [('refused', 'role')]


def test_another_region_is_refused(client, doctor, logins):
    assert of(client, doctor, regions=('ae',)).status_code == 403


def test_a_clinical_user_lists_only_with_a_live_case_of_the_doctor_assigned_to_them(
        client, doctor, patient, logins):
    assert of(client, doctor, role='clinical_user').json()['records'] == []
    WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage='assigned',
                             actor_type='system', code='TPS-1',
                             assignee_uuid=uuid.UUID(ME))
    response = of(client, doctor, role='clinical_user')
    assert response.status_code == 200 and len(response.json()['records']) == 3
    stranger = of(client, doctor, role='clinical_user', sub=OTHER)
    assert stranger.json()['records'] == []


def test_a_case_that_is_closed_does_not_count_for_a_clinical_user(client, doctor, patient,
                                                                  logins):
    WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage='closed',
                             actor_type='system', code='TPS-1',
                             assignee_uuid=uuid.UUID(ME))
    assert of(client, doctor, role='clinical_user').json()['records'] == []


def test_when_the_log_cannot_be_written_nothing_is_returned(client, doctor, logins):
    with mock.patch.object(remote_module.access_log.RemoteAccess.objects, 'bulk_create',
                           side_effect=RuntimeError):
        response = of(client, doctor)
    assert response.status_code == 503 and 'records' not in response.json()
