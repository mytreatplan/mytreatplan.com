"""The doctor books an appointment (epic-appointments 12.6): the booking page and `service.book`
against the hub faked at `appointments.availability` (the wire itself is covered by
test_availability, 12.5; its autouse signing keys clash with the catalogue fixture here), every
row of the I/O matrix. Times are built from the real clock, consistently; no test reaches the
network."""
import uuid
from datetime import UTC, timedelta

import pytest
from django.test import Client
from django.utils import timezone

from appointments import availability
from appointments import service as _service
from appointments.models import BOOKED, REQUESTED, Appointment
from integration import hub
from integration.models import OutboxEvent
from mytp_core import stages
from mytp_core.contracts import FreeSlots, free_slots
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the doctor, patient, catalogue)
from patients.tests.conftest import IN_HOUSE

service = _service

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls')]

SPECIALIST = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
NOW = timezone.now().replace(microsecond=0)
FIRST = (NOW + timedelta(days=5)).replace(hour=9, minute=0, second=0)
SLOT = FIRST.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def case(patient, calls=2, stage=stages.ASSIGNED, minutes=30, assignee=SPECIALIST):
    return WorkOrder.objects.create(
        patient=patient, order_line_id=uuid.uuid4(), product_id=IN_HOUSE['medium'], stage=stage,
        actor_type='system', assignee_uuid=assignee, calls=calls, call_minutes=minutes)


class FakeHub:
    """`appointments.availability` faked: the slots offered and what to raise."""

    def __init__(self):
        self.lookups, self.holds, self.releases = [], [], []
        self.slots = [(FIRST + timedelta(hours=i), FIRST + timedelta(hours=i, minutes=30))
                      for i in range(3)]
        self.lookup_error = self.hold_error = None

    def free_slots(self, work_order, after=None, limit=10):
        self.lookups.append((work_order.pk, after, limit))
        if self.lookup_error:
            raise self.lookup_error
        return FreeSlots.model_validate(free_slots('eu', NOW, self.slots))

    def place_hold(self, appointment_id, work_order, start, minutes):
        if self.hold_error:
            raise self.hold_error
        self.holds.append((appointment_id, start, minutes))

    def release_hold(self, appointment_id):
        self.releases.append(appointment_id)


@pytest.fixture
def fake(monkeypatch):
    hub_fake = FakeHub()
    for name in ('free_slots', 'place_hold', 'release_hold'):
        monkeypatch.setattr(availability, name, getattr(hub_fake, name))
    return hub_fake


@pytest.fixture
def client(doctor):
    client = Client()
    client.force_login(doctor)
    return client


def url(patient):
    return f'/en/patients/{patient.code}/book/'


def post(client, patient, appointment=None, start=SLOT, **extra):
    data = {'appointment': str(appointment or uuid.uuid4()), 'start': start, **extra}
    return client.post(url(patient), data)


def requested():
    return list(Appointment.objects.filter(state=REQUESTED, origin=BOOKED))


# --- The patient file ------------------------------------------------------------------------

def test_the_file_shows_the_button_and_never_calls_the_hub(client, patient, fake):
    case(patient)
    html = client.get(f'/en/patients/{patient.code}/').content.decode()
    assert 'data-appointments-book' in html and f'/patients/{patient.code}/book/' in html
    assert fake.lookups == [] and fake.holds == []


def test_zero_calls_left_shows_the_support_message_and_no_button(client, patient, fake):
    wo = case(patient, calls=1)
    service.book(patient.doctor, patient, uuid.uuid4(), FIRST)
    html = client.get(f'/en/patients/{patient.code}/').content.decode()
    assert wo.calls == 1
    assert 'data-appointments-book' not in html
    assert 'data-appointments-no-calls' in html and '/support/' in html


@pytest.mark.parametrize('stage', [stages.PENDING_ASSIGNMENT, stages.CLOSED])
def test_no_button_outside_the_window(client, patient, fake, stage):
    case(patient, stage=stage)
    html = client.get(f'/en/patients/{patient.code}/').content.decode()
    assert 'data-appointments-book' not in html
    assert client.get(url(patient)).status_code == 404
    assert post(client, patient).status_code == 404
    assert fake.holds == []


def test_no_call_minutes_means_unavailable(client, patient, fake):
    case(patient, minutes=None)
    assert 'data-appointments-book' not in client.get(
        f'/en/patients/{patient.code}/').content.decode()
    response = client.get(url(patient))
    assert response.status_code == 302 and fake.lookups == []
    assert post(client, patient).status_code == 302 and fake.holds == []


def test_another_doctors_patient_is_a_404(other_doctor, patient, fake):
    case(patient)
    other = Client()
    other.force_login(other_doctor)
    assert other.get(url(patient)).status_code == 404
    assert other.post(url(patient), {'appointment': str(uuid.uuid4()), 'start': SLOT}
                      ).status_code == 404
    assert fake.holds == [] and not requested()


def test_requested_row_reads_waiting_for_confirmation_without_link(client, patient, fake):
    case(patient)
    service.book(patient.doctor, patient, uuid.uuid4(), FIRST)
    html = client.get(f'/en/patients/{patient.code}/').content.decode()
    assert 'Waiting for confirmation' in html and 'data-appointment-link' not in html
    assert SPECIALIST not in html


# --- The booking page ------------------------------------------------------------------------

def test_the_page_lists_the_slots_grouped_by_day(client, patient, fake):
    wo = case(patient)
    html = client.get(url(patient)).content.decode()
    assert html.count('data-book-slot') == 3 and html.count('data-book-day') == 1
    assert 'data-book-last-call' not in html and 'The call lasts 30 minutes' in html
    assert fake.lookups == [(wo.pk, None, 10)] and SPECIALIST not in html


def test_a_full_page_offers_later_days(client, patient, fake):
    case(patient)
    fake.slots = [(FIRST + timedelta(hours=i), FIRST + timedelta(hours=i, minutes=30))
                  for i in range(10)]
    html = client.get(url(patient)).content.decode()
    assert 'data-book-later' in html and 'after=' in html


def test_the_last_call_needs_the_tick_box(client, patient, fake):
    case(patient, calls=1)
    assert 'data-book-understood' in client.get(url(patient)).content.decode()
    response = post(client, patient)
    assert response.status_code == 302 and response['Location'] == url(patient)
    assert fake.holds == [] and not requested()
    assert post(client, patient, understood='on').status_code == 302
    assert len(requested()) == 1


def test_admin_down_on_the_page(client, patient, fake):
    case(patient)
    fake.lookup_error = hub.HubUnavailable('down')
    html = client.get(url(patient)).content.decode()
    assert 'Booking is not available right now. Try again later.' in html
    assert 'data-book-slot' not in html and 'Traceback' not in html


# --- Booking ---------------------------------------------------------------------------------

def test_happy_path(client, patient, fake):
    wo = case(patient)
    appointment = uuid.uuid4()
    response = post(client, patient, appointment)
    assert response.status_code == 302 and response['Location'] == f'/en/patients/{patient.code}/'
    row = Appointment.objects.get()
    assert (row.pk, row.state, row.origin, row.version) == (appointment, REQUESTED, BOOKED, 1)
    assert (row.recorded_by_role, row.recorded_by_uuid, row.link) == ('doctor', None, '')
    assert str(row.specialist_uuid) == SPECIALIST and row.end - row.start == timedelta(minutes=30)
    assert row.start == FIRST and not row.over_allowance
    assert fake.holds == [(appointment, FIRST, 30)] and fake.releases == []
    wo.refresh_from_db()
    assert wo.stage == stages.ASSIGNED
    event = OutboxEvent.objects.get(type='appointment.recorded')
    assert event.payload['state'] == 'requested' and event.payload['origin'] == 'booked'
    assert 'link' not in event.payload and patient.code not in str(event.payload)
    assert service.calls_status(wo).left == 1


def test_a_double_click_books_once_and_holds_once(client, patient, fake):
    case(patient)
    appointment = uuid.uuid4()
    post(client, patient, appointment)
    post(client, patient, appointment)
    assert Appointment.objects.count() == 1 and len(fake.holds) == 1
    assert OutboxEvent.objects.filter(type='appointment.recorded').count() == 1


def test_slot_taken_shows_fresh_slots(client, patient, fake):
    case(patient)
    fake.hold_error = availability.SlotTaken('http_409_slot_taken')
    response = post(client, patient)
    html = response.content.decode()
    assert response.status_code == 200 and 'That time is no longer available' in html
    assert html.count('data-book-slot') == 3 and not requested()


def test_admin_down_on_booking(client, patient, fake):
    case(patient)
    fake.hold_error = hub.HubUnavailable('down')
    response = post(client, patient)
    assert response.status_code == 302 and not requested()
    page = client.get(response['Location']).content.decode()
    assert 'Booking is not available right now. Try again later.' in page


def test_another_refusal_is_a_plain_message(client, patient, fake):
    case(patient)
    fake.hold_error = hub.HubRefused('http_409_no_specialist')
    response = post(client, patient)
    assert response.status_code == 302 and not requested()
    assert 'Booking is not available for this case.' in client.get(
        response['Location']).content.decode()


def test_reassigned_between_hold_and_save_releases_the_hold(patient, fake, doctor, monkeypatch):
    wo = case(patient)
    appointment = uuid.uuid4()
    original = fake.place_hold

    def place_then_reassign(*args):
        original(*args)
        WorkOrder.objects.filter(pk=wo.pk).update(assignee_uuid=None)
    monkeypatch.setattr(availability, 'place_hold', place_then_reassign)
    with pytest.raises(service.BookingRefused):
        service.book(doctor, patient, appointment, FIRST)
    assert fake.releases == [appointment] and not Appointment.objects.exists()


def test_the_last_call_is_taken_between_hold_and_save(patient, fake, doctor, monkeypatch):
    wo = case(patient, calls=1)
    appointment = uuid.uuid4()
    original = fake.place_hold

    def place_then_staff_records(*args):
        original(*args)
        Appointment.objects.create(
            work_order=wo, specialist_uuid=SPECIALIST, start=FIRST + timedelta(days=1),
            end=FIRST + timedelta(days=1, minutes=30), specialist_zone='Europe/Madrid',
            doctor_zone='Europe/Madrid', state='confirmed')
    monkeypatch.setattr(availability, 'place_hold', place_then_staff_records)
    with pytest.raises(service.BookingRefused):
        service.book(doctor, patient, appointment, FIRST)
    assert fake.releases == [appointment]


def test_a_failed_transaction_releases_the_hold_and_a_failed_release_is_swallowed(
        patient, fake, doctor, monkeypatch):
    case(patient)

    def broken(*args, **kwargs):
        raise RuntimeError('outbox down')
    monkeypatch.setattr(service.outbox, 'record', broken)

    def no_release(appointment_id):
        raise hub.HubUnavailable('down')
    monkeypatch.setattr(availability, 'release_hold', no_release)
    with pytest.raises(RuntimeError):
        service.book(doctor, patient, uuid.uuid4(), FIRST)
    assert not Appointment.objects.exists()


def test_a_past_or_naive_start_is_refused_before_any_hold(patient, fake, doctor):
    case(patient)
    with pytest.raises(service.BookingRefused):
        service.book(doctor, patient, uuid.uuid4(), NOW - timedelta(hours=1))
    with pytest.raises(service.BookingRefused):
        service.book(doctor, patient, uuid.uuid4(), FIRST.replace(tzinfo=None))
    assert fake.holds == []


def test_a_bad_form_is_refused(client, patient, fake):
    case(patient)
    assert post(client, patient, start='tomorrow').status_code == 302
    assert client.post(url(patient), {'appointment': 'x', 'start': SLOT}).status_code == 302
    assert fake.holds == [] and not requested()


def test_login_is_required(patient, fake):
    case(patient)
    assert Client().get(url(patient)).status_code == 302


def test_the_page_and_the_row_are_in_spanish(client, patient, fake):
    case(patient)
    page = client.get(f'/es/patients/{patient.code}/book/').content.decode()
    assert 'Reservar una llamada' in page and 'La llamada dura 30 minutos.' in page
    service.book(patient.doctor, patient, uuid.uuid4(), FIRST)
    file = client.get(f'/es/patients/{patient.code}/').content.decode()
    assert 'Pendiente de confirmación' in file
