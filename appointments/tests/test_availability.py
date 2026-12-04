"""The portal's client of the admin site's free slots and slot holds
(epic-appointments 12.5, appointments.availability): the query and bodies it sends (the case's
recorded minutes, UTC times, ids only), the answers it reads, the slot taken, and the admin site
down, with the admin faked at mytp_core.interface._open. No test reaches the network."""
import uuid
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from appointments import availability
from integration import hub
from integration.tests.test_hub import (ADMIN_URL, NOW, FakeAdmin, hold_for,
                                        interface_settings)
from mytp_core import interface
from mytp_core.contracts import FreeSlots, HoldAnswer
from mytp_core.contracts.hub import FREE_SLOTS_PATH, PLACE_HOLD_PATH, RELEASE_HOLD_PATH
from patients.models import WorkOrder

__all__ = ['interface_settings']  # a shared fixture

pytestmark = pytest.mark.django_db

APPOINTMENT = uuid.UUID('6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f')


@pytest.fixture
def admin(monkeypatch):
    fake = FakeAdmin()
    monkeypatch.setattr(interface, '_open', fake)
    return fake


class Case:
    """A work order as the client reads it: an id and the recorded call length."""

    def __init__(self, call_minutes=30):
        self.pk = uuid.UUID('0b9a8c7d-6e5f-4a3b-9c2d-1e0f9a8b7c6d')
        self.call_minutes = call_minutes


def test_free_slots_asks_with_the_recorded_minutes(admin):
    result = availability.free_slots(Case(45), after=date(2026, 12, 14), limit=5)
    assert isinstance(result, FreeSlots) and result.region == 'eu'
    url = admin.calls[0][0]
    assert url == (f'{ADMIN_URL}{FREE_SLOTS_PATH}?region=eu&work_order={Case().pk}'
                   '&minutes=45&limit=5&after=2026-12-14')


def test_free_slots_defaults_to_ten_and_no_date(admin):
    availability.free_slots(Case())
    assert admin.calls[0][0].endswith('&minutes=30&limit=10')


@pytest.mark.parametrize('minutes, limit', [(None, 10), (0, 10), (30, 0), (30, 21)])
def test_free_slots_refuses_what_the_admin_would_before_any_call(admin, minutes, limit):
    with pytest.raises(ValueError):
        availability.free_slots(Case(minutes), limit=limit)
    assert admin.calls == []


def test_a_work_order_row_is_enough(admin):
    row = WorkOrder(id=uuid.uuid4(), call_minutes=30)
    availability.free_slots(row)
    assert f'work_order={row.id}' in admin.calls[0][0]


def test_place_hold_sends_utc_and_ids_only(admin):
    admin.path, admin.answer_for = PLACE_HOLD_PATH, hold_for
    madrid = timezone(timedelta(hours=1))
    answer = availability.place_hold(APPOINTMENT, Case(), datetime(2026, 12, 14, 10, 0,
                                                                   tzinfo=madrid), 30)
    assert isinstance(answer, HoldAnswer) and answer.state == 'pending'
    assert admin.posted == [(PLACE_HOLD_PATH, {
        'appointment': str(APPOINTMENT), 'work_order': str(Case().pk),
        'start': '2026-12-14T09:00:00Z', 'minutes': 30})]
    # A work order's id works as well as the row.
    availability.place_hold(APPOINTMENT, Case().pk, datetime(2026, 12, 14, 9, tzinfo=UTC), 30)
    assert admin.posted[1][1]['work_order'] == str(Case().pk)


def test_place_hold_refuses_a_naive_time_before_any_call(admin):
    with pytest.raises(ValueError):
        availability.place_hold(APPOINTMENT, Case(), datetime(2026, 12, 14, 9), 30)
    assert admin.calls == []


def test_a_taken_slot_is_slot_taken(admin):
    admin.path, admin.answer_for, admin.taken = PLACE_HOLD_PATH, hold_for, True
    with pytest.raises(availability.SlotTaken) as caught:
        availability.place_hold(APPOINTMENT, Case(), NOW + timedelta(days=3), 30)
    assert isinstance(caught.value, hub.HubRefused) and caught.value.outcome == 'refused'


def test_other_refusals_stay_plain_refusals(admin):
    admin.path, admin.answer_for, admin.setting_off = PLACE_HOLD_PATH, hold_for, True
    with pytest.raises(hub.HubRefused) as caught:
        availability.place_hold(APPOINTMENT, Case(), NOW + timedelta(days=3), 30)
    assert caught.value.code == 'http_404_not_found'
    assert not isinstance(caught.value, availability.SlotTaken)


def test_release_hold_posts_the_appointment_id(admin):
    admin.path, admin.answer_for = RELEASE_HOLD_PATH, hold_for
    availability.release_hold(APPOINTMENT)
    assert admin.posted == [(RELEASE_HOLD_PATH, {'appointment': str(APPOINTMENT)})]


def test_the_admin_site_down_is_unavailable_for_all_three(admin):
    admin.down = True
    for call in (lambda: availability.free_slots(Case()),
                 lambda: availability.place_hold(APPOINTMENT, Case(), NOW, 30),
                 lambda: availability.release_hold(APPOINTMENT)):
        with pytest.raises(hub.HubUnavailable) as caught:
            call()
        assert (caught.value.outcome, caught.value.code) == ('unavailable', 'network')
    # Nothing was retried in the background.
    assert len(admin.calls) == 3


def test_a_timeout_is_unavailable(admin, monkeypatch):
    monkeypatch.setattr(hub, 'OVERALL_CAP', 0.1)
    admin.delay = 0.4
    with pytest.raises(hub.HubUnavailable) as caught:
        availability.free_slots(Case())
    assert caught.value.code == 'timeout'
    import threading
    for thread in threading.enumerate():
        if thread.name == 'hub-lookup':
            thread.join(5)


def test_a_busy_process_is_unavailable_without_a_call(admin, monkeypatch):
    import threading
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(hub, '_slots', slots)
    slots.acquire()
    with pytest.raises(hub.HubUnavailable) as caught:
        availability.release_hold(APPOINTMENT)
    assert caught.value.code == 'busy' and admin.calls == []


