"""The doctor books an appointment (epic-appointments 12.6): the booking page and `service.book`
against the hub faked at `appointments.availability` (the wire itself is covered by
test_availability, 12.5; its autouse signing keys clash with the catalogue fixture here), every
row of the I/O matrix. Times are built from the real clock, consistently; no test reaches the
network."""
import re
import uuid
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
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
        self.zone = settings.TIME_ZONE  # the specialist's, as the admin site reads `after`

    def free_slots(self, work_order, after=None, limit=10):
        self.lookups.append((work_order.pk, after, limit))
        if self.lookup_error:
            raise self.lookup_error
        chosen = self.slots
        if after is not None:
            floor = datetime.combine(after, time(0), tzinfo=ZoneInfo(self.zone))
            chosen = [slot for slot in chosen if slot[0] >= floor]
        return FreeSlots.model_validate(free_slots('eu', NOW, chosen[:limit]))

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
    assert fake.lookups == [(wo.pk, None, 20)] and SPECIALIST not in html


def slot_values(html):
    return re.findall(r'name="start" value="([^"]+)"', html)


def page_through(client, patient):
    """Follow the "Later days" links to the end: every slot value offered, in order."""
    seen, link = [], url(patient)
    for _ in range(10):
        html = client.get(link).content.decode()
        seen += slot_values(html)
        found = re.search(r'href="([^"]+)" class="[^"]*" data-book-later', html)
        if not found:
            return seen
        link = found.group(1).replace('&amp;', '&')
    raise AssertionError('the paging never ended')


def test_a_day_with_more_than_ten_slots_pages_through_all_of_them(client, patient, fake):
    case(patient)
    day2 = FIRST + timedelta(days=1)
    fake.slots = ([(FIRST + timedelta(minutes=30 * i), FIRST + timedelta(minutes=30 * i + 30))
                   for i in range(15)]
                  + [(day2 + timedelta(hours=i), day2 + timedelta(hours=i, minutes=30))
                     for i in range(4)])
    seen = page_through(client, patient)
    expected = [slot[0].astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ') for slot in fake.slots]
    assert seen == expected
    assert all(limit == 20 for _, _, limit in fake.lookups)


def test_paging_with_different_doctor_and_specialist_zones(client, patient, fake, monkeypatch):
    case(patient)
    fake.zone = 'Pacific/Auckland'
    monkeypatch.setattr(service, 'specialist_zone', lambda uuid_: 'Pacific/Auckland')
    # Two-hourly slots over three days: the doctor's and the specialist's days are offset by
    # ten hours or more, and no specialist day holds more than the hub's 20.
    start = FIRST.replace(hour=0)
    fake.slots = [(start + timedelta(hours=2 * i), start + timedelta(hours=2 * i, minutes=30))
                  for i in range(36)]
    seen = page_through(client, patient)
    assert seen == [slot[0].astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
                    for slot in fake.slots]


def test_an_empty_filtered_full_page_asks_from_the_next_day(client, patient, fake):
    case(patient)
    day2 = FIRST + timedelta(days=1)
    fake.slots = ([(FIRST + timedelta(minutes=15 * i), FIRST + timedelta(minutes=15 * i + 10))
                   for i in range(20)]
                  + [(day2, day2 + timedelta(minutes=30))])
    last = fake.slots[19][0].astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
    html = client.get(url(patient) + '?from=' + last).content.decode()
    assert slot_values(html) == [day2.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')]


@pytest.mark.parametrize('bad', ['x', '2026-12-10T09:00:00', ''])
def test_a_bad_from_is_ignored(client, patient, fake, bad):
    case(patient)
    html = client.get(url(patient) + '?from=' + bad).content.decode()
    assert html.count('data-book-slot') == 3


def test_the_last_call_needs_the_tick_box(client, patient, fake):
    case(patient, calls=1)
    assert 'data-book-understood' in client.get(url(patient)).content.decode()
    response = post(client, patient)
    assert response.status_code == 302 and response['Location'] == url(patient)
    assert fake.holds == [] and not requested()
    assert post(client, patient, understood='on').status_code == 302
    assert len(requested()) == 1


def test_a_double_click_on_the_last_call_is_not_a_tick_box_error(client, patient, fake):
    case(patient, calls=1)
    appointment = uuid.uuid4()
    post(client, patient, appointment, understood='on')
    again = post(client, patient, appointment)
    assert again['Location'] == f'/en/patients/{patient.code}/'
    assert 'Tick' not in client.get(again['Location']).content.decode()
    assert len(requested()) == 1 and len(fake.holds) == 1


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
    again = post(client, patient, appointment)
    assert again.status_code == 302 and again['Location'] == f'/en/patients/{patient.code}/'
    assert 'is requested' in client.get(again['Location']).content.decode()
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


@pytest.mark.parametrize('new', [None, uuid.UUID('7a2d3e4f-5b6c-4d7e-9f80-1b2c3d4e5f60')])
def test_reassigned_between_hold_and_save_releases_the_hold(patient, fake, doctor, monkeypatch,
                                                            new):
    wo = case(patient)
    appointment = uuid.uuid4()
    original = fake.place_hold

    def place_then_reassign(*args):
        original(*args)
        WorkOrder.objects.filter(pk=wo.pk).update(assignee_uuid=new)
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
    appointment = uuid.uuid4()

    def broken(*args, **kwargs):
        raise RuntimeError('outbox down')
    monkeypatch.setattr(service.outbox, 'record', broken)
    released = []

    def no_release(appointment_id):
        released.append(appointment_id)
        raise hub.HubUnavailable('down')
    monkeypatch.setattr(availability, 'release_hold', no_release)
    with pytest.raises(RuntimeError):
        service.book(doctor, patient, appointment, FIRST)
    assert released == [appointment] and not Appointment.objects.exists()


def test_a_hold_is_released_only_when_no_appointment_has_that_id(patient, fake):
    wo = case(patient)
    saved = uuid.uuid4()
    Appointment.objects.create(
        id=saved, work_order=wo, specialist_uuid=SPECIALIST, start=FIRST,
        end=FIRST + timedelta(minutes=30), specialist_zone='Europe/Madrid',
        doctor_zone='Europe/Madrid', state=REQUESTED, origin=BOOKED)
    service._release_unless_saved(saved)
    assert fake.releases == []
    unsaved = uuid.uuid4()
    service._release_unless_saved(unsaved)
    assert fake.releases == [unsaved]


def test_an_existing_row_with_another_start_is_refused_without_a_release(
        patient, fake, doctor, monkeypatch):
    wo = case(patient)
    appointment = uuid.uuid4()
    original = fake.place_hold

    def place_then_other_request_saves(*args):
        original(*args)
        Appointment.objects.create(
            id=appointment, work_order=wo, specialist_uuid=SPECIALIST,
            start=FIRST + timedelta(days=1), end=FIRST + timedelta(days=1, minutes=30),
            specialist_zone='Europe/Madrid', doctor_zone='Europe/Madrid', state=REQUESTED,
            origin=BOOKED)
    monkeypatch.setattr(availability, 'place_hold', place_then_other_request_saves)
    with pytest.raises(service.BookingRefused):
        service.book(doctor, patient, appointment, FIRST)
    assert fake.releases == [] and Appointment.objects.count() == 1


def test_an_id_of_another_work_orders_appointment_is_refused_before_any_hold(
        patient, fake, doctor):
    other = case(patient, stage=stages.CLOSED)
    taken = uuid.uuid4()
    Appointment.objects.create(
        id=taken, work_order=other, specialist_uuid=SPECIALIST, start=FIRST,
        end=FIRST + timedelta(minutes=30), specialist_zone='Europe/Madrid',
        doctor_zone='Europe/Madrid', state=REQUESTED, origin=BOOKED)
    case(patient)
    with pytest.raises(service.BookingRefused):
        service.book(doctor, patient, taken, FIRST + timedelta(hours=1))
    assert fake.holds == [] and fake.releases == []


def test_hub_unavailable_on_the_hold_releases_it_best_effort(client, patient, fake):
    case(patient)
    fake.hold_error = hub.HubUnavailable('timeout')
    appointment = uuid.uuid4()
    response = post(client, patient, appointment)
    assert fake.releases == [appointment] and not requested()
    assert 'Booking is not available right now' in client.get(
        response['Location']).content.decode()


def test_a_failed_release_after_a_hub_timeout_is_swallowed(client, patient, fake, monkeypatch):
    case(patient)
    fake.hold_error = hub.HubUnavailable('timeout')

    def no_release(appointment_id):
        raise hub.HubUnavailable('down')
    monkeypatch.setattr(availability, 'release_hold', no_release)
    assert post(client, patient).status_code == 302 and not requested()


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
