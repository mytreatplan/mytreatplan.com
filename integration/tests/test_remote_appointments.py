"""A case's appointments on the admin site (epic-appointments 12.1; mytp_core 0.54.0, resource
`appointment`): the signed `record` write and the list, with the plan's matrix (the roles, the
stage window, the length cap by tier, a bad link, the replay of a key, a past call, the zones, the
event without a link or patient data). The admin site is played by its signing key (a fixed,
non-secret test seed); no test reaches the network."""
import json
import logging
import uuid
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from appointments.models import Appointment
from integration.models import AdminDirectoryEntry, OutboxEvent, RemoteAccess, RemoteWrite
from integration.snapshot_tables import snapshot_apply
from integration.tests.snapshot_rows import ADMIN
from mytp_core import interface, stages
from mytp_core.contracts import AppointmentData, RemoteRecord
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)
from patients.tests.conftest import IN_HOUSE
from subscriptions import service as subscriptions
from subscriptions.tests.helpers import PREMIUM

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'admin_site')]

URL = '/api/v1/remote/appointments'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
OTHER = '0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d'
FIELDS = ['appointment_id', 'appointments', 'cancel', 'change', 'confirm', 'decline',
          'record']
LINK = 'https://meet.example.com/room/abc'


@pytest.fixture
def admin_site(interface_settings):
    interface_settings.INTERFACE_ADMIN_SITE = 'admindev'
    return interface_settings


@pytest.fixture
def client():
    return Client()


def make_case(patient, *, stage=stages.ASSIGNED, assignee=ME):
    return WorkOrder.objects.create(patient=patient, order_line_id=uuid.uuid4(),
                                    product_id=IN_HOUSE['medium'], stage=stage,
                                    actor_type='system', code='TPS-1', version=3,
                                    assignee_uuid=assignee)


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


def start_in(**days):
    return (timezone.now() + timedelta(**days)).replace(microsecond=0)


def record(minutes=30, link=LINK, start=None, **extra):
    asked = {'start': (start or start_in(days=2)).strftime('%Y-%m-%dT%H:%M:%SZ'),
             'minutes': minutes, **extra}
    if link is not None:
        asked['link'] = link
    return {'record': asked}


def body(wo, changes, expected=1, key=None):
    return {'idempotency_key': key or str(uuid.uuid4()), 'expected_version': expected,
            'object_id': str(wo.pk), 'changes': changes}


def post(client, request, **kwargs):
    raw = interface.json_body(request)
    return client.generic('POST', URL, raw, content_type='application/json',
                          **_headers('POST', URL, raw, scope(**kwargs)))


def events():
    return OutboxEvent.objects.filter(type__startswith='appointment.')


def go_premium(case):
    """The case was paid on Premium (12.3 records it on the work order)."""
    WorkOrder.objects.filter(pk=case.pk).update(call_premium=True)


def directory(zone, admin=ME):
    with snapshot_apply():
        AdminDirectoryEntry.objects.create(id=admin, display_name='Dr X', title='',
                                           active=True, time_zone=zone)


# --- Record -----------------------------------------------------------------------------

def test_an_assigned_clinical_user_records_a_confirmed_appointment_with_its_event(
        client, case, doctor, caplog):
    caplog.set_level(logging.DEBUG)
    directory('Europe/Madrid')
    response = post(client, body(case, record()), role='clinical_user')
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    assert answer['fields'] == FIELDS and answer['version'] == 1
    data = AppointmentData.model_validate(answer['data'])
    row = Appointment.objects.get()
    assert data.appointments is None and str(data.appointment_id) == str(row.pk)
    assert (row.state, row.origin, row.version, row.link) == ('confirmed', 'recorded', 1, LINK)
    assert (str(row.specialist_uuid), str(row.recorded_by_uuid), row.recorded_by_role) == (
        ME, ME, 'clinical_user')
    assert row.end - row.start == timedelta(minutes=30)
    assert (row.specialist_zone, row.doctor_zone) == ('Europe/Madrid', 'Europe/Madrid')
    case.refresh_from_db()
    assert case.version == 3 and case.stage == stages.ASSIGNED
    [event] = events()
    assert event.aggregate_id == row.pk and event.aggregate_version == 1
    assert event.payload == {
        'appointment_id': str(row.pk), 'work_order_id': str(case.pk), 'specialist': ME,
        'start': row.start.strftime('%Y-%m-%dT%H:%M:%SZ'),
        'end': row.end.strftime('%Y-%m-%dT%H:%M:%SZ'), 'state': 'confirmed',
        'origin': 'recorded', 'version': 1}
    dumped = json.dumps(event.payload)
    assert LINK not in dumped and 'meet.example' not in dumped
    assert case.patient.code not in dumped and 'Pérez' not in dumped
    for secret in (LINK, case.patient.code, 'Pérez'):
        assert secret not in caplog.text
    assert [(r.operation, r.outcome, r.access_reason) for r in RemoteAccess.objects.all()] == [
        ('write', 'granted', 'write:record')]


@pytest.mark.parametrize('role', ['sysadmin', 'clinical_manager'])
def test_sysadmin_and_clinical_manager_record_on_any_case(client, patient, role):
    case = make_case(patient, assignee=OTHER)
    assert post(client, body(case, record()), role=role).status_code == 200
    assert str(Appointment.objects.get().specialist_uuid) == OTHER


def test_the_specialist_is_the_assigned_one_whoever_records(client, patient):
    case = make_case(patient, assignee=OTHER)
    post(client, body(case, record()), role='clinical_manager', sub=ME)
    row = Appointment.objects.get()
    assert (str(row.specialist_uuid), str(row.recorded_by_uuid)) == (OTHER, ME)


def test_a_case_without_an_assignee_is_refused_with_a_message(client, patient):
    case = make_case(patient, assignee=None)
    response = post(client, body(case, record()))
    assert response.status_code == 409 and response.json()['error']['code'] == 'refused'
    assert 'no assigned specialist' in response.json()['error']['message']
    assert not Appointment.objects.exists() and not events().exists()


@pytest.mark.parametrize('role, sub, status', [
    ('clinical_user', OTHER, 403), ('commercial_manager', ME, 403),
    ('financial_manager', ME, 403), ('commercial_regional_manager', ME, 403)])
def test_other_roles_are_refused_before_anything_is_written(client, case, role, sub, status):
    response = post(client, body(case, record()), role=role, sub=sub)
    assert response.status_code == status
    assert not Appointment.objects.exists() and not events().exists()
    assert not RemoteWrite.objects.exists()
    assert [r.outcome for r in RemoteAccess.objects.all()] == ['refused']


@pytest.mark.parametrize('stage', sorted(stages.APPOINTMENT_STAGES))
def test_every_stage_of_the_window_takes_an_appointment(client, patient, stage):
    case = make_case(patient, stage=stage)
    assert post(client, body(case, record())).status_code == 200


@pytest.mark.parametrize('stage', [stages.PENDING_PAYMENT, stages.PENDING_ASSIGNMENT,
                                   stages.CLOSED, stages.CANCELLED])
def test_a_stage_outside_the_window_is_refused_with_a_message(client, patient, stage):
    case = make_case(patient, stage=stage)
    response = post(client, body(case, record()))
    assert response.status_code == 409 and response.json()['error']['code'] == 'refused'
    assert 'Assigned through Approved' in response.json()['error']['message']
    assert not Appointment.objects.exists() and not events().exists()


def test_a_patient_marked_for_deletion_is_refused(client, case):
    case.patient.status = 'deleting'
    case.patient.save(update_fields=['status'])
    assert post(client, body(case, record())).status_code == 409
    assert not Appointment.objects.exists()


# --- Length -----------------------------------------------------------------------------

def test_a_case_not_paid_on_premium_is_capped_at_30_minutes(client, case, doctor):
    # The doctor's tier today does not matter: only what was recorded at payment.
    subscriptions.change(doctor, expected_version=subscriptions.record_of(doctor).version,
                         actor=subscriptions.SYSTEM_ACTOR, reason='test', tier='premium',
                         subscription_id=PREMIUM)
    over = post(client, body(case, record(minutes=45)))
    assert over.status_code == 409 and over.json()['error']['code'] == 'refused'
    assert '30 minutes' in over.json()['error']['message']
    assert not Appointment.objects.exists() and not events().exists()
    assert post(client, body(case, record(minutes=30))).status_code == 200


def test_a_case_paid_on_premium_may_record_60_minutes(client, case):
    go_premium(case)
    assert post(client, body(case, record(minutes=60))).status_code == 200
    assert Appointment.objects.get().end - Appointment.objects.get().start == timedelta(
        minutes=60)


@pytest.mark.parametrize('minutes', [10, 14, 17, 65, 0, '30', None])
def test_a_length_outside_the_contract_is_a_400(client, case, minutes):
    request = body(case, record(minutes=30))
    request['changes']['record']['minutes'] = minutes
    assert post(client, request).status_code == 400
    assert not Appointment.objects.exists()


# --- The link ---------------------------------------------------------------------------

@pytest.mark.parametrize('link', ['http://meet.example.com/x', 'javascript:alert(1)',
                                  'https://', 'ftp://x.example.com', 'https://a b.example',
                                  'https://' + 'a' * 500])
def test_a_link_that_is_not_https_is_refused(client, case, link):
    assert post(client, body(case, record(link=link))).status_code == 400
    assert not Appointment.objects.exists() and not events().exists()


def test_the_link_is_optional(client, case):
    assert post(client, body(case, record(link=None))).status_code == 200
    assert Appointment.objects.get().link == ''
    listed = read(client, case).json()['data']['appointments']
    assert listed[0]['link'] is None


# --- Retry, past, version ---------------------------------------------------------------

def test_the_same_key_twice_makes_one_appointment_and_one_event(client, case):
    request = body(case, record(), key='5c5f39cb-3fb2-4e4c-b4a6-fa20c6b8744c')
    first, second = post(client, request), post(client, request)
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert Appointment.objects.count() == 1 and events().count() == 1


def test_the_same_key_with_another_body_is_refused(client, case):
    key = '6d6f39cb-3fb2-4e4c-b4a6-fa20c6b8744c'
    assert post(client, body(case, record(), key=key)).status_code == 200
    assert post(client, body(case, record(minutes=20), key=key)).status_code == 422
    assert Appointment.objects.count() == 1


def test_an_expected_version_other_than_1_is_stale(client, case):
    response = post(client, body(case, record(), expected=3))
    assert response.status_code == 409 and response.json()['error']['code'] == 'stale_version'
    assert response.json()['current_version'] == 1
    assert not Appointment.objects.exists()


def test_a_call_in_the_past_is_recorded(client, case):
    assert post(client, body(case, record(start=start_in(days=-3)))).status_code == 200
    assert Appointment.objects.get().start < timezone.now()


def test_an_unknown_work_order_is_a_404(client, case):
    request = body(case, record())
    request['object_id'] = str(uuid.uuid4())
    assert post(client, request).status_code == 404


def test_the_request_is_closed(client, case):
    for changes in ({}, {'record': {'minutes': 30}}, record(state='confirmed'),
                    record(patient_name='x')):
        assert post(client, body(case, changes)).status_code == 400
    # Exactly one change (0.55.0): a record with a cancel, or an unknown name, is refused.
    assert post(client, body(case, {**record(), 'cancel': True})).status_code == 400
    assert post(client, body(case, {**record(), 'state': 'cancelled'})).status_code == 403
    assert not Appointment.objects.exists()


# --- Zones ------------------------------------------------------------------------------

def test_the_zones_are_taken_when_it_is_recorded(client, case, doctor):
    from accounts.models import Profile
    directory('Asia/Dubai')
    Profile.objects.update_or_create(user=doctor, defaults={'time_zone': 'America/Mexico_City'})
    post(client, body(case, record()))
    row = Appointment.objects.get()
    assert (row.specialist_zone, row.doctor_zone) == ('Asia/Dubai', 'America/Mexico_City')


def test_a_specialist_missing_from_the_directory_and_a_blank_doctor_zone_use_the_site_zone(
        client, case, settings):
    post(client, body(case, record()))
    row = Appointment.objects.get()
    assert row.specialist_zone == row.doctor_zone == settings.TIME_ZONE


# --- Read -------------------------------------------------------------------------------

def test_a_read_lists_the_appointments_soonest_first_with_the_link(client, case):
    post(client, body(case, record(start=start_in(days=5))))
    post(client, body(case, record(start=start_in(days=1), minutes=20)))
    response = read(client, case)
    assert response.status_code == 200
    answer = response.json()
    RemoteRecord.model_validate(answer)
    assert answer['fields'] == FIELDS and answer['version'] == 1
    data = AppointmentData.model_validate(answer['data'])
    assert [item.link for item in data.appointments] == [LINK, LINK]
    assert [(i.end - i.start).seconds // 60 for i in data.appointments] == [20, 30]
    assert data.appointment_id is None
    assert answer['data']['record'] is None
    assert all(item['state'] == 'confirmed' and item['origin'] == 'recorded'
               for item in answer['data']['appointments'])


def test_a_read_by_another_clinical_user_is_refused(client, case):
    assert read(client, case, role='clinical_user', sub=OTHER).status_code == 403
    assert read(client, case, role='commercial_manager').status_code == 403
    assert read(client, case, role='clinical_user').status_code == 200
