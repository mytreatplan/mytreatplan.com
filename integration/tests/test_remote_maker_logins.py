"""The reveal of a doctor's maker login (epic-clinical-ops 11.5; mytp_core 0.49.0, resource
`maker_login`, area `work_orders`): the signed read keyed by the login's UUID and naming its work
order, with every row of the plan's I/O matrix, its access log rows (the work order's UUID as the
access reason, never a value) and the work order's `maker_login`. The admin site is played by its
signing key (a fixed, non-secret test seed); no test reaches the network."""
import logging
import uuid
from unittest import mock

import pytest
from django.test import Client

from accounts import makers, makers_remote
from accounts.models import MakerLogin
from integration import remote as remote_module
from integration import work_orders as work_orders_read
from integration.models import RemoteAccess
from integration.tests.snapshot_rows import ADMIN
from mytp_core import interface
from mytp_core.contracts import MakerLoginData, RemoteRecord
from patients import service
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'admin_site')]

URL = '/api/v1/remote/maker-logins'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
OTHER = '0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d'
USERNAME = 'dr.espuny.aux77'
SECRET = 'S3cr3t-Pa55word!zq'
FIELDS = ['maker', 'other_name', 'password', 'username']


@pytest.fixture
def admin_site(interface_settings):
    interface_settings.INTERFACE_ADMIN_SITE = 'admindev'
    return interface_settings


@pytest.fixture
def client():
    return Client()


@pytest.fixture
def login(doctor):
    return makers.save(doctor, 'invisalign', {'username': USERNAME, 'password': SECRET})


@pytest.fixture(autouse=True)
def line():
    """The order line's maker of every case here: Invisalign (the login's own maker)."""
    with mock.patch.object(work_orders_read, '_maker_code',
                           return_value=('invisalign', '')) as patched:
        yield patched


@pytest.fixture
def case(patient):
    return WorkOrder.objects.create(patient=patient, stage='assigned', actor_type='system',
                                    code='TPS-1', assignee_uuid=None)


def scope(role='clinical_manager', sub=ME, regions=('ae', 'eu')):
    return {'sub': sub, 'role': role, 'regions': list(regions)}


def _headers(method, url, raw, extra):
    token = interface.sign_request(method, url, raw, audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=extra)
    return {'HTTP_AUTHORIZATION': interface.authorization_header(token),
            'REMOTE_ADDR': '203.0.113.9', 'HTTP_USER_AGENT': 'mytp-admindev-test'}


def reveal(client, login_id, work_order_id, **kwargs):
    url = f'{URL}?id={login_id}&work_order={work_order_id}'
    return client.get(url, **_headers('GET', url, b'', scope(**kwargs)))


def rows(**filters):
    return list(RemoteAccess.objects.filter(**filters).order_by('at', 'id'))


# --- Happy path -----------------------------------------------------------------------------

@pytest.mark.parametrize('role', ['sysadmin', 'clinical_manager'])
def test_staff_reveal_the_login_once_and_the_view_is_logged_without_a_value(
        client, login, case, role, caplog):
    caplog.set_level(logging.DEBUG)
    response = reveal(client, login, case.pk, role=role)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    MakerLoginData.model_validate(answer['data'])
    assert answer['object_id'] == str(login) and answer['fields'] == FIELDS
    assert answer['data'] == {'maker': 'invisalign', 'other_name': '', 'username': USERNAME,
                              'password': SECRET}
    [row] = rows()
    assert (row.resource, row.object_id, row.role, row.outcome, row.operation) == (
        'maker_login', str(login), role, 'granted', 'read')
    assert (str(row.actor_uuid), row.fields, row.access_reason) == (ME, FIELDS, str(case.pk))
    assert (row.source_site, row.source_ip) == ('admindev', '203.0.113.9')
    for text in (row.reason, row.access_reason, str(row.fields), caplog.text):
        assert USERNAME not in text and SECRET not in text


# --- Only requested decrypted ---------------------------------------------------------------

def test_build_receives_only_the_decided_fields_so_nothing_else_is_decrypted(
        client, login, case):
    real = makers_remote.build
    with mock.patch.object(makers_remote, 'build', wraps=real) as build:
        assert reveal(client, login, case.pk).status_code == 200
    assert build.call_args.args[1] == FIELDS
    # A narrower decision: the framework passes exactly the fields the rule grants.
    from mytp_core import access
    narrow = access.Decision(True, '', frozenset({'maker'}))
    with mock.patch.object(access, 'decide', return_value=narrow), \
            mock.patch.object(access, 'decide_list', return_value=narrow), \
            mock.patch.object(makers_remote, 'build', wraps=real) as build:
        answer = reveal(client, login, case.pk).json()
    assert build.call_args.args[1] == ['maker']
    assert answer['fields'] == ['maker'] and answer['data'] == {'maker': 'invisalign'}
    assert USERNAME not in str(answer) and SECRET not in str(answer)


def test_the_other_resources_keep_their_one_argument_build(client, case):
    url = f'/api/v1/remote/work-orders?id={case.pk}'
    response = client.get(url, **_headers('GET', url, b'', scope()))
    assert response.status_code == 200


# --- Clinical User --------------------------------------------------------------------------

def test_a_clinical_user_assigned_a_live_work_order_of_the_doctor_reveals(
        client, login, case):
    WorkOrder.objects.filter(pk=case.pk).update(assignee_uuid=OTHER)
    response = reveal(client, login, case.pk, role='clinical_user', sub=OTHER)
    assert response.status_code == 200
    assert response.json()['data']['password'] == SECRET
    [row] = rows()
    assert (row.outcome, row.role, row.access_reason) == ('granted', 'clinical_user', str(case.pk))


def test_a_clinical_user_with_no_live_work_order_of_the_doctor_is_refused_and_logged(
        client, login, case):
    response = reveal(client, login, case.pk, role='clinical_user', sub=OTHER)
    assert response.status_code == 403 and 'no-store' in response['Cache-Control']
    assert SECRET not in response.content.decode()
    [row] = rows()
    assert (row.outcome, row.reason, row.fields, row.access_reason) == (
        'refused', 'assigned', [], str(case.pk))


def test_a_work_order_assigned_to_someone_else_or_closed_does_not_count(client, login, case):
    WorkOrder.objects.filter(pk=case.pk).update(assignee_uuid=ME)
    assert reveal(client, login, case.pk, role='clinical_user', sub=OTHER).status_code == 403
    WorkOrder.objects.filter(pk=case.pk).update(assignee_uuid=OTHER, stage='closed')
    assert reveal(client, login, case.pk, role='clinical_user', sub=OTHER).status_code == 403


@pytest.mark.parametrize('role', ['financial_manager', 'commercial_manager',
                                  'commercial_regional_manager'])
def test_the_sales_and_finance_roles_are_refused(client, login, case, role):
    response = reveal(client, login, case.pk, role=role)
    assert response.status_code == 403
    assert rows()[0].outcome == 'refused' and rows()[0].reason == 'role'


def test_an_unassigned_clinical_user_always_gets_403_even_for_a_mismatched_pair(
        client, login, case, other_doctor):
    patient = service.create_patient(other_doctor, first_name='Bea', surname='Gil',
                                     actor=service.Actor('doctor', other_doctor.uid))
    stranger = WorkOrder.objects.create(patient=patient, stage='assigned', actor_type='system',
                                        code='TPS-OTHER')
    for work_order in (case.pk, stranger.pk):
        assert reveal(client, login, work_order, role='clinical_user',
                      sub=OTHER).status_code == 403
    assert {row.reason for row in rows()} == {'assigned'}


# --- Only granted secrets are decrypted -----------------------------------------------------

@pytest.fixture
def decrypts():
    from mytp_core import crypto
    seen = []
    real = crypto.EncryptedFieldMixin.from_db_value

    def counting(self, value, expression, connection):
        seen.append(self.name)
        return real(self, value, expression, connection)
    with mock.patch.object(crypto.EncryptedFieldMixin, 'from_db_value', counting):
        yield seen


def test_a_refused_call_decrypts_nothing(client, login, case, decrypts, other_doctor):
    reveal(client, login, case.pk, role='clinical_user', sub=OTHER)       # unassigned
    reveal(client, login, uuid.uuid4())                                    # mismatched
    with mock.patch.object(remote_module.access_log, '_create', side_effect=RuntimeError):
        assert reveal(client, login, case.pk).status_code == 503          # log fails
    assert 'username' not in decrypts and 'password' not in decrypts


def test_a_grant_of_fewer_fields_decrypts_only_those(client, login, case, decrypts):
    from mytp_core import access
    narrow = access.Decision(True, '', frozenset({'maker', 'username'}))
    with mock.patch.object(access, 'decide', return_value=narrow), \
            mock.patch.object(access, 'decide_list', return_value=narrow):
        assert reveal(client, login, case.pk).status_code == 200
    assert 'username' in decrypts and 'password' not in decrypts


# --- Mismatched case ------------------------------------------------------------------------

def test_a_work_order_of_another_doctor_is_refused_and_logged(client, login, other_doctor):
    patient = service.create_patient(other_doctor, first_name='Bea', surname='Gil',
                                     actor=service.Actor('doctor', other_doctor.uid))
    case = WorkOrder.objects.create(patient=patient, stage='assigned', actor_type='system',
                                    code='TPS-OTHER')
    response = reveal(client, login, case.pk)
    assert response.status_code == 404
    assert SECRET not in response.content.decode()
    [row] = rows()
    assert (row.outcome, row.reason, row.fields, row.access_reason) == (
        'refused', 'context', [], str(case.pk))


@pytest.mark.parametrize('work_order', ['', 'not-a-uuid', str(uuid.uuid4())])
def test_a_missing_malformed_or_unknown_work_order_is_refused(client, login, case, work_order):
    response = reveal(client, login, work_order)
    assert response.status_code == 404
    assert rows()[0].outcome == 'refused'


def test_no_work_order_parameter_is_refused(client, login, case):
    url = f'{URL}?id={login}'
    response = client.get(url, **_headers('GET', url, b'', scope()))
    assert response.status_code == 404 and SECRET not in response.content.decode()


def test_an_unknown_login_is_a_404(client, case):
    response = reveal(client, uuid.uuid4(), case.pk)
    assert response.status_code == 404
    assert (rows()[0].outcome, rows()[0].access_reason) == ('refused', str(case.pk))


def test_a_region_outside_the_tokens_is_refused(client, login, case):
    response = reveal(client, login, case.pk, regions=('ae',))
    assert response.status_code == 403 and rows()[0].reason == 'region'
    assert rows()[0].access_reason == str(case.pk)


def test_a_malformed_work_order_is_logged_as_asked_cut_to_50(client, login, case):
    assert reveal(client, login, 'x' * 80).status_code == 404
    assert rows()[0].access_reason == 'x' * 50


# --- Log fails ------------------------------------------------------------------------------

def test_when_the_log_cannot_be_written_nothing_is_returned(client, login, case):
    with mock.patch.object(remote_module.access_log, '_create', side_effect=RuntimeError):
        response = reveal(client, login, case.pk)
    assert response.status_code == 503
    assert SECRET not in response.content.decode() and USERNAME not in response.content.decode()


def test_any_login_of_the_doctor_is_revealed_against_any_case_of_the_doctor(
        client, doctor, login, case, line):
    """Epic-clinical-ops 11.9 (decision 3a): the client page reveals a login of any maker with
    the client's newest live case as the logged case, so the case's own maker no longer has to
    match (11.5 required it). The case still has to be the login's doctor's."""
    spark = makers.save(doctor, 'spark', {'username': USERNAME, 'password': SECRET})
    response = reveal(client, spark, case.pk)
    assert response.status_code == 200
    [row] = rows()
    assert (row.outcome, row.access_reason, row.fields) == (
        'granted', str(case.pk), ['maker', 'other_name', 'password', 'username'])
    line.return_value = ('undecided', '')
    assert reveal(client, login, case.pk).status_code == 200


# --- The work order's maker_login ----------------------------------------------------------

@pytest.mark.parametrize('line, saved, found', [
    (None, 'invisalign', False),
    (('', ''), 'invisalign', False),
    (('undecided', ''), 'invisalign', False),
    (('invisalign', ''), 'invisalign', True),
    (('spark', ''), 'invisalign', False),
    (('other', 'Dental Lab X'), None, False),
    (('other', ''), None, False),
])
def test_the_work_order_names_the_login_of_its_maker(doctor, case, line, saved, found):
    login_id = makers.save(doctor, saved, {'username': USERNAME, 'password': SECRET}) \
        if saved else None
    WorkOrder.objects.filter(pk=case.pk).update(order_line_id=uuid.uuid4())
    case.refresh_from_db()
    with mock.patch('payments.models.OrderLine.objects') as objects:
        objects.filter.return_value.values_list.return_value.first.return_value = line
        data = work_orders_read.build(case)
    assert data['maker_login'] == (str(login_id) if found else None)
    assert USERNAME not in str(data) and SECRET not in str(data)


def test_an_other_maker_matches_the_saved_name_case_insensitively(doctor, case, line):
    login_id = makers.add_other(doctor, 'Dental Lab X', {'username': USERNAME,
                                                          'password': SECRET})
    line.return_value = ('other', 'dental lab x')
    assert work_orders_read.build(case)['maker_login'] == str(login_id)
    line.return_value = ('other', 'Another Lab')
    assert work_orders_read.build(case)['maker_login'] is None


def test_a_manual_work_order_has_no_login(doctor, case, login, line):
    line.return_value = ('', '')
    assert work_orders_read.build(case)['maker_login'] is None
    assert MakerLogin.objects.count() == 1


# --- The logged case must be live, and a Clinical User's own (11.9, decision 3a) -----------------

def _refused_context(response, case):
    assert response.status_code == 404 and SECRET not in response.content.decode()
    [row] = rows()
    assert (row.outcome, row.reason, row.fields, row.access_reason) == (
        'refused', 'context', [], str(case.pk))


def _second_patient(doctor):
    return service.create_patient(doctor, first_name='Bea', surname='Gil',
                                  actor=service.Actor('doctor', doctor.uid))


def test_a_clinical_user_cannot_log_a_reveal_against_another_specialists_case(
        client, login, case, doctor):
    WorkOrder.objects.filter(pk=case.pk).update(assignee_uuid=OTHER)
    other = WorkOrder.objects.create(patient=_second_patient(doctor), stage='assigned', actor_type='system',
                                     code='TPS-2', assignee_uuid=ME)
    # Holding live case A, they log against B (the same doctor's, someone else's): 404 + refused.
    _refused_context(reveal(client, login, other.pk, role='clinical_user', sub=OTHER), other)
    RemoteAccess.objects.all().delete()
    assert reveal(client, login, case.pk, role='clinical_user', sub=OTHER).status_code == 200


def test_a_clinical_user_cannot_log_against_a_closed_case_even_their_own(client, login, case,
                                                                        patient):
    WorkOrder.objects.filter(pk=case.pk).update(assignee_uuid=OTHER)
    closed = WorkOrder.objects.create(patient=patient, stage='closed', actor_type='system',
                                      code='TPS-3', assignee_uuid=OTHER)
    _refused_context(reveal(client, login, closed.pk, role='clinical_user', sub=OTHER), closed)


@pytest.mark.parametrize('role', ['sysadmin', 'clinical_manager'])
def test_a_manager_cannot_log_a_reveal_against_a_closed_case(client, login, case, role):
    WorkOrder.objects.filter(pk=case.pk).update(stage='closed')
    _refused_context(reveal(client, login, case.pk, role=role), case)


def test_a_deleted_case_is_unknown_so_the_reveal_is_refused(client, login, case):
    pk = case.pk
    case.delete()
    response = reveal(client, login, pk)
    assert response.status_code == 404 and SECRET not in response.content.decode()
    assert [(r.outcome, r.reason) for r in rows()] == [('refused', 'context')]


def test_a_manager_may_log_against_any_live_case_of_the_doctor(client, login, case, doctor):
    other = WorkOrder.objects.create(patient=_second_patient(doctor), stage='in_development',
                                     actor_type='system', code='TPS-4', assignee_uuid=OTHER)
    assert reveal(client, login, other.pk).status_code == 200
