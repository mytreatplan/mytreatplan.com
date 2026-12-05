"""The patient list of the admin site (epic-clinical-ops 11.6; mytp_core 0.46.0, resource
`patient`): `POST /api/v1/remote/patients/search` with the query in the signed body: the search
by code prefix and by name (accent- and case-blind, compared in the region), the status filter,
the paging with its total, the Clinical User's assigned-only scope, the refusals, the access
log rows and that no name or search term reaches a log line or a URL (AD-23). The admin site is
played by its signing key (a fixed, non-secret test seed); no test reaches the network."""
import logging
import uuid
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from integration.models import RemoteAccess
from integration.tests.snapshot_rows import ADMIN
from integration.tests.test_remote_patients import ME, OTHER, admin_site, scope  # noqa: F401
from mytp_core import interface
from mytp_core.contracts import PatientData, RemoteList
from patients import service
from patients.models import Patient, WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'admin_site')]

URL = '/api/v1/remote/patients/search'
LIST_FIELDS = ['code', 'delete', 'due_at', 'first_name', 'status', 'surname']


@pytest.fixture
def client():
    return Client()


def search(client, query=None, raw=None, **kwargs):
    raw = raw if raw is not None else interface.json_body(query or {})
    token = interface.sign_request('POST', URL, raw, audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=scope(**kwargs))
    return client.generic('POST', URL, raw, content_type='application/json',
                          HTTP_AUTHORIZATION=interface.authorization_header(token),
                          REMOTE_ADDR='203.0.113.9', HTTP_USER_AGENT='mytp-admindev-test')


def make(doctor, first, surname, status='active', age=0):
    patient = service.create_patient(doctor, first_name=first, surname=surname,
                                     actor=service.Actor('doctor', doctor.uid))
    Patient.objects.filter(pk=patient.pk).update(
        status=status, created_at=timezone.now() - timedelta(minutes=age))
    patient.refresh_from_db()
    return patient


def codes(response):
    return [record['data']['code'] for record in response.json()['records']]


def case_of(patient, assignee=ME, stage='in_development'):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage=stage,
                                    actor_type='system', code='TPS-1',
                                    assignee_uuid=uuid.UUID(assignee))


@pytest.fixture
def people(doctor):
    return {'garcia': make(doctor, 'Ana', 'García', age=1),
            'lopez': make(doctor, 'Luis', 'López Ramírez', age=2),
            'ruiz': make(doctor, 'Marta', 'Ruiz', status='inactive', age=3),
            'gone': make(doctor, 'Pablo', 'Gómez', status='deleting', age=4),
            'erased': make(doctor, 'Eva', 'Garcia Borrada', status='erased', age=5)}


def test_the_default_list_is_the_active_patients_newest_first_and_names_the_page(
        client, people):
    response = search(client)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    listed = RemoteList.model_validate(answer)
    assert (listed.page, listed.pages, listed.total, listed.truncated) == (1, 1, 2, False)
    assert answer['fields'] == LIST_FIELDS
    assert codes(response) == [people['garcia'].code, people['lopez'].code]
    for record in answer['records']:
        PatientData.model_validate(record['data'])
        assert set(record['data']) == set(LIST_FIELDS) and record['version'] == 1
    first = answer['records'][0]
    assert first['object_id'] == str(people['garcia'].pk)
    assert (first['data']['first_name'], first['data']['surname']) == ('Ana', 'García')


@pytest.mark.parametrize('status, expected', [
    ('active', ['garcia', 'lopez']), ('inactive', ['ruiz']), ('deleting', ['gone']),
    ('all', ['garcia', 'lopez', 'ruiz', 'gone'])])
def test_the_status_filter_and_erased_patients_never(client, people, status, expected):
    response = search(client, {'status': status})
    assert codes(response) == [people[name].code for name in expected]
    assert response.json()['total'] == len(expected)


def test_search_by_code_prefix_is_case_blind(client, people):
    code = people['lopez'].code
    assert codes(search(client, {'q': code.lower()})) == [code]
    assert codes(search(client, {'q': code[:4]})) == [p.code for p in (
        people['garcia'], people['lopez']) if p.code.startswith(code[:4])]
    assert codes(search(client, {'q': 'ZZ-NONE'})) == []


@pytest.mark.parametrize('q', ['garcia', 'GARCÍA', 'García', 'gárcia', ' garcia '])
def test_search_by_name_is_accent_and_case_blind(client, people, q):
    # The erased patient never matches, and the status filter still applies.
    assert codes(search(client, {'q': q})) == [people['garcia'].code]


def test_every_word_of_a_name_search_must_match(client, people):
    assert codes(search(client, {'q': 'lopez ramirez'})) == [people['lopez'].code]
    assert codes(search(client, {'q': 'ana ramirez'})) == []
    assert codes(search(client, {'q': 'ramírez luis', 'status': 'all'})) == [
        people['lopez'].code]


def test_a_search_matches_the_stored_names_not_the_reference(client, doctor):
    patient = service.create_patient(doctor, reference='Secret Ref', first_name='Ana',
                                     actor=service.Actor('doctor', doctor.uid))
    assert codes(search(client, {'q': 'secret'})) == []
    assert codes(search(client, {'q': 'ana'})) == [patient.code]


def test_paging_gives_50_per_page_with_the_total_and_the_page_count(client, doctor):
    made = [make(doctor, f'N{i:03d}', 'Lista', age=i) for i in range(120)]
    one = search(client, {'page': 1})
    assert (one.json()['page'], one.json()['pages'], one.json()['total']) == (1, 3, 120)
    assert len(codes(one)) == 50
    assert codes(one) == [p.code for p in made[:50]]
    assert codes(search(client, {'page': 3})) == [p.code for p in made[100:]]
    beyond = search(client, {'page': 4}).json()
    assert beyond['records'] == [] and beyond['pages'] == 3 and beyond['total'] == 120
    # A search is paged the same way.
    narrowed = search(client, {'q': 'lista', 'page': 2}).json()
    assert (narrowed['total'], narrowed['pages'], len(narrowed['records'])) == (120, 3, 50)


def test_an_empty_list_has_no_pages(client):
    answer = search(client).json()
    assert (answer['records'], answer['total'], answer['pages'], answer['page']) == (
        [], 0, 0, 1)


def test_a_patient_with_no_work_order_is_listed(client, people):
    assert people['garcia'].code in codes(search(client))
    assert not WorkOrder.objects.exists()


def test_the_list_logs_every_listed_patient_in_the_access_log_without_the_query(
        client, people, caplog):
    caplog.set_level(logging.DEBUG)
    search(client, {'q': 'garcía'})
    log = RemoteAccess.objects.order_by('at', 'id')
    assert [(r.resource, r.operation, r.outcome, r.access_reason, r.object_id) for r in log] == [
        ('patient', 'read', 'granted', 'list', str(people['garcia'].pk))]
    assert list(log[0].fields) == LIST_FIELDS
    # AD-23: neither the term nor a name in any log line.
    for secret in ('garc', 'Garc', 'Ana', 'Ramírez'):
        assert secret not in caplog.text


def test_an_empty_answer_logs_one_row_without_an_object_id(client, people):
    search(client, {'q': 'nobody'})
    [row] = RemoteAccess.objects.all()
    assert (row.outcome, row.access_reason, row.object_id) == ('granted', 'list', '')


@pytest.mark.parametrize('role', ['sysadmin', 'clinical_manager'])
def test_the_managers_list_every_patient(client, people, role):
    case_of(people['ruiz'], assignee=OTHER)
    assert len(codes(search(client, {'status': 'all'}, role=role))) == 4


@pytest.mark.parametrize('role', ['commercial_manager', 'financial_manager',
                                  'commercial_regional_manager'])
def test_every_sales_and_finance_role_is_refused(client, people, role):
    response = search(client, role=role)
    assert response.status_code == 403 and 'records' not in response.json()
    assert {(r.outcome, r.reason) for r in RemoteAccess.objects.all()} == {
        ('refused', 'role')}


def test_another_region_is_refused(client, people):
    assert search(client, regions=('ae',)).status_code == 403


def test_a_clinical_user_lists_only_patients_with_a_live_case_assigned_to_them(
        client, people):
    case_of(people['garcia'])
    case_of(people['lopez'], assignee=OTHER)
    case_of(people['ruiz'], stage='closed')
    response = search(client, {'status': 'all'}, role='clinical_user')
    assert response.status_code == 200
    assert codes(response) == [people['garcia'].code]
    assert response.json()['total'] == 1
    # Their search still works inside their scope.
    assert codes(search(client, {'q': 'lopez', 'status': 'all'}, role='clinical_user')) == []
    assert codes(search(client, {'q': 'ana'}, role='clinical_user')) == [people['garcia'].code]
    assert {r.role for r in RemoteAccess.objects.all()} == {'clinical_user'}


def test_a_clinical_user_with_no_case_gets_an_empty_list(client, people):
    response = search(client, role='clinical_user')
    assert response.status_code == 200 and response.json()['records'] == []


@pytest.mark.parametrize('body', [
    {'status': 'erased'}, {'status': 'everything'}, {'page': 0}, {'page': '2'},
    {'q': 'x' * 101}, {'filter': 'name'}, {'q': None}, ['garcia'],
])
def test_a_bad_query_is_a_400_with_no_data_and_a_refused_row(client, people, body):
    response = search(client, body)
    assert response.status_code == 400 and 'records' not in response.json()
    assert [(r.outcome, r.reason) for r in RemoteAccess.objects.all()] == [
        ('refused', 'query')]


def test_a_body_that_is_not_json_is_a_400(client, people):
    assert search(client, raw=b'not json').status_code == 400


def test_the_search_is_a_post_only_and_the_term_in_a_url_is_ignored(client, people):
    token_url = f'{URL}?q=garcia'
    token = interface.sign_request('GET', token_url, b'', audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=scope())
    response = client.get(token_url, HTTP_AUTHORIZATION=interface.authorization_header(token))
    assert response.status_code == 405


def test_an_unsigned_search_is_refused(client, people):
    response = client.generic('POST', URL, b'{}', content_type='application/json')
    assert response.status_code == 401


# --- The client filter (epic-clinical-ops 11.9, mytp_core 0.62.0) -----------------------------

def test_the_client_uid_keeps_only_that_doctors_patients(client, doctor, other_doctor, people):
    theirs = make(other_doctor, 'Ana', 'Vidal', age=9)
    mine = [people['garcia'].code, people['lopez'].code]
    assert codes(search(client, {'client_uid': str(doctor.uid)})) == mine
    assert codes(search(client, {'client_uid': str(other_doctor.uid)})) == [theirs.code]
    # The total, the other filters and the paging apply inside the one doctor.
    only = search(client, {'client_uid': str(doctor.uid), 'status': 'all'}).json()
    assert only['total'] == 4
    assert codes(search(client, {'client_uid': str(doctor.uid), 'q': 'ana'})) == [
        people['garcia'].code]
    assert codes(search(client, {'client_uid': str(uuid.uuid4())})) == []
    # No client filter: every doctor's patients, as before.
    assert theirs.code in codes(search(client))


def test_a_clinical_user_with_the_client_filter_gets_their_patients_of_that_doctor_only(
        client, doctor, other_doctor, people):
    theirs = make(other_doctor, 'Ana', 'Vidal', age=9)
    case_of(people['garcia'])
    case_of(theirs)
    only_doctor = search(client, {'client_uid': str(doctor.uid)}, role='clinical_user')
    assert codes(only_doctor) == [people['garcia'].code]
    assert codes(search(client, {'client_uid': str(other_doctor.uid)},
                        role='clinical_user')) == [theirs.code]
    # A doctor with no assigned case of theirs lists nothing.
    case = WorkOrder.objects.get(patient=theirs)
    WorkOrder.objects.filter(pk=case.pk).update(assignee_uuid=uuid.UUID(OTHER))
    assert codes(search(client, {'client_uid': str(other_doctor.uid)},
                        role='clinical_user')) == []


def test_paging_inside_one_doctor_gives_50_per_page(client, doctor, other_doctor):
    for index in range(55):
        make(doctor, 'Ana', f'Perez{index:02d}', age=index)
    make(other_doctor, 'Ana', 'Vidal')
    first = search(client, {'client_uid': str(doctor.uid)}).json()
    assert (first['total'], first['pages'], len(first['records'])) == (55, 2, 50)
    second = search(client, {'client_uid': str(doctor.uid), 'page': 2}).json()
    assert len(second['records']) == 5


@pytest.mark.parametrize('value', ['nope', '', 5, '1B4E28BA-2FA1-4D3B-A3F5-EF19B5A7633B'])
def test_a_bad_client_uid_is_a_400(client, people, value):
    assert search(client, {'client_uid': value}).status_code == 400


def test_the_client_uid_is_not_in_the_access_log(client, doctor, people):
    search(client, {'client_uid': str(doctor.uid)})
    for row in RemoteAccess.objects.all():
        assert str(doctor.uid) not in f'{row.access_reason} {row.reason} {row.fields}'
