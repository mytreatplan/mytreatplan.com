"""The specialist confirms or declines a requested appointment (epic-appointments 12.7;
mytp_core 0.60.0, resource `appointment`): the signed `confirm` and `decline` writes against the
appointment's own version, the events, the doctor's messages and the patient file, with the
plan's matrix. The admin site is played by its signing key (a fixed, non-secret test seed); no
test reaches the network."""
import json
from datetime import timedelta

import pytest
from django.core import mail
from django.test import Client
from django.utils import timezone

from accounts.models import Profile
from appointments import service as appts
from appointments.models import Appointment
from integration.models import OutboxEvent
from integration.tests.test_remote_appointments import (ME, OTHER, LINK, admin_site,  # noqa: F401
                                                        body, case, client, post,
                                                        start_in)
from mytp_core import stages
from notifications import sms
from notifications.models import Message
from notifications.tasks import send_message
from patients.tests.conftest import *  # noqa: F401,F403

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'admin_site')]

MOBILE = '+34699111222'


@pytest.fixture(autouse=True)
def sent_sms(doctor, monkeypatch):
    doctor.phone = MOBILE
    doctor.save()
    sent = []
    monkeypatch.setattr(sms.FakeSmsSender, 'send',
                        lambda self, to, body, reference='': sent.append((to, body)))
    return sent


def make_request(case, start=None, state='requested', link='', minutes=30):
    start = start or start_in(days=2)
    return Appointment.objects.create(
        work_order=case, specialist_uuid=ME, start=start, end=start + timedelta(minutes=minutes),
        specialist_zone='Europe/Madrid', doctor_zone='Europe/Madrid', link=link,
        origin='booked', state=state, recorded_by_role='doctor', version=1)


def answer_body(case, row, name, expected=None, **given):
    asked = {'appointment_id': str(row.pk),
             'expected_version': row.version if expected is None else expected, **given}
    return body(case, {name: asked})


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


# --- Confirm -----------------------------------------------------------------------------

def test_a_confirm_marks_it_confirmed_writes_the_event_and_tells_the_doctor(client, case):
    row = make_request(case)
    response = post(client, answer_body(case, row, 'confirm'))
    assert response.status_code == 200
    row.refresh_from_db()
    assert (row.state, row.version, row.origin) == ('confirmed', 2, 'booked')
    [event] = events('confirmed')
    assert event.aggregate_id == row.pk and event.aggregate_version == 2
    assert event.payload['state'] == 'confirmed' and event.payload['version'] == 2
    assert not events('declined').exists()
    assert kinds_and_versions() == [('appointment_confirmed', 2, 'email'),
                                    ('appointment_confirmed', 2, 'sms')]


def test_a_confirmed_message_has_the_12_2_fields_and_no_names(client, case, doctor, sent_sms):
    row = make_request(case)
    assert post(client, answer_body(case, row, 'confirm')).status_code == 200
    deliver()
    [email] = mail.outbox
    text = email.subject + email.body + sent_sms[0][1]
    assert case.patient.code in text and f'/patients/{case.patient.code}' in text
    assert 'confirmed' in email.subject
    assert str(ME) not in text and LINK not in text and 'Dr ' not in text
    assert len(sent_sms) == 1


def test_a_confirm_twice_or_with_an_old_version_is_refused(client, case):
    row = make_request(case)
    assert post(client, answer_body(case, row, 'confirm')).status_code == 200
    again = post(client, answer_body(case, row, 'confirm', expected=2))
    assert again.status_code == 409 and error(again) == 'refused'
    stale = post(client, answer_body(case, row, 'confirm', expected=1))
    assert stale.status_code == 409 and error(stale) == 'stale_version'
    assert stale.json()['current_version'] == 2
    assert events('confirmed').count() == 1 and Message.objects.count() == 2


def test_a_confirm_of_a_request_whose_start_has_passed_is_refused(client, case):
    row = make_request(case, start=start_in(hours=-1))
    response = post(client, answer_body(case, row, 'confirm'))
    assert response.status_code == 409 and error(response) == 'refused'
    row.refresh_from_db()
    assert (row.state, row.version) == ('requested', 1) and rows() == []


def test_the_same_confirm_key_twice_is_one_confirm_and_one_message_per_channel(client, case):
    row = make_request(case)
    request = answer_body(case, row, 'confirm')
    request['idempotency_key'] = '7e7f39cb-3fb2-4e4c-b4a6-fa20c6b8744c'
    first, second = post(client, request), post(client, request)
    assert first.status_code == second.status_code == 200 and first.json() == second.json()
    assert events('confirmed').count() == 1 and len(rows()) == 2


# --- Decline -----------------------------------------------------------------------------

def test_a_decline_marks_it_declined_writes_the_event_and_sends_declined(client, case):
    row = make_request(case)
    response = post(client, answer_body(case, row, 'decline'))
    assert response.status_code == 200
    row.refresh_from_db()
    assert (row.state, row.version) == ('declined', 2)
    [event] = events('declined')
    assert event.aggregate_version == 2 and event.payload['state'] == 'declined'
    assert LINK not in json.dumps(event.payload)
    assert kinds_and_versions() == [('appointment_declined', 2, 'email'),
                                    ('appointment_declined', 2, 'sms')]


def test_a_decline_gives_the_call_back(client, case):
    case.calls = 1
    case.save()
    row = make_request(case)
    assert appts.used_calls(case) == 1
    assert post(client, answer_body(case, row, 'decline')).status_code == 200
    assert appts.used_calls(case) == 0 and appts.can_book(case)


def test_the_declined_text_and_the_expired_text_differ(client, case, sent_sms):
    staff, auto = make_request(case), make_request(case, start=start_in(days=3))
    assert post(client, answer_body(case, staff, 'decline')).status_code == 200
    assert post(client, answer_body(case, auto, 'decline', automatic=True)).status_code == 200
    assert sorted({m.kind for m in rows()}) == ['appointment_declined', 'appointment_expired']
    deliver()
    texts = {m.subject: m.body for m in mail.outbox}
    assert any('Your specialist cannot make this time. Please book another.' in body_
               for body_ in texts.values())
    assert any('Your request was not confirmed in time. Please book another.' in body_
               for body_ in texts.values())
    assert len(sent_sms) == 2
    for text in [t for _to, t in sent_sms] + [e.body for e in mail.outbox]:
        assert 'specialist' not in text.lower().replace('your specialist cannot', '')
        assert case.patient.code in text


def test_a_decline_of_a_past_request_sends_no_message(client, case):
    row = make_request(case, start=start_in(days=-1))
    assert post(client, answer_body(case, row, 'decline', automatic=True)).status_code == 200
    row.refresh_from_db()
    assert row.state == 'declined' and rows() == []


def test_the_message_is_in_the_doctors_language(client, case, doctor):
    Profile.objects.update_or_create(user=doctor, defaults={'language': 'es'})
    staff, auto = make_request(case), make_request(case, start=start_in(days=3))
    assert post(client, answer_body(case, staff, 'confirm')).status_code == 200
    assert post(client, answer_body(case, auto, 'decline', automatic=True)).status_code == 200
    deliver()
    subjects = sorted(e.subject for e in mail.outbox)
    assert subjects == [f'Cita confirmada para el paciente {case.patient.code}',
                        f'Cita sin confirmar para el paciente {case.patient.code}']


# --- Refusals ------------------------------------------------------------------------------

@pytest.mark.parametrize('name', ['confirm', 'decline'])
@pytest.mark.parametrize('state', ['confirmed', 'declined', 'cancelled'])
def test_only_a_requested_appointment_can_be_answered(client, case, name, state):
    row = make_request(case, state=state)
    response = post(client, answer_body(case, row, name))
    assert response.status_code == 409 and error(response) == 'refused'
    row.refresh_from_db()
    assert (row.state, row.version) == (state, 1)
    assert not events('confirmed').exists() and not events('declined').exists()
    assert rows() == []


@pytest.mark.parametrize('name', ['confirm', 'decline'])
def test_a_case_outside_the_window_is_refused(client, case, name):
    row = make_request(case)
    case.stage = stages.PENDING_PAYMENT
    case.save()
    response = post(client, answer_body(case, row, name))
    assert response.status_code == 409 and error(response) == 'refused'
    row.refresh_from_db()
    assert row.state == 'requested'


@pytest.mark.parametrize('name', ['confirm', 'decline'])
def test_a_clinical_user_answers_only_their_assigned_cases(client, case, name):
    row = make_request(case)
    assert post(client, answer_body(case, row, name), role='clinical_user').status_code == 200
    row = make_request(case, start=start_in(days=3))
    case.assignee_uuid = OTHER
    case.save()
    response = post(client, answer_body(case, row, name), role='clinical_user')
    assert response.status_code == 403
    row.refresh_from_db()
    assert row.state == 'requested'


@pytest.mark.parametrize('name', ['confirm', 'decline'])
def test_an_unknown_appointment_is_not_found(client, case, name):
    row = make_request(case)
    request = answer_body(case, row, name)
    row.delete()
    assert post(client, request).status_code == 404


# --- What the doctor sees --------------------------------------------------------------------

def page(doctor, case):
    browser = Client()
    browser.force_login(doctor)
    return browser.get(f'/en/patients/{case.patient.code}/').content.decode()


def test_a_confirmed_request_shows_the_link_and_a_declined_one_is_struck_through(
        client, case, doctor):
    confirmed = make_request(case, link=LINK)
    declined = make_request(case, start=start_in(days=3), link=LINK)
    html = page(doctor, case)
    assert 'Waiting for confirmation' in html and 'data-appointment-link' not in html
    assert post(client, answer_body(case, confirmed, 'confirm')).status_code == 200
    html = page(doctor, case)
    assert html.count('Waiting for confirmation') == 1 and 'data-appointment-link' in html
    assert post(client, answer_body(case, declined, 'decline')).status_code == 200
    html = page(doctor, case)
    assert 'data-appointment-declined' in html and 'Declined' in html
    assert 'Waiting for confirmation' not in html and 'line-through' in html
    assert html.count('data-appointment-link') == 1


def test_a_declined_row_no_longer_counts(case):
    case.calls = 2
    case.save()
    make_request(case)
    make_request(case, start=start_in(days=3), state='declined')
    assert appts.calls_status(case).used == 1


# --- A declined request is final (review) --------------------------------------------------

def test_a_declined_appointment_cannot_be_changed(client, case):
    row = make_request(case, state='declined')
    request = body(case, {'change': {'appointment_id': str(row.pk), 'expected_version': 1,
                                     'link': LINK}})
    response = post(client, request)
    assert response.status_code == 409 and error(response) == 'refused'
    row.refresh_from_db()
    assert (row.state, row.version) == ('declined', 1)
    assert not events('changed').exists() and rows() == []


def test_a_cancel_of_a_declined_appointment_changes_nothing(client, case):
    row = make_request(case, state='declined')
    assert post(client, answer_body(case, row, 'cancel')).status_code == 200
    row.refresh_from_db()
    assert (row.state, row.version) == ('declined', 1)
    assert not events('cancelled').exists() and rows() == []
