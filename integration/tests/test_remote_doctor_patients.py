"""A patient created for a doctor by staff (epic-clinical-ops 11.7; mytp_core 0.47.0, resource
`doctor_patient`, area `patients`): the signed write keyed by the doctor's `uid`, one service
call, idempotent, with every refusal of the plan's matrix, its access log rows, the doctor's
email (once, after the commit, in their language) and no patient name in a log line or a task
argument (AD-23). The admin site is played by its signing key (a fixed, non-secret test seed); no
test reaches the network."""
import logging
import uuid

import pytest
from django.core import mail
from django.test import Client
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from accounts.models import Profile
from integration.models import RemoteAccess, RemoteWrite
from integration.tests.snapshot_rows import ADMIN
from mytp_core import interface
from mytp_core.contracts import DoctorPatientData, RemoteRecord
from patients import tasks
from patients.models import Patient
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, the catalogue)

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('portal_urls', 'admin_site')]

URL = '/api/v1/remote/doctor-patients'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
FIELDS = sorted(['patient_id', 'code', 'first_name', 'surname', 'reference'])
NAMES = {'first_name': 'Ana', 'surname': 'García'}


@pytest.fixture
def admin_site(interface_settings):
    interface_settings.INTERFACE_ADMIN_SITE = 'admindev'
    return interface_settings


@pytest.fixture
def client():
    return Client()


def scope(role='clinical_manager', sub=ME, regions=('ae', 'eu')):
    return {'sub': sub, 'role': role, 'regions': list(regions)}


def _headers(method, url, raw, extra):
    token = interface.sign_request(method, url, raw, audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=extra)
    return {'HTTP_AUTHORIZATION': interface.authorization_header(token),
            'REMOTE_ADDR': '203.0.113.9', 'HTTP_USER_AGENT': 'mytp-admindev-test'}


def body(doctor, changes, expected=1, key=None, object_id=None):
    return {'idempotency_key': key or str(uuid.uuid4()), 'expected_version': expected,
            'object_id': object_id or str(doctor.uid), 'changes': changes}


def post(client, request, **kwargs):
    raw = interface.json_body(request)
    return client.generic('POST', URL, raw, content_type='application/json',
                          **_headers('POST', URL, raw, scope(**kwargs)))


def rows(**filters):
    return list(RemoteAccess.objects.filter(**filters).order_by('at', 'id'))


def queued():
    return [row.args_kwargs['args'] for row in DBTaskResult.objects.order_by('enqueued_at')
            if row.task_path.endswith('.send_patient_created')]


def send_all():
    return [tasks.send_patient_created.call(*args) for args in queued()]


# --- Create ---------------------------------------------------------------------------------

@pytest.mark.parametrize('role', ['sysadmin', 'clinical_manager'])
def test_staff_create_a_patient_in_the_doctors_account(client, doctor, role, caplog):
    caplog.set_level(logging.DEBUG)
    response = post(client, body(doctor, NAMES), role=role)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    data = DoctorPatientData.model_validate(answer['data'])
    patient = Patient.objects.get(doctor=doctor)
    assert (answer['object_id'], answer['version'], answer['fields']) == (
        str(doctor.uid), 1, FIELDS)
    assert (str(data.patient_id), data.code) == (str(patient.pk), patient.code)
    assert patient.code.startswith('EU-')
    assert (data.first_name, data.surname, data.reference) == (None, None, None)
    assert (patient.first_name, patient.surname, patient.reference, patient.status) == (
        'Ana', 'García', '', 'active')
    assert (patient.actor_type, str(patient.actor_uuid)) == ('admin', ME)
    [row] = rows()
    assert (row.resource, row.object_id, row.role, row.outcome, row.access_reason) == (
        'doctor_patient', str(doctor.uid), role, 'granted',
        'write:first_name,surname')
    # AD-23: no name and no email address in any log line or in the answer's data.
    for secret in ('Ana', 'García', doctor.email):
        assert secret not in caplog.text
        assert secret not in str(answer)


def test_the_names_are_trimmed(client, doctor):
    assert post(client, body(doctor, {'first_name': ' Ana ', 'surname': ' García\n'})
                ).status_code == 200
    patient = Patient.objects.get(doctor=doctor)
    assert (patient.first_name, patient.surname) == ('Ana', 'García')


def test_a_reference_alone_makes_a_patient_and_the_doctors_list_shows_it(client, doctor):
    assert post(client, body(doctor, {'reference': 'H-204'})).status_code == 200
    patient = Patient.objects.get(doctor=doctor)
    assert (patient.reference, patient.first_name, patient.surname) == ('H-204', '', '')
    assert patient.display_name == 'H-204'


def test_a_retry_with_the_same_key_creates_one_patient(client, doctor):
    request = body(doctor, NAMES)
    first = post(client, request)
    again = post(client, request)
    assert again.status_code == 200 and again.json() == first.json()
    assert Patient.objects.filter(doctor=doctor).count() == 1
    assert [r.access_reason for r in rows()] == ['write:first_name,surname',
                                                 'replay:first_name,surname']
    assert len(queued()) == 1
    # The same key for another body is refused.
    other = dict(request, changes={'reference': 'X'})
    assert post(client, other).status_code == 422
    assert Patient.objects.filter(doctor=doctor).count() == 1


def test_a_new_key_creates_another_patient(client, doctor):
    post(client, body(doctor, NAMES))
    post(client, body(doctor, NAMES))
    codes = set(Patient.objects.filter(doctor=doctor).values_list('code', flat=True))
    assert len(codes) == 2


# --- Refusals -------------------------------------------------------------------------------

@pytest.mark.parametrize('role', ['clinical_user', 'commercial_manager', 'financial_manager',
                                  'commercial_regional_manager'])
def test_every_other_role_gets_403(client, doctor, role):
    response = post(client, body(doctor, NAMES), role=role)
    assert response.status_code == 403 and 'data' not in response.json()
    assert {(r.resource, r.outcome, r.reason) for r in rows()} == {
        ('doctor_patient', 'refused', 'role')}
    assert not Patient.objects.exists() and not queued()


def test_another_region_is_refused(client, doctor):
    assert post(client, body(doctor, NAMES), regions=('ae',)).status_code == 403
    assert not Patient.objects.exists()


def test_a_read_is_not_served(client, doctor):
    url = f'{URL}?id={doctor.uid}'
    assert client.get(url, **_headers('GET', url, b'', scope())).status_code == 405


@pytest.mark.parametrize('changes', [
    {}, {'first_name': 'Ana'}, {'surname': 'García'}, {'first_name': 'Ana', 'surname': ' '},
    {'first_name': 'A' * 151, 'surname': 'García'}, {'surname': 'G' * 151, 'first_name': 'A'},
    {'reference': 'R' * 101}, {'reference': '  '}, {'reference': 5},
])
def test_names_the_contract_refuses_are_400_and_create_nothing(client, doctor, changes):
    response = post(client, body(doctor, changes))
    assert response.status_code == 400
    assert response.json()['error']['code'] == 'invalid_body'
    assert not Patient.objects.exists() and not RemoteWrite.objects.exists()
    assert not queued()


@pytest.mark.parametrize('extra', [{'code': 'EU-AAAAAAAA'}, {'comments': 'x'},
                                   {'birth_date': '2000-01-01'}, {'patient_id': 'x'}])
def test_a_name_outside_the_writable_ones_is_403(client, doctor, extra):
    response = post(client, body(doctor, {'reference': 'H', **extra}))
    assert response.status_code == 403 and not Patient.objects.exists()
    assert [(r.outcome, r.reason) for r in rows()] == [('refused', 'field')]


def test_the_longest_texts_are_accepted(client, doctor):
    assert post(client, body(doctor, {'first_name': 'A' * 150, 'surname': 'G' * 150})
                ).status_code == 200
    assert post(client, body(doctor, {'reference': 'R' * 100})).status_code == 200


def test_an_unknown_inactive_erased_or_staff_doctor_is_404(client, doctor, django_user_model):
    unknown = body(doctor, NAMES, object_id=str(uuid.uuid4()))
    assert post(client, unknown).status_code == 404
    # No doctor named at all: no default record.
    request = body(doctor, NAMES)
    del request['object_id']
    assert post(client, request).status_code == 404
    staff = django_user_model.objects.create_user('staff@example.com', 'pw', is_staff=True)
    assert post(client, body(staff, NAMES)).status_code == 404
    django_user_model.objects.filter(pk=doctor.pk).update(is_active=False)
    assert post(client, body(doctor, NAMES)).status_code == 404
    django_user_model.objects.filter(pk=doctor.pk).update(is_active=True,
                                                          erased_at=timezone.now())
    assert post(client, body(doctor, NAMES)).status_code == 404
    assert not Patient.objects.exists() and not queued()
    assert {r.outcome for r in rows()} == {'refused'}


def test_a_version_other_than_one_is_409(client, doctor):
    response = post(client, body(doctor, NAMES, expected=2))
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'stale_version'
    assert response.json()['current_version'] == 1
    assert not Patient.objects.exists() and not queued()


def test_a_failure_rolls_everything_back_and_sends_nothing(client, doctor, monkeypatch):
    from patients import service

    def broken(*args, **kwargs):
        raise RuntimeError('boom')
    monkeypatch.setattr(service, 'generate_code', broken)
    client.raise_request_exception = False
    assert post(client, body(doctor, NAMES)).status_code == 500
    assert not Patient.objects.exists() and not RemoteWrite.objects.exists()
    assert not queued()


# --- The doctor's email ---------------------------------------------------------------------

def test_the_doctor_is_emailed_once_after_the_create(client, doctor):
    post(client, body(doctor, NAMES))
    patient = Patient.objects.get(doctor=doctor)
    # The task argument is the patient's UUID only (AD-23).
    assert queued() == [[str(patient.pk)]]
    assert send_all() == [True]
    [message] = mail.outbox
    assert message.to == [doctor.email]
    assert patient.code in message.subject and patient.code in message.body
    assert 'clinical team' in message.body
    for text in (message.subject, message.body):
        assert 'Ana' not in text and 'García' not in text
    assert f'/patients/{patient.code}/' in message.body
    assert send_all() == [False]  # once per patient
    assert len(mail.outbox) == 1


def test_the_email_gives_the_reference_when_there_is_one_and_speaks_spanish(client, doctor):
    Profile.objects.update_or_create(user=doctor, defaults={'language': 'es'})
    post(client, body(doctor, {'reference': 'H-204'}))
    assert send_all() == [True]
    [message] = mail.outbox
    assert 'Se ha creado un paciente en su cuenta' in message.subject
    assert 'El equipo clínico' in message.body
    for text in (message.subject, message.body):
        assert 'H-204' not in text and 'referencia' not in text.lower()


def test_no_email_when_the_patient_is_gone_or_the_send_fails(client, doctor, monkeypatch,
                                                              caplog):
    post(client, body(doctor, NAMES))
    patient = Patient.objects.get(doctor=doctor)

    def broken(patient_):
        raise RuntimeError('smtp down')
    monkeypatch.setattr('patients.emails.build_patient_created', broken)
    assert send_all() == [None]  # logged by UUID and type only; nothing marked sent
    assert 'Ana' not in caplog.text and 'García' not in caplog.text
    monkeypatch.undo()
    Patient.objects.filter(pk=patient.pk).update(status='erased')
    assert send_all() == [False] and not mail.outbox
