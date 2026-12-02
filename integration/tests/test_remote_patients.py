"""A patient on the admin site (epic-case-lifecycle 10.7, widened by epic-clinical-ops 11.6;
mytp_core 0.46.0, resource `patient`): the signed read keyed by the patient's UUID or by one of
its work orders' UUIDs (the 10.7 key), the writes (`delete`, `admin_comment`, `active`), one
service call each, versioned, idempotent, with every refusal of the plans' matrices, the access
log rows, and no patient name in a log line (AD-23). The list is in `test_remote_patient_list`.
The admin site is played by its signing key (a fixed, non-secret test seed); no test reaches the
network."""
import logging
import uuid
from datetime import timedelta

import pytest
from django.test import Client

from integration.models import RemoteAccess, RemoteWrite
from integration.tests.snapshot_rows import ADMIN
from mytp_core import interface
from mytp_core.contracts import PatientData, RemoteRecord, utc_text
from patients import service
from patients.models import Patient, PatientDeletion, WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'admin_site')]

URL = '/api/v1/remote/patients'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
OTHER = '0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d'
FIELDS = sorted(['code', 'delete', 'due_at', 'status', 'first_name', 'surname',
                 'doctor_comment', 'admin_comment', 'admin_comment_by', 'admin_comment_at',
                 'work_orders', 'active'])
DELETE = {'delete': True}


@pytest.fixture
def admin_site(interface_settings):
    interface_settings.INTERFACE_ADMIN_SITE = 'admindev'
    return interface_settings


@pytest.fixture
def client():
    return Client()


@pytest.fixture
def case(patient):
    """A closed work order of the patient (not live, so the patient can be marked)."""
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                    stage='closed', actor_type='system', code='TPS-1',
                                    version=4)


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


def body(wo, patient, changes=None, expected=None, key=None):
    patient.refresh_from_db()
    return {'idempotency_key': key or str(uuid.uuid4()),
            'expected_version': patient.version if expected is None else expected,
            'object_id': str(wo.pk), 'changes': DELETE if changes is None else changes}


def post(client, request, **kwargs):
    raw = interface.json_body(request)
    return client.generic('POST', URL, raw, content_type='application/json',
                          **_headers('POST', URL, raw, scope(**kwargs)))


def rows(**filters):
    return list(RemoteAccess.objects.filter(**filters).order_by('at', 'id'))


# --- Read -------------------------------------------------------------------------------

@pytest.mark.parametrize('role', ['sysadmin', 'clinical_manager'])
def test_a_manager_reads_the_patient_of_a_work_order(client, case, patient, caplog, role):
    caplog.set_level(logging.DEBUG)
    response = read(client, case, role=role)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    data = PatientData.model_validate(answer['data'])
    # The id is the work order's; the version the patient's.
    assert answer['object_id'] == str(case.pk) and answer['version'] == patient.version == 1
    assert answer['fields'] == FIELDS
    assert (data.code, data.status, data.delete, data.due_at) == (
        patient.code, 'active', False, None)
    assert (data.first_name, data.surname) == ('Ana', 'Pérez')
    assert [(w.code, w.stage, w.live) for w in data.work_orders] == [('TPS-1', 'closed', False)]
    [row] = rows()
    assert (row.resource, row.object_id, row.role, row.outcome) == (
        'patient', str(case.pk), role, 'granted')
    # AD-23: the names are in the answer (clinical roles) but in no log; no patient id either.
    for secret in ('Ana', 'Pérez', str(patient.pk)):
        assert secret not in caplog.text


def test_a_marked_patient_reads_deleting_with_its_due_date(client, case, patient):
    service.mark_for_deletion(patient, 1, service.Actor('admin', uuid.UUID(ME)),
                              role='sysadmin')
    due = PatientDeletion.objects.get().due_at
    answer = read(client, case).json()
    assert answer['version'] == 2
    data = answer['data']
    assert (data['code'], data['status'], data['delete'], data['due_at']) == (
        patient.code, 'deleting', True, utc_text(due))


@pytest.mark.parametrize('role', ['commercial_manager', 'financial_manager',
                                  'commercial_regional_manager'])
def test_every_sales_and_finance_role_gets_403_to_read_and_write(client, case, patient, role):
    response = read(client, case, role=role)
    assert response.status_code == 403 and 'data' not in response.json()
    assert {(r.resource, r.outcome, r.reason) for r in rows()} == {
        ('patient', 'refused', 'role')}
    assert post(client, body(case, patient), role=role).status_code == 403
    assert Patient.objects.get(pk=patient.pk).status == 'active'
    assert not PatientDeletion.objects.exists()


def test_another_region_and_an_unknown_work_order_are_refused(client, case, patient):
    assert read(client, case, regions=('ae',)).status_code == 403
    url = f'{URL}?id={uuid.uuid4()}'
    assert client.get(url, **_headers('GET', url, b'', scope())).status_code == 404
    # The patient's own id is a record too (11.6): the answer's id is the one asked for.
    url = f'{URL}?id={patient.pk}'
    response = client.get(url, **_headers('GET', url, b'', scope()))
    assert response.status_code == 200 and response.json()['object_id'] == str(patient.pk)


def test_the_patient_of_an_erased_account_is_not_found(client, case, patient):
    Patient.objects.filter(pk=patient.pk).update(status='erased')
    assert read(client, case).status_code == 404
    assert post(client, body(case, patient, expected=1)).status_code == 404


# --- The mark ---------------------------------------------------------------------------

def test_staff_mark_a_patient_and_the_trace_names_them(client, case, patient, caplog):
    caplog.set_level(logging.DEBUG)
    response = post(client, body(case, patient))
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    assert answer['object_id'] == str(case.pk) and answer['version'] == 2
    row = PatientDeletion.objects.get()
    assert (answer['data']['status'], answer['data']['delete'], answer['data']['due_at']) == (
        'deleting', True, utc_text(row.due_at))
    assert row.due_at == row.marked_at + timedelta(hours=48)
    assert (row.actor_type, row.actor_uuid, row.actor_role, row.previous_status) == (
        'admin', uuid.UUID(ME), 'clinical_manager', 'active')
    patient.refresh_from_db()
    assert (patient.status, patient.version, patient.actor_type, str(patient.actor_uuid)) == (
        'deleting', 2, 'admin', ME)
    assert [(r.operation, r.outcome, r.access_reason) for r in rows()] == [
        ('write', 'granted', 'write:delete')]
    # The work order and its events are untouched by the mark.
    assert WorkOrder.objects.get(pk=case.pk).version == 4
    text = response.content.decode()
    # The answer holds the code and, for a clinical role, the names, never the patient's id
    # (the work order's was asked for); the logs hold no name or code.
    assert patient.code in text and str(patient.pk) not in text
    for secret in ('Ana', 'Pérez'):
        assert secret not in caplog.text
    assert patient.code not in caplog.text


def test_a_sysadmin_marks_too(client, case, patient):
    assert post(client, body(case, patient), role='sysadmin').status_code == 200
    assert PatientDeletion.objects.get().actor_role == 'sysadmin'


@pytest.mark.parametrize('stage', ['pending_assignment', 'in_development', 'pending_approval',
                                   'pending_payment'])
def test_a_live_or_pending_payment_work_order_is_409_and_changes_nothing(
        client, case, patient, stage):
    WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage=stage,
                             actor_type='system', code='TPS-2')
    response = post(client, body(case, patient))
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'stale_version'
    assert response.json()['current_version'] == 1
    patient.refresh_from_db()
    assert patient.status == 'active' and patient.version == 1
    assert not PatientDeletion.objects.exists() and not RemoteWrite.objects.exists()
    assert [(r.operation, r.outcome, r.reason) for r in rows()] == [
        ('write', 'granted', ''), ('write', 'refused', 'stale_version')]


def test_a_stale_version_is_409(client, case, patient):
    response = post(client, body(case, patient, expected=7))
    assert response.status_code == 409 and response.json()['current_version'] == 1
    assert not PatientDeletion.objects.exists()


def test_the_same_key_replays_the_stored_answer(client, case, patient):
    request = body(case, patient)
    first = post(client, request)
    again = post(client, request)
    assert again.status_code == 200 and again.json() == first.json()
    assert PatientDeletion.objects.count() == 1 and RemoteWrite.objects.count() == 1
    assert Patient.objects.get(pk=patient.pk).version == 2
    assert [r.access_reason for r in rows()] == ['write:delete', 'replay:delete']
    # The same key for another request is refused.
    other = dict(request, expected_version=request['expected_version'] + 1)
    reused = post(client, other)
    assert reused.status_code == 422
    assert reused.json()['error']['code'] == 'idempotency_key_reused'


def test_marking_a_marked_patient_answers_the_current_state(client, case, patient):
    first = post(client, body(case, patient)).json()
    again = post(client, body(case, patient, expected=1), sub=OTHER)
    assert again.status_code == 200
    assert again.json()['version'] == 2
    assert again.json()['data']['due_at'] == first['data']['due_at']
    row = PatientDeletion.objects.get()
    assert (str(row.actor_uuid), PatientDeletion.objects.count()) == (ME, 1)


def test_nothing_but_the_mark_true_is_accepted(client, case, patient):
    for changes in ({'delete': False}, {'delete': 1}, {'delete': 'true'},
                    {'delete': True, 'status': 'active'}, {'status': 'deleting'},
                    {'cancel': True}):
        response = post(client, body(case, patient, changes=changes))
        assert response.status_code in (400, 403), changes
    assert Patient.objects.get(pk=patient.pk).status == 'active'
    assert not PatientDeletion.objects.exists()


def test_an_unknown_id_has_no_record_to_mark(client, patient):
    assert post(client, {'idempotency_key': str(uuid.uuid4()), 'expected_version': 1,
                         'object_id': str(uuid.uuid4()), 'changes': DELETE}
                ).status_code == 404
    assert Patient.objects.get(pk=patient.pk).status == 'active'


def test_a_patient_with_no_work_order_is_marked_by_its_own_id(client, patient):
    # 11.6: the patient's UUID is the record, so a patient without a case can be marked.
    response = post(client, {'idempotency_key': str(uuid.uuid4()), 'expected_version': 1,
                             'object_id': str(patient.pk), 'changes': DELETE})
    assert response.status_code == 200 and response.json()['object_id'] == str(patient.pk)
    assert Patient.objects.get(pk=patient.pk).status == 'deleting'


def test_an_open_order_for_the_patient_is_409_and_changes_nothing(client, case, patient,
                                                                  doctor):
    from decimal import Decimal

    from payments.models import Order, OrderLine
    order = Order.objects.create(
        user=doctor, reference='KM-000555', state='pending_payment', kind='service',
        currency='EUR', company_code='ES', company_legal_name='MyTP SL',
        net_total=Decimal('100.00'), discount_total=0, ice_total=0, voucher_taken=0,
        vat_total=Decimal('21.00'), total=Decimal('121.00'), actor_type='system')
    OrderLine.objects.create(order=order, position=1, code='TPS-1', name='TPS', quantity=1,
                             list_amount=100, discount_percent=0, discount_amount=0, ice=0,
                             voucher_share=0, net=100, vat_percent=21,
                             patient_code=patient.code)
    response = post(client, body(case, patient))
    assert response.status_code == 409 and response.json()['current_version'] == 1
    assert Patient.objects.get(pk=patient.pk).status == 'active'
    Order.objects.filter(pk=order.pk).update(state='cancelled')
    assert post(client, body(case, patient)).status_code == 200


def test_the_records_mark_on_a_deleting_patient_is_409(client, case, patient, doctor):
    from patients.models import StageChange
    from records.models import CaseRecords
    from storage.models import StoredObject
    WorkOrder.objects.filter(pk=case.pk).update(stage='processing_prescription')
    obj = StoredObject.objects.create(purpose='case_records', uploaded_by=doctor, owner=doctor,
                                      size=3, state=StoredObject.CLEAN)
    CaseRecords.objects.create(work_order=case, stored_object=obj, actor_type='doctor',
                               actor_uuid=doctor.uid)
    StageChange.objects.create(work_order=case, move='records_complete',
                               from_stage='pending_registers_upload',
                               to_stage='processing_prescription', version=2,
                               actor_type='doctor', actor_uuid=doctor.uid)
    Patient.objects.filter(pk=patient.pk).update(status='deleting')
    url = '/api/v1/remote/case-records'
    request = {'idempotency_key': str(uuid.uuid4()), 'expected_version': 4,
               'object_id': str(case.pk), 'changes': {'uploaded_to_maker': True}}
    raw = interface.json_body(request)
    response = client.generic('POST', url, raw, content_type='application/json',
                              **_headers('POST', url, raw, scope()))
    assert response.status_code == 409
    assert CaseRecords.objects.get().marked_at is None


# --- The file and the writes of epic-clinical-ops 11.6 ----------------------------------------

def read_patient(client, patient, **kwargs):
    url = f'{URL}?id={patient.pk}'
    return client.get(url, **_headers('GET', url, b'', scope(**kwargs)))


def write(client, patient, changes, expected=None, key=None, **kwargs):
    patient.refresh_from_db()
    return post(client, {'idempotency_key': key or str(uuid.uuid4()),
                         'expected_version': patient.version if expected is None else expected,
                         'object_id': str(patient.pk), 'changes': changes}, **kwargs)


def assigned(patient, sub=ME, stage='in_development', **extra):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(), stage=stage,
                                    actor_type='system', code='TPS-9',
                                    assignee_uuid=uuid.UUID(sub), **extra)


def test_the_file_of_a_patient_with_no_work_order_lists_the_names_and_comments(
        client, patient, caplog):
    caplog.set_level(logging.DEBUG)
    Patient.objects.filter(pk=patient.pk).update(comments='Allergic to latex')
    answer = read_patient(client, patient).json()
    PatientData.model_validate(answer['data'])
    assert answer['object_id'] == str(patient.pk) and answer['fields'] == FIELDS
    data = answer['data']
    assert (data['first_name'], data['surname'], data['doctor_comment']) == (
        'Ana', 'Pérez', 'Allergic to latex')
    assert data['work_orders'] == [] and data['admin_comment'] == ''
    assert data['admin_comment_by'] is None and data['admin_comment_at'] is None
    assert data['active'] is None
    for secret in ('Ana', 'Pérez', 'latex'):
        assert secret not in caplog.text


def test_the_file_lists_the_work_orders_newest_first_with_the_live_one_flagged(
        client, case, patient):
    live = assigned(patient)
    data = read_patient(client, patient).json()['data']
    assert [(w['id'], w['live'], w['stage'], w['assignee']) for w in data['work_orders']] == [
        (str(live.pk), True, 'in_development', ME), (str(case.pk), False, 'closed', None)]


def test_a_patient_marked_for_deletion_or_inactive_is_read_in_its_state(client, patient):
    Patient.objects.filter(pk=patient.pk).update(status='inactive')
    assert read_patient(client, patient).json()['data']['status'] == 'inactive'


# The admin comment.

def test_the_admin_comment_is_stored_encrypted_with_who_and_when_and_raises_the_version(
        client, patient, caplog):
    from django.db import connection
    caplog.set_level(logging.DEBUG)
    response = write(client, patient, {'admin_comment': '  Call the lab on Monday  '})
    assert response.status_code == 200
    answer = response.json()
    assert answer['object_id'] == str(patient.pk) and answer['version'] == 2
    data = answer['data']
    assert data['admin_comment'] == 'Call the lab on Monday'
    assert data['admin_comment_by'] == ME and data['admin_comment_at']
    patient.refresh_from_db()
    assert (patient.admin_comment, str(patient.admin_comment_by_uuid), patient.version) == (
        'Call the lab on Monday', ME, 2)
    with connection.cursor() as cursor:
        cursor.execute('select admin_comment from patients_patient')
        assert 'Monday' not in cursor.fetchone()[0]
    assert [(r.operation, r.outcome, r.access_reason) for r in rows()] == [
        ('write', 'granted', 'write:admin_comment')]
    assert 'Monday' not in caplog.text and 'Ana' not in caplog.text
    # No event, no stage change: the version of the patient only.
    from integration.models import OutboxEvent
    assert not OutboxEvent.objects.exists()
    assert read_patient(client, patient).json()['data']['admin_comment'] == (
        'Call the lab on Monday')


def test_an_empty_admin_comment_clears_it(client, patient):
    write(client, patient, {'admin_comment': 'x'})
    assert write(client, patient, {'admin_comment': ''}).json()['data']['admin_comment'] == ''


def test_an_admin_comment_over_4000_characters_is_refused_and_exactly_4000_is_kept(
        client, patient):
    assert write(client, patient, {'admin_comment': 'x' * 4001}).status_code == 400
    assert write(client, patient, {'admin_comment': 'é' * 4000}).status_code == 200
    patient.refresh_from_db()
    assert len(patient.admin_comment) == 4000


def test_a_stale_version_reloads_and_changes_nothing(client, patient):
    response = write(client, patient, {'admin_comment': 'x'}, expected=9)
    assert response.status_code == 409 and response.json()['current_version'] == 1
    patient.refresh_from_db()
    assert patient.admin_comment is None and patient.version == 1


def test_the_same_admin_comment_key_applies_once(client, patient):
    key = str(uuid.uuid4())
    first = write(client, patient, {'admin_comment': 'once'}, expected=1, key=key)
    again = write(client, patient, {'admin_comment': 'once'}, expected=1, key=key)
    assert again.status_code == 200 and again.json() == first.json()
    assert Patient.objects.get(pk=patient.pk).version == 2


def test_an_admin_comment_on_a_patient_marked_for_deletion_is_409(client, patient):
    assert write(client, patient, DELETE).status_code == 200
    response = write(client, patient, {'admin_comment': 'late'})
    assert response.status_code == 409
    assert Patient.objects.get(pk=patient.pk).admin_comment is None


# Deactivate and reactivate.

def test_staff_deactivate_and_reactivate_a_patient(client, patient):
    off = write(client, patient, {'active': False})
    assert off.status_code == 200 and off.json()['data']['status'] == 'inactive'
    assert off.json()['data']['active'] is None
    assert Patient.objects.get(pk=patient.pk).actor_uuid == uuid.UUID(ME)
    on = write(client, patient, {'active': True}, role='sysadmin')
    assert on.status_code == 200 and on.json()['data']['status'] == 'active'
    assert on.json()['version'] == 3
    assert [r.access_reason for r in rows()] == ['write:active', 'write:active']


def test_a_live_case_carries_on_when_the_patient_is_deactivated(client, patient):
    live = assigned(patient)
    assert write(client, patient, {'active': False}).status_code == 200
    assert WorkOrder.objects.get(pk=live.pk).stage == 'in_development'


def test_a_patient_marked_for_deletion_cannot_be_deactivated(client, patient):
    write(client, patient, DELETE)
    response = write(client, patient, {'active': False})
    assert response.status_code == 409
    assert Patient.objects.get(pk=patient.pk).status == 'deleting'


def test_a_non_boolean_active_is_refused(client, patient):
    for value in (1, 'false', None):
        assert write(client, patient, {'active': value}).status_code == 400
    assert Patient.objects.get(pk=patient.pk).status == 'active'


def test_one_change_per_call(client, patient):
    for changes in ({'active': False, 'admin_comment': 'x'}, {'delete': True, 'active': True},
                    {}):
        assert write(client, patient, changes).status_code in (400, 403)
    assert Patient.objects.get(pk=patient.pk).version == 1


# The Clinical User.

def test_a_clinical_user_reads_a_patient_with_a_live_case_assigned_to_them(client, patient):
    assigned(patient)
    response = read_patient(client, patient, role='clinical_user')
    assert response.status_code == 200
    assert response.json()['data']['surname'] == 'Pérez'
    assert [r.outcome for r in rows(role='clinical_user')] == ['granted']


def test_a_clinical_user_does_not_read_another_users_patient_or_a_finished_case(
        client, case, patient):
    # No work order assigned to them at all, a closed one, one of someone else.
    assert read_patient(client, patient, role='clinical_user').status_code == 403
    WorkOrder.objects.filter(pk=case.pk).update(assignee_uuid=uuid.UUID(ME))
    assert read_patient(client, patient, role='clinical_user').status_code == 403
    assigned(patient, sub=OTHER)
    response = read_patient(client, patient, role='clinical_user')
    assert response.status_code == 403 and 'data' not in response.json()
    assert {(r.outcome, r.reason) for r in rows()} == {('refused', 'assigned')}


def test_a_clinical_user_reads_by_the_work_order_key_too(client, patient):
    live = assigned(patient)
    assert read(client, live, role='clinical_user').status_code == 200


def test_a_clinical_user_writes_the_admin_comment_only(client, patient):
    assigned(patient)
    ok = write(client, patient, {'admin_comment': 'Seen by me'}, role='clinical_user')
    assert ok.status_code == 200 and ok.json()['data']['admin_comment_by'] == ME
    for changes in ({'active': False}, DELETE, {'active': True}):
        refused = write(client, patient, changes, role='clinical_user')
        assert refused.status_code == 403
    patient.refresh_from_db()
    assert patient.status == 'active' and not PatientDeletion.objects.exists()


def test_a_clinical_user_cannot_write_another_users_patient(client, case, patient):
    assigned(patient, sub=OTHER)
    response = write(client, patient, {'admin_comment': 'x'}, role='clinical_user')
    assert response.status_code == 403
    assert Patient.objects.get(pk=patient.pk).admin_comment is None
