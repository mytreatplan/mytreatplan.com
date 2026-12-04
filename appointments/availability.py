"""The portal's side of the admin site's free slots and slot holds (epic-appointments 12.5,
mytp-core 0.56.0, AD-21): a thin client over `integration.hub`, used by the doctor's booking
(12.6). The admin site owns the specialists' calendars and holds; this region keeps nothing of
what it answers (each call asks again).

- `free_slots(work_order, after=None, limit=10)`: the assignee's free slots for a call of the
  case's recorded minutes (`WorkOrder.call_minutes`, 12.3), none earlier than 72 working hours
  from now. A `FreeSlots` answer.
- `place_hold(appointment_id, work_order, start, minutes)`: hold the slot for the appointment id
  this region generates before it records the appointment; pending for 15 minutes on the admin
  site. Placing the same id again at the same time is harmless. A `HoldAnswer`.
- `release_hold(appointment_id)`: release it (the booking was abandoned). A `HoldAnswer`.

Failures are `integration.hub`'s: `HubUnavailable` (the admin site cannot answer now: the caller
shows booking as unavailable; nothing is retried in the background) and `HubRefused`. Two
refusals: `SlotTaken` (409 `slot_taken`, a `HubRefused`: someone holds that time; offer the slots
again), and ``http_404_not_found`` / ``http_409_no_specialist``, which stay a plain `HubRefused`
with that code. Nothing of a patient travels: the work order's id, the
appointment id, a time and a length.
"""
from datetime import UTC

from integration import hub
from mytp_core.contracts import FreeSlots, HoldAnswer
from mytp_core.contracts.hub import (FREE_SLOTS_PATH, MAX_SLOTS, PLACE_HOLD_PATH,
                                     RELEASE_HOLD_PATH)

SLOT_TAKEN_CODE = 'http_409_slot_taken'
DEFAULT_LIMIT = 10


class SlotTaken(hub.HubRefused):
    """The time is held by someone else (the admin site's 409 `slot_taken`)."""


def _utc(moment):
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError('a time must be aware')
    return moment.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def free_slots(work_order, after=None, limit=DEFAULT_LIMIT):
    """The free slots of the work order's assignee (`FreeSlots`): up to `limit` (1 to 20), from
    the date `after` (a `date`, optional) and no earlier than 72 working hours from now, for a
    call of the work order's recorded minutes. ValueError for a work order whose allowance was
    never recorded (no call length: `fill_call_allowance` records it)."""
    if not work_order.call_minutes:
        raise ValueError('the work order has no recorded call length')
    if not 1 <= limit <= MAX_SLOTS:
        raise ValueError(f'limit is 1 to {MAX_SLOTS}')
    query = {'work_order': str(work_order.pk), 'minutes': work_order.call_minutes,
             'limit': limit}
    if after is not None:
        query['after'] = after.isoformat()
    return hub.lookup(FREE_SLOTS_PATH, FreeSlots, query)


def place_hold(appointment_id, work_order, start, minutes):
    """Hold the assignee for the appointment `appointment_id` (a UUID this region generated), on
    `work_order` (its id or the row), from `start` (aware) for `minutes` (15 to 60 in steps of
    5): a `HoldAnswer`. SlotTaken when the time is taken."""
    body = {'appointment': str(appointment_id),
            'work_order': str(getattr(work_order, 'pk', work_order)),
            'start': _utc(start), 'minutes': minutes}
    try:
        return hub.post(PLACE_HOLD_PATH, body, HoldAnswer)
    except hub.HubRefused as exc:
        if exc.code == SLOT_TAKEN_CODE:
            raise SlotTaken(exc.code) from None
        raise


def release_hold(appointment_id):
    """Release the hold of `appointment_id`: a `HoldAnswer` (state `released`)."""
    return hub.post(RELEASE_HOLD_PATH, {'appointment': str(appointment_id)}, HoldAnswer)
