"""Change and cancel an appointment (epic-appointments 12.2; mytp_core 0.55.0, resource
`appointment`): the signed `change` and `cancel` writes against the appointment's own version,
the events, and the doctor's messages (email and SMS, keyed on appointment + version + channel),
with the plan's matrix. The admin site is played by its signing key (a fixed, non-secret test
seed); no test reaches the network."""
import json
import uuid
from datetime import timedelta

import pytest
from django.core import mail
from django.db import IntegrityError, transaction
from django.test import Client
from django.utils import timezone

from appointments.models import Appointment
from integration.models import OutboxEvent
from integration.tests.test_remote_appointments import (ME, OTHER, LINK, admin_site,  # noqa: F401
                                                        body, case, client, directory,
                                                        make_case, post, read, record, start_in)
from mytp_core import stages
from mytp_core.contracts import AppointmentData
from notifications import service as messages
from notifications import sms
from notifications.models import Message
from notifications.tasks import send_message
from patients import service
from patients.tests.conftest import *  # noqa: F401,F403
from accounts.models import Profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'admin_site')]

NEW_LINK = 'https://meet.example.com/room/new'
MOBILE = '+34699111222'


@pytest.fixture
def capture(django_capture_on_commit_callbacks):
    def run(fn):
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            result = fn()
        return result, callbacks
    return run


@pytest.fixture(autouse=True)
def sent_sms(doctor, monkeypatch):
    doctor.phone = MOBILE
    doctor.save()
    sent = []
    monkeypatch.setattr(sms.FakeSmsSender, 'send',
                        lambda self, to, body, reference='': sent.append((to, body)))
    return sent


def stamp(when):
    return when.strftime('%Y-%m-%dT%H:%M:%SZ')


def make_appointment(client, case, **given):
    response = post(client, body(case, record(**given)))
    assert response.status_code == 200
    return Appointment.objects.latest('recorded_at')


def change_body(case, row, expected=None, **given):
    asked = {'appointment_id': str(row.pk),
             'expected_version': row.version if expected is None else expected, **given}
    return body(case, {'change': asked})


def cancel_body(case, row, expected=None):
    return body(case, {'cancel': {'appointment_id': str(row.pk),
                                  'expected_version': row.version if expected is None
                                  else expected}})


def events(kind):
    return OutboxEvent.objects.filter(type=f'appointment.{kind}')


def rows():
    return list(Message.objects.filter(appointment_id__isnull=False)
                .order_by('created_at', 'channel'))


def kinds_and_versions():
    return sorted({(m.kind, m.appointment_version, m.channel) for m in rows()})


def deliver():
    for message in rows():
        send_message.call(str(message.pk))


def error(response):
    return response.json()['error']['code']


# --- Record queues the new message (matrix row 1) ----------------------------------------

def test_a_recorded_future_call_queues_appointment_new_by_email_and_sms(client, case, doctor):
    row = make_appointment(client, case)
    assert kinds_and_versions() == [('appointment_new', 1, 'email'),
                                    ('appointment_new', 1, 'sms')]
    assert all(m.recipient == doctor and m.appointment_id == row.pk
               and m.work_order_id is None and m.order_id is None for m in rows())


def test_a_call_recorded_in_the_past_sends_no_message(client, case):
    make_appointment(client, case, start=start_in(days=-3))
    assert rows() == []


# --- Move, link only, cancel --------------------------------------------------------------

def test_a_move_bumps_the_version_writes_changed_and_sends_moved_once(client, case):
    row = make_appointment(client, case)
    new_start = start_in(days=4)
    response = post(client, change_body(case, row, start=stamp(new_start)))
    assert response.status_code == 200
    answer = response.json()
    assert str(AppointmentData.model_validate(answer['data']).appointment_id) == str(row.pk)
    assert answer['fields'] == ['appointment_id', 'appointments', 'cancel', 'change', 'record']
    row.refresh_from_db()
    assert (row.version, row.start, row.end - row.start) == (2, new_start, timedelta(minutes=30))
    assert row.link == LINK
    [event] = events('changed')
    assert event.aggregate_id == row.pk and event.aggregate_version == 2
    assert event.payload['version'] == 2 and event.payload['state'] == 'confirmed'
    assert event.payload['start'] == stamp(new_start)
    dumped = json.dumps(event.payload)
    assert LINK not in dumped and case.patient.code not in dumped
    assert kinds_and_versions() == [
        ('appointment_moved', 2, 'email'), ('appointment_moved', 2, 'sms'),
        ('appointment_new', 1, 'email'), ('appointment_new', 1, 'sms')]


def test_a_new_length_alone_is_a_move(client, case):
    row = make_appointment(client, case, minutes=20)
    assert post(client, change_body(case, row, minutes=30)).status_code == 200
    row.refresh_from_db()
    assert row.end - row.start == timedelta(minutes=30) and row.version == 2
    assert ('appointment_moved', 2, 'email') in kinds_and_versions()


def test_a_link_only_change_writes_changed_and_sends_updated(client, case):
    row = make_appointment(client, case)
    assert post(client, change_body(case, row, link=NEW_LINK)).status_code == 200
    row.refresh_from_db()
    assert (row.version, row.link) == (2, NEW_LINK)
    [event] = events('changed')
    assert NEW_LINK not in json.dumps(event.payload)
    assert ('appointment_updated', 2, 'email') in kinds_and_versions()
    assert ('appointment_updated', 2, 'sms') in kinds_and_versions()
    assert ('appointment_moved', 2, 'email') not in kinds_and_versions()


def test_a_move_with_a_new_link_is_a_move(client, case):
    row = make_appointment(client, case)
    assert post(client, change_body(case, row, start=stamp(start_in(days=5)),
                                    link=NEW_LINK)).status_code == 200
    assert ('appointment_moved', 2, 'email') in kinds_and_versions()


def test_a_cancel_marks_it_cancelled_writes_the_event_and_sends_cancelled(client, case):
    row = make_appointment(client, case)
    response = post(client, cancel_body(case, row))
    assert response.status_code == 200
    row.refresh_from_db()
    assert (row.state, row.version) == ('cancelled', 2)
    [event] = events('cancelled')
    assert event.aggregate_version == 2 and event.payload['state'] == 'cancelled'
    assert LINK not in json.dumps(event.payload)
    assert ('appointment_cancelled', 2, 'email') in kinds_and_versions()
    assert ('appointment_cancelled', 2, 'sms') in kinds_and_versions()
    listed = read(client, case).json()['data']['appointments']
    assert listed[0]['state'] == 'cancelled' and listed[0]['version'] == 2


def test_a_move_then_a_cancel_each_send_one_message_per_channel(client, case):
    row = make_appointment(client, case)
    assert post(client, change_body(case, row, start=stamp(start_in(days=4)))).status_code == 200
    row.refresh_from_db()
    assert post(client, cancel_body(case, row)).status_code == 200
    row.refresh_from_db()
    assert (row.state, row.version) == ('cancelled', 3)
    assert kinds_and_versions() == [
        ('appointment_cancelled', 3, 'email'), ('appointment_cancelled', 3, 'sms'),
        ('appointment_moved', 2, 'email'), ('appointment_moved', 2, 'sms'),
        ('appointment_new', 1, 'email'), ('appointment_new', 1, 'sms')]


# --- Stale, retry, past, cancelled ---------------------------------------------------------

def test_a_stale_version_changes_nothing(client, case):
    row = make_appointment(client, case)
    assert post(client, change_body(case, row, start=stamp(start_in(days=4)))).status_code == 200
    before = (events('changed').count(), Message.objects.count())
    response = post(client, change_body(case, row, expected=1, link=NEW_LINK))
    assert response.status_code == 409 and error(response) == 'stale_version'
    assert response.json()['current_version'] == 2
    stale_cancel = post(client, cancel_body(case, row, expected=1))
    assert stale_cancel.status_code == 409 and error(stale_cancel) == 'stale_version'
    row.refresh_from_db()
    assert (row.version, row.link, row.state) == (2, LINK, 'confirmed')
    assert (events('changed').count(), Message.objects.count()) == before


def test_a_stage_move_does_not_make_an_edit_stale(client, case):
    row = make_appointment(client, case)
    case.stage, case.version = stages.IN_DEVELOPMENT, case.version + 5
    case.save()
    assert post(client, change_body(case, row, link=NEW_LINK)).status_code == 200


def test_the_same_key_twice_is_one_change_and_one_message_per_channel(client, case):
    row = make_appointment(client, case)
    request = change_body(case, row, start=stamp(start_in(days=4)),
                          )
    request['idempotency_key'] = '7e7f39cb-3fb2-4e4c-b4a6-fa20c6b8744c'
    first, second = post(client, request), post(client, request)
    assert first.status_code == second.status_code == 200 and first.json() == second.json()
    row.refresh_from_db()
    assert row.version == 2 and events('changed').count() == 1
    assert Message.objects.filter(kind='appointment_moved').count() == 2


def test_the_same_cancel_key_twice_is_one_cancel(client, case):
    row = make_appointment(client, case)
    request = cancel_body(case, row)
    request['idempotency_key'] = '8f8f39cb-3fb2-4e4c-b4a6-fa20c6b8744c'
    assert post(client, request).status_code == post(client, request).status_code == 200
    assert events('cancelled').count() == 1
    assert Message.objects.filter(kind='appointment_cancelled').count() == 2


def test_a_cancel_of_a_past_call_cancels_and_sends_nothing(client, case):
    row = make_appointment(client, case, start=start_in(days=-3))
    assert post(client, cancel_body(case, row)).status_code == 200
    row.refresh_from_db()
    assert (row.state, row.version) == ('cancelled', 2)
    assert events('cancelled').count() == 1 and rows() == []


def test_a_past_call_cannot_be_moved_or_edited(client, case):
    row = make_appointment(client, case, start=start_in(days=-3))
    for asked in ({'start': stamp(start_in(days=2))}, {'link': NEW_LINK}):
        response = post(client, change_body(case, row, **asked))
        assert response.status_code == 409 and error(response) == 'refused'
        assert 'past' in response.json()['error']['message']
    row.refresh_from_db()
    assert row.version == 1 and not events('changed').exists()


def test_an_upcoming_call_cannot_be_moved_into_the_past(client, case):
    row = make_appointment(client, case)
    response = post(client, change_body(case, row, start=stamp(start_in(days=-2))))
    assert response.status_code == 409 and error(response) == 'refused'
    row.refresh_from_db()
    assert row.version == 1


def test_a_cancelled_call_cannot_be_changed_and_a_second_cancel_changes_nothing(client, case):
    row = make_appointment(client, case)
    assert post(client, cancel_body(case, row)).status_code == 200
    row.refresh_from_db()
    before = (events('cancelled').count(), Message.objects.count())
    response = post(client, change_body(case, row, link=NEW_LINK))
    assert response.status_code == 409 and error(response) == 'refused'
    assert 'cancelled' in response.json()['error']['message']
    again = post(client, cancel_body(case, row))
    assert again.status_code == 200
    row.refresh_from_db()
    assert (row.state, row.version) == ('cancelled', 2)
    assert (events('cancelled').count(), Message.objects.count()) == before
    stale = post(client, cancel_body(case, row, expected=1))
    assert stale.status_code == 409 and error(stale) == 'stale_version'


def test_a_change_that_changes_nothing_is_refused(client, case):
    row = make_appointment(client, case)
    same = {'start': stamp(row.start), 'minutes': 30, 'link': LINK}
    response = post(client, change_body(case, row, **same))
    assert response.status_code == 409 and error(response) == 'refused'
    row.refresh_from_db()
    assert row.version == 1


def test_a_length_over_the_cap_is_refused_and_a_premium_doctor_may_use_60(client, case,
                                                                          doctor):
    from integration.tests.test_remote_appointments import go_premium
    row = make_appointment(client, case, minutes=20)
    response = post(client, change_body(case, row, minutes=45))
    assert response.status_code == 409 and error(response) == 'refused'
    go_premium(doctor)
    assert post(client, change_body(case, row, minutes=60)).status_code == 200


@pytest.mark.parametrize('stage', [stages.PENDING_ASSIGNMENT, stages.CLOSED])
def test_outside_the_stage_window_nothing_changes(client, case, stage):
    row = make_appointment(client, case)
    case.stage = stage
    case.save()
    for request in (change_body(case, row, link=NEW_LINK), cancel_body(case, row)):
        response = post(client, request)
        assert response.status_code == 409 and error(response) == 'refused'
    row.refresh_from_db()
    assert (row.version, row.state) == (1, 'confirmed')


def test_a_patient_marked_for_deletion_is_refused(client, case, patient):
    row = make_appointment(client, case)
    patient.status = 'deleting'
    patient.save()
    assert post(client, cancel_body(case, row)).status_code == 409


# --- Roles, shape ----------------------------------------------------------------------------

def test_another_clinical_user_and_other_roles_are_refused_before_anything_changes(
        client, case):
    row = make_appointment(client, case)
    for request in (change_body(case, row, link=NEW_LINK), cancel_body(case, row)):
        assert post(client, request, role='clinical_user', sub=OTHER).status_code == 403
        assert post(client, request, role='commercial_manager').status_code == 403
    row.refresh_from_db()
    assert (row.version, row.state) == (1, 'confirmed')


def test_the_assigned_clinical_user_changes_and_cancels(client, case):
    row = make_appointment(client, case)
    assert post(client, change_body(case, row, link=NEW_LINK),
                role='clinical_user').status_code == 200
    row.refresh_from_db()
    assert post(client, cancel_body(case, row), role='clinical_user').status_code == 200


def test_an_unknown_appointment_and_one_of_another_case_are_404(client, case, other_doctor):
    row = make_appointment(client, case)
    ghost = body(case, {'cancel': {'appointment_id': str(uuid.uuid4()),
                                   'expected_version': 1}})
    assert post(client, ghost).status_code == 404
    other = make_case(service.create_patient(other_doctor, first_name='Luis', surname='Gil',
                                              actor=service.Actor('doctor', other_doctor.uid)))
    assert post(client, cancel_body(other, row)).status_code == 404
    row.refresh_from_db()
    assert row.state == 'confirmed'


@pytest.mark.parametrize('changes', [
    {'change': {'appointment_id': str(uuid.uuid4()), 'expected_version': 1}},
    {'change': {'appointment_id': str(uuid.uuid4()), 'expected_version': 1,
                'link': 'http://meet.example.com/x'}},
    {'change': {'appointment_id': str(uuid.uuid4()), 'expected_version': 1, 'minutes': 17}},
    {'cancel': {'appointment_id': str(uuid.uuid4())}},
    {'cancel': {'appointment_id': str(uuid.uuid4()), 'expected_version': 1, 'reason': 'x'}},
])
def test_a_malformed_change_is_a_400(client, case, changes):
    assert post(client, body(case, changes)).status_code == 400


# --- Messages: one per version and channel, no fallback, content --------------------------

def test_a_message_is_keyed_on_appointment_version_and_channel(client, case):
    row = make_appointment(client, case)
    before = Message.objects.count()
    messages.appointment_message(row, Message.APPOINTMENT_NEW)
    assert Message.objects.count() == before
    with pytest.raises(IntegrityError), transaction.atomic():
        Message.objects.create(kind='appointment_new', channel='email', appointment_id=row.pk,
                               appointment_version=1, recipient=case.patient.doctor)
    row.version = 2
    messages.appointment_message(row, Message.APPOINTMENT_MOVED)
    assert Message.objects.count() == before + 2


def test_a_message_has_exactly_one_key(client, case):
    row = make_appointment(client, case)
    with pytest.raises(IntegrityError), transaction.atomic():
        Message.objects.create(kind='appointment_new', channel='email', appointment_id=row.pk,
                               appointment_version=9, work_order_id=case.pk,
                               work_order_version=9, recipient=case.patient.doctor)
    with pytest.raises(IntegrityError), transaction.atomic():
        Message.objects.create(kind='appointment_new', channel='sms',
                               recipient=case.patient.doctor)


def test_both_messages_are_sent_and_a_failed_email_queues_no_extra_sms(
        client, case, sent_sms, monkeypatch):
    make_appointment(client, case)

    def raises(self, fail_silently=False):
        raise OSError('mailbox')
    monkeypatch.setattr('django.core.mail.EmailMessage.send', raises)
    before = Message.objects.count()
    deliver()
    states = {m.channel: m.state for m in rows()}
    assert states == {'email': 'failed', 'sms': 'sent'}
    assert Message.objects.count() == before and len(sent_sms) == 1


def test_each_message_has_the_code_the_time_in_the_doctors_zone_and_the_patient_link(
        client, case, doctor, sent_sms, settings):
    Profile.objects.update_or_create(user=doctor, defaults={'time_zone': 'Asia/Dubai'})
    directory('Europe/Madrid')
    start = (timezone.now() + timedelta(days=3)).replace(hour=10, minute=0, second=0,
                                                         microsecond=0)
    row = make_appointment(client, case, start=start)
    assert row.doctor_zone == 'Asia/Dubai'
    deliver()  # each message goes out before the next change (an older one is not due)
    assert post(client, change_body(case, row, link=NEW_LINK)).status_code == 200
    row.refresh_from_db()
    deliver()
    assert post(client, change_body(case, row, start=stamp(start + timedelta(hours=1)))
                ).status_code == 200
    row.refresh_from_db()
    deliver()
    assert post(client, cancel_body(case, row)).status_code == 200
    deliver()
    assert len(mail.outbox) == 4 and len(sent_sms) == 4
    local = start.astimezone(__import__('zoneinfo').ZoneInfo('Asia/Dubai'))
    patient_url = f'/patients/{case.patient.code}/'
    for text in [m.subject + '\n' + m.body for m in mail.outbox] + [b for _to, b in sent_sms]:
        assert case.patient.code in text
        assert patient_url in text
        for private in (LINK, NEW_LINK, ME, OTHER, 'Pérez', 'Ana', 'meet.example', 'Dr X',
                        doctor.email, 'specialist'):
            assert private not in text
    moved = next(m for m in mail.outbox if 'moved' in m.subject)
    assert f'{(local + timedelta(hours=1)):%H:%M}' in moved.body and 'Asia/Dubai' in moved.body
    assert '30 minutes' in moved.body
    updated = next(m for m in mail.outbox if 'details changed' in m.subject)
    assert 'Time:' not in updated.body
    cancelled = next(m for m in mail.outbox if 'cancelled' in m.subject)
    assert 'cancelled' in cancelled.body
    assert all(m.to == [doctor.email] for m in mail.outbox)
    assert {to for to, _b in sent_sms} == {MOBILE}


def test_the_message_is_in_the_doctors_language(client, case, doctor):
    Profile.objects.update_or_create(user=doctor, defaults={'language': 'es'})
    make_appointment(client, case)
    deliver()
    [email] = mail.outbox
    assert email.subject == f'Nueva cita para el paciente {case.patient.code}'
    assert 'Hola' in email.body and 'Hora:' in email.body


# --- What the doctor sees --------------------------------------------------------------------

def test_the_doctor_sees_a_cancelled_call_struck_through_without_the_link(client, case, doctor):
    row = make_appointment(client, case)
    assert post(client, cancel_body(case, row)).status_code == 200
    browser = Client()
    browser.force_login(doctor)
    html = browser.get(f'/en/patients/{case.patient.code}/').content.decode()
    assert 'data-appointment-cancelled' in html and 'line-through' in html
    assert 'Cancelled' in html and LINK not in html and 'data-appointment-link' not in html


# --- Review fixes ------------------------------------------------------------------------------

def test_a_message_for_an_older_version_ends_not_due_and_only_the_cancel_sends(
        client, case, sent_sms):
    row = make_appointment(client, case)
    row.refresh_from_db()
    assert post(client, cancel_body(case, row)).status_code == 200
    deliver()
    states = {(m.kind, m.channel): (m.state, m.reason) for m in rows()}
    assert states[('appointment_new', 'email')] == ('failed', 'not_due')
    assert states[('appointment_new', 'sms')] == ('failed', 'not_due')
    assert states[('appointment_cancelled', 'email')][0] == 'sent'
    assert states[('appointment_cancelled', 'sms')][0] == 'sent'
    assert len(mail.outbox) == 1 and 'cancelled' in mail.outbox[0].subject
    assert len(sent_sms) == 1


def test_a_move_to_a_start_in_the_past_is_refused(client, case):
    row = make_appointment(client, case)
    # Starts in the past but would still end in the future.
    response = post(client, change_body(case, row, start=stamp(timezone.now()
                                                               - timedelta(minutes=5)),
                                        minutes=30))
    assert response.status_code == 409 and error(response) == 'refused'
    row.refresh_from_db()
    assert row.version == 1


def test_a_minutes_only_change_that_ends_in_the_past_is_refused(client, case):
    row = make_appointment(client, case, start=timezone.now().replace(microsecond=0)
                           - timedelta(minutes=20), minutes=30)
    response = post(client, change_body(case, row, start=None, minutes=15))
    assert response.status_code == 409 and error(response) == 'refused'
    row.refresh_from_db()
    assert row.version == 1
