"""The appointments of a case (epic-appointments 12.1): staff record a call arranged outside the
site, and the doctor sees the case's calls on the patient file.

`record` (called by integration.appointments over the signed remote resource `appointment`,
mytp_core 0.54.0, as `admin_actor(<staff uuid>)`) writes one `Appointment` and the event
`appointment.recorded` (no link, no patient, no names: AD-23) in the caller's transaction, under
the work order's lock. It refuses, with a text for the staff member (`AppointmentRefused`):

- a case outside `mytp_core.stages.APPOINTMENT_STAGES` (`assigned` through `approved`), the
  window in which the doctor sees the block;
- a case without an assignee (the specialist is always the assigned one, decision 1a);
- a patient marked for deletion;
- a length over the cap of the work order: 60 minutes when it was paid on Premium
  (`call_premium`, recorded at payment by 12.3), else 30.

`change` and `cancel` (12.2, mytp_core 0.55.0) are made against the appointment's own version
(`StaleAppointment` when it moved meanwhile) under the same locks and window; a cancelled
appointment can't be changed again and a second cancel changes nothing; no past appointment can
be changed. Each writes `appointment.changed` / `appointment.cancelled` and, for an upcoming
call, the doctor's messages (`notifications.service.appointment_message`: `appointment_new` on a
record, `appointment_moved` for a new time or length, `appointment_updated` for a link only,
`appointment_cancelled`); a cancel of a past call (a correction) sends none.

`confirm` and `decline` (12.7, mytp_core 0.60.0) answer a doctor's `requested` appointment, against
its own version and under the same locks and window: only a requested one can be confirmed or
declined, and a confirm of one whose start has passed is refused. Each writes
`appointment.confirmed` / `appointment.declined` and, for an upcoming call, the doctor's message
(`appointment_confirmed`, `appointment_declined` by staff, `appointment_expired` when the expiry
job declined it, `automatic`); the messages carry no specialist and no free text.

A call in the past or the future is recorded alike (decision 2a). The doctor's view
(`doctor_view`) lists the upcoming calls (not yet ended; soonest first) with the date, time,
length and link, then the past ones (latest first) without the link, in the doctor's time zone;
a cancelled one stays in its list, struck through and without the link;
the specialist is never named (decision 7b); nothing outside the stage window.

`book` (12.6) is the doctor's own booking, from the booking page: it places the slot hold at the
admin site (12.5, outside any transaction), then, under the work order's lock, records a
`requested` / `booked` appointment and its event (the stage does not change, no message to the
doctor). The doctor's view shows such a row as "Waiting for confirmation", without a link.
"""
import logging
import zoneinfo
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.formats import date_format

from accounts import profile
from integration import hub, outbox
from integration.models import AdminDirectoryEntry
from mytp_core import stages
from mytp_core.contracts import (APPOINTMENT_CANCELLED, APPOINTMENT_CHANGED,
                                 APPOINTMENT_CONFIRMED, APPOINTMENT_DECLINED,
                                 APPOINTMENT_RECORDED)
from notifications import service as notifications
from notifications.models import Message
from patients import service as patients_service
from patients.models import Patient, WorkOrder

from . import availability
from .models import BOOKED, CANCELLED, CONFIRMED, DECLINED, RECORDED, REQUESTED, Appointment

logger = logging.getLogger(__name__)

WINDOW = stages.APPOINTMENT_STAGES
# The states that use up a call (12.4), past calls included: a call that happened is used.
# Cancelled and declined ones do not count (a decline, 12.7, gives the call back).
COUNTED = (REQUESTED, CONFIRMED)
# The call length cap of a recorded call (decision 2a of 12.3): 60 minutes when the work order
# was paid on Premium (`WorkOrder.call_premium`), else 30.
PREMIUM_MAX_MINUTES = 60
DEFAULT_MAX_MINUTES = 30

STAGE_REFUSED = 'Appointments can only be recorded from Assigned through Approved.'
NO_ASSIGNEE_REFUSED = 'The case has no assigned specialist, so no appointment can be recorded.'
PATIENT_REFUSED = 'The patient is marked for deletion, so no appointment can be recorded.'
LENGTH_REFUSED = 'The call can last at most %(minutes)d minutes for this doctor.'
CANCELLED_REFUSED = 'The appointment is cancelled, so it cannot be changed.'
DECLINED_REFUSED = 'The appointment was declined, so it cannot be changed.'
PAST_REFUSED = 'The appointment is in the past, so it cannot be changed.'
PAST_START_REFUSED = 'An appointment cannot be moved to a time in the past.'
NOTHING_REFUSED = 'Nothing was changed.'
CANCEL_STAGE_REFUSED = 'Appointments can only be changed from Assigned through Approved.'
BOOKING_REFUSED = 'Booking is not available for this case.'
NOT_REQUESTED_REFUSED = 'Only a requested appointment can be confirmed or declined.'
PAST_CONFIRM_REFUSED = 'The requested time has passed, so it cannot be confirmed.'


class AppointmentRefused(Exception):
    """The appointment cannot be recorded (the case's state, or a length over the cap):
    nothing changed. `message` is a fixed text for the staff member, never patient data."""

    def __init__(self, message):
        self.message = message
        super().__init__(message)


class BookingRefused(Exception):
    """The doctor's booking was refused (outside the window, no assignee, no calls left, no
    call length, a past start or a patient that is not theirs): nothing was written and any hold
    placed was released."""


class StaleAppointment(Exception):
    """The appointment is no longer at the expected version: nothing changed. `current` is its
    version now."""

    def __init__(self, current):
        self.current = current
        super().__init__('the appointment was changed meanwhile')


class AppointmentGone(Exception):
    """The appointment does not exist on that work order."""


def max_minutes(work_order):
    """The longest call staff may record on `work_order`: 60 when it was paid on Premium (the
    allowance recorded at payment, 12.3), else 30 (also for a case with no allowance)."""
    return PREMIUM_MAX_MINUTES if work_order.call_premium else DEFAULT_MAX_MINUTES


def specialist_zone(admin_uuid):
    """The specialist's zone name from the admin directory, else the site's."""
    entry = AdminDirectoryEntry.objects.filter(pk=admin_uuid).first()
    name = entry.time_zone if entry is not None and entry.time_zone else settings.TIME_ZONE
    try:
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return settings.TIME_ZONE
    return name


@dataclass(frozen=True)
class CallsStatus:
    """The calls of a work order: `calls` paid for, `used` (counted appointments), `left`
    (never negative), whether the doctor `can_book` (always when there is no allowance, else
    while `left` is above 0) and whether the next one is the `last_call` (`left` == 1)."""
    calls: int
    used: int
    left: int
    can_book: bool
    last_call: bool


def used_calls(work_order):
    """The number of appointments of `work_order` in a `COUNTED` state."""
    return Appointment.objects.filter(work_order_id=work_order.pk, state__in=COUNTED).count()


def calls_status(work_order):
    """The `CallsStatus` of `work_order`, or None when it has no allowance (`calls` null: no
    calls, or not paid or backfilled), which means no limit. Reads `WorkOrder.calls` only."""
    if work_order is None or work_order.calls is None:
        return None
    used = used_calls(work_order)
    left = max(work_order.calls - used, 0)
    return CallsStatus(calls=work_order.calls, used=used, left=left, can_book=left > 0,
                       last_call=left == 1)


def can_book(work_order):
    """Whether the doctor may book another call: True with no allowance or calls left."""
    status = calls_status(work_order)
    return status is None or status.can_book


def in_window(work_order):
    """Whether a case's stage allows an appointment (and so the doctor's block)."""
    return work_order is not None and work_order.stage in WINDOW


def event_payload(appointment):
    """The payload of `appointment.recorded`: ids, specialist, times, state, origin and
    version. Never the link, the patient or a name (mytp-core refuses extras)."""
    return {'appointment_id': appointment.pk, 'work_order_id': appointment.work_order_id,
            'specialist': appointment.specialist_uuid, 'start': appointment.start,
            'end': appointment.end, 'state': appointment.state, 'origin': appointment.origin,
            'version': appointment.version}


def record(work_order, actor, role, start, minutes, link=None):
    """Record a confirmed appointment on `work_order` as the admin user `actor`
    (`subscriptions.service.admin_actor`) with the token's `role`, in the caller's
    transaction: the row and its event. `start` is an aware datetime, `minutes` a whole number
    (the contract checked 15 to 60 on 5-minute steps and the link's https form). Returns the
    `Appointment`. Raises AppointmentRefused (nothing written)."""
    if getattr(actor, 'type', None) != 'admin' or getattr(actor, 'uuid', None) is None:
        raise patients_service.InvalidActor('appointments are recorded by an admin user')
    locked = WorkOrder.objects.select_for_update().select_related('patient__doctor').get(
        pk=work_order.pk)
    if locked.patient.status in (Patient.DELETING, Patient.ERASED):
        raise AppointmentRefused(PATIENT_REFUSED)
    if locked.stage not in WINDOW:
        raise AppointmentRefused(STAGE_REFUSED)
    if locked.assignee_uuid is None:
        raise AppointmentRefused(NO_ASSIGNEE_REFUSED)
    doctor = locked.patient.doctor
    cap = max_minutes(locked)
    if minutes > cap:
        raise AppointmentRefused(LENGTH_REFUSED % {'minutes': cap})
    now = timezone.now()
    # Decided once, under the lock: the counted calls before this one are all the allowance.
    over = locked.calls is not None and used_calls(locked) >= locked.calls
    appointment = Appointment.objects.create(
        work_order=locked, specialist_uuid=locked.assignee_uuid, start=start,
        end=start + timedelta(minutes=minutes),
        specialist_zone=specialist_zone(locked.assignee_uuid),
        doctor_zone=profile.doctor_zone(doctor)[0], link=link or '', origin=RECORDED,
        state=CONFIRMED, recorded_by_uuid=actor.uuid, recorded_by_role=role[:40],
        recorded_at=now, version=1, over_allowance=over)
    outbox.record(APPOINTMENT_RECORDED, appointment.pk, appointment.version,
                  event_payload(appointment))
    if appointment.end > now:
        notifications.appointment_message(appointment, Message.APPOINTMENT_NEW)
    logger.info('work order %s: appointment %s recorded by %s as %s', locked.pk,
                appointment.pk, actor.uuid, role)
    return appointment


def _bookable(work_order, doctor):
    """Whether `work_order` (locked or not) may be booked by `doctor` now."""
    return (work_order is not None and in_window(work_order)
            and work_order.patient.doctor_id == doctor.pk
            and work_order.patient.status not in (Patient.DELETING, Patient.ERASED)
            and work_order.assignee_uuid is not None and bool(work_order.call_minutes)
            and can_book(work_order))


def bookable(patient):
    """The patient's current work order when the doctor may book a call on it (in the window,
    an assignee, a recorded call length and calls left), else None."""
    work_order = patients_service.current_work_order(patient)
    if work_order is None or not _bookable(work_order, patient.doctor):
        return None
    return work_order


class _HoldOwned(BookingRefused):
    """Refused, but the hold belongs to an appointment that was saved: it must stay."""


def booked_already(patient, appointment_id):
    """The appointment `appointment_id` when it already exists on the patient's current work
    order (a double click whose first request succeeded), else None."""
    work_order = patients_service.current_work_order(patient)
    if work_order is None:
        return None
    return Appointment.objects.filter(pk=appointment_id, work_order_id=work_order.pk).first()


def book(doctor, patient, appointment_id, start, now=None):
    """The doctor books a call at `start` (an aware datetime from the free slots) on the
    patient's case. `appointment_id` is generated by the booking page: a second call with the
    same id and start returns the first row and places nothing. Order: checks, the hold at the
    admin site (outside any transaction), then under the work order's lock the checks again
    (the assignee must be the one the hold was placed for), the row (`requested`, origin
    `booked`, stage unchanged) and its event. If the transaction refuses or fails, or the admin
    site could not answer the hold, the hold is released when no appointment with that id was
    saved (best effort). Returns the `Appointment`. Raises BookingRefused, and
    `appointments.availability.SlotTaken`, `integration.hub.HubRefused` or `HubUnavailable`
    from the hold."""
    work_order = patients_service.current_work_order(patient)
    if patient.doctor_id != doctor.pk or work_order is None:
        raise BookingRefused(BOOKING_REFUSED)
    existing = Appointment.objects.filter(pk=appointment_id).first()
    if existing is not None:
        if existing.work_order_id != work_order.pk:
            raise BookingRefused(BOOKING_REFUSED)
        return existing
    now = now or timezone.now()
    if start.tzinfo is None or start <= now or not _bookable(work_order, doctor):
        raise BookingRefused(BOOKING_REFUSED)
    minutes = work_order.call_minutes
    assignee = work_order.assignee_uuid
    try:
        availability.place_hold(appointment_id, work_order, start, minutes)
    except hub.HubUnavailable:
        # Possibly a timeout after the admin site placed it.
        _release_unless_saved(appointment_id)
        raise
    try:
        with transaction.atomic():
            locked = WorkOrder.objects.select_for_update().select_related(
                'patient__doctor').get(pk=work_order.pk)
            existing = Appointment.objects.filter(pk=appointment_id).first()
            if existing is not None:
                # A double click: the other request wrote it first and its hold is this one.
                if existing.work_order_id == locked.pk and existing.start == start:
                    return existing
                raise _HoldOwned(BOOKING_REFUSED)
            if not _bookable(locked, doctor) or locked.assignee_uuid != assignee:
                raise BookingRefused(BOOKING_REFUSED)
            appointment = Appointment.objects.create(
                id=appointment_id, work_order=locked, specialist_uuid=locked.assignee_uuid,
                start=start, end=start + timedelta(minutes=minutes),
                specialist_zone=specialist_zone(locked.assignee_uuid),
                doctor_zone=profile.doctor_zone(doctor)[0], link='', origin=BOOKED,
                state=REQUESTED, recorded_by_uuid=None, recorded_by_role='doctor',
                recorded_at=now, version=1,
                over_allowance=locked.calls is not None and used_calls(locked) >= locked.calls)
            outbox.record(APPOINTMENT_RECORDED, appointment.pk, appointment.version,
                          event_payload(appointment))
    except _HoldOwned:
        raise
    except IntegrityError:
        existing = Appointment.objects.filter(pk=appointment_id,
                                              work_order_id=work_order.pk,
                                              start=start).first()
        if existing is not None:
            return existing
        _release_unless_saved(appointment_id)
        raise
    except BaseException:
        _release_unless_saved(appointment_id)
        raise
    logger.info('work order %s: appointment %s booked by its doctor', work_order.pk,
                appointment.pk)
    return appointment


def _release_unless_saved(appointment_id):
    """Release the hold unless an appointment with that id exists (another request may have
    committed it, and the hold is then its own)."""
    if not Appointment.objects.filter(pk=appointment_id).exists():
        _release(appointment_id)


def _release(appointment_id):
    """Release the hold of a booking that was not written. Best effort: a pending hold lapses
    by itself after 15 minutes."""
    try:
        availability.release_hold(appointment_id)
    except hub.HubLookupFailed:
        logger.warning('appointment %s: its hold could not be released', appointment_id)


def _lock(work_order, appointment_id, actor, expected_version):
    """The locked work order and appointment for a change or cancel, after the actor, the
    appointment and the version were checked. Raises InvalidActor, AppointmentGone,
    StaleAppointment, AppointmentRefused (a patient marked for deletion)."""
    if getattr(actor, 'type', None) != 'admin' or getattr(actor, 'uuid', None) is None:
        raise patients_service.InvalidActor('appointments are changed by an admin user')
    locked = WorkOrder.objects.select_for_update().select_related('patient__doctor').get(
        pk=work_order.pk)
    try:
        row = Appointment.objects.select_for_update().get(pk=appointment_id,
                                                          work_order_id=locked.pk)
    except (Appointment.DoesNotExist, ValueError, TypeError):
        raise AppointmentGone(str(appointment_id)) from None
    if row.version != expected_version:
        raise StaleAppointment(row.version)
    if locked.patient.status in (Patient.DELETING, Patient.ERASED):
        raise AppointmentRefused(PATIENT_REFUSED)
    return locked, row


def change(work_order, actor, role, appointment_id, expected_version, start=None, minutes=None,
           link=None):
    """Change the appointment `appointment_id` of `work_order` as the admin user `actor` with
    the token's `role`, in the caller's transaction: a new `start` (aware datetime), a new
    length in `minutes` and/or a new https `link` (each None when unchanged), against the
    appointment's own `expected_version`. Version + 1, the event `appointment.changed`, and an
    `appointment_moved` message (time or length changed) or `appointment_updated` (link only).
    Returns the `Appointment`. Raises AppointmentGone, StaleAppointment, AppointmentRefused
    (cancelled, past, outside the window, a past new start, over the cap, nothing changed)."""
    locked, row = _lock(work_order, appointment_id, actor, expected_version)
    if row.state == CANCELLED:
        raise AppointmentRefused(CANCELLED_REFUSED)
    if row.state == DECLINED:
        raise AppointmentRefused(DECLINED_REFUSED)
    if locked.stage not in WINDOW:
        raise AppointmentRefused(CANCEL_STAGE_REFUSED)
    now = timezone.now()
    if row.end <= now:
        raise AppointmentRefused(PAST_REFUSED)
    if minutes is not None and timedelta(minutes=minutes) != row.end - row.start:
        # The cap applies to a new length only: a unchanged one stays as it was recorded.
        cap = max_minutes(locked)
        if minutes > cap:
            raise AppointmentRefused(LENGTH_REFUSED % {'minutes': cap})
    new_start = start if start is not None else row.start
    length = (timedelta(minutes=minutes) if minutes is not None else row.end - row.start)
    new_end = new_start + length
    if new_start != row.start:
        if new_start <= now:
            raise AppointmentRefused(PAST_START_REFUSED)
    elif new_end != row.end and new_end <= now:
        raise AppointmentRefused(PAST_START_REFUSED)
    moved = (new_start, new_end) != (row.start, row.end)
    link_changed = link is not None and link != row.link
    if not moved and not link_changed:
        raise AppointmentRefused(NOTHING_REFUSED)
    row.start, row.end = new_start, new_end
    if link_changed:
        row.link = link
    row.version += 1
    row.save(update_fields=['start', 'end', 'link', 'version'])
    outbox.record(APPOINTMENT_CHANGED, row.pk, row.version, event_payload(row))
    notifications.appointment_message(
        row, Message.APPOINTMENT_MOVED if moved else Message.APPOINTMENT_UPDATED)
    logger.info('work order %s: appointment %s changed by %s as %s (version %s)', locked.pk,
                row.pk, actor.uuid, role, row.version)
    return row


def cancel(work_order, actor, role, appointment_id, expected_version):
    """Cancel the appointment `appointment_id` of `work_order` as the admin user `actor`, in
    the caller's transaction, against the appointment's own `expected_version`: state
    `cancelled`, version + 1, the event `appointment.cancelled` and, for an upcoming call, an
    `appointment_cancelled` message (a past call, a correction, sends none). A second cancel
    at the current version changes nothing. Returns the `Appointment`. Raises AppointmentGone,
    StaleAppointment, AppointmentRefused (outside the window)."""
    locked, row = _lock(work_order, appointment_id, actor, expected_version)
    if row.state in (CANCELLED, DECLINED):
        return row  # final already: nothing changes, no event, no message
    if locked.stage not in WINDOW:
        raise AppointmentRefused(CANCEL_STAGE_REFUSED)
    now = timezone.now()
    upcoming = row.end > now
    row.state = CANCELLED
    row.version += 1
    row.save(update_fields=['state', 'version'])
    outbox.record(APPOINTMENT_CANCELLED, row.pk, row.version, event_payload(row))
    if upcoming:
        notifications.appointment_message(row, Message.APPOINTMENT_CANCELLED)
    logger.info('work order %s: appointment %s cancelled by %s as %s (version %s)', locked.pk,
                row.pk, actor.uuid, role, row.version)
    return row


def _answer(work_order, actor, appointment_id, expected_version, past_refused=None):
    """The locked row of a confirm or decline: `_lock`, then only a `requested` one, inside the
    window, and (a confirm) not yet started. Raises what `_lock` raises and AppointmentRefused."""
    locked, row = _lock(work_order, appointment_id, actor, expected_version)
    if row.state != REQUESTED:
        raise AppointmentRefused(NOT_REQUESTED_REFUSED)
    if locked.stage not in WINDOW:
        raise AppointmentRefused(CANCEL_STAGE_REFUSED)
    if past_refused and row.start <= timezone.now():
        raise AppointmentRefused(past_refused)
    return locked, row


def confirm(work_order, actor, role, appointment_id, expected_version):
    """Confirm the requested appointment `appointment_id` of `work_order` as the admin user
    `actor`, in the caller's transaction, against the appointment's own `expected_version`:
    state `confirmed`, version + 1, the event `appointment.confirmed` and an
    `appointment_confirmed` message. The hold stays firm. Returns the `Appointment`. Raises
    AppointmentGone, StaleAppointment, AppointmentRefused (not requested, start passed,
    outside the window)."""
    locked, row = _answer(work_order, actor, appointment_id, expected_version,
                          PAST_CONFIRM_REFUSED)
    row.state = CONFIRMED
    row.version += 1
    row.save(update_fields=['state', 'version'])
    outbox.record(APPOINTMENT_CONFIRMED, row.pk, row.version, event_payload(row))
    if row.end > timezone.now():
        notifications.appointment_message(row, Message.APPOINTMENT_CONFIRMED)
    logger.info('work order %s: appointment %s confirmed by %s as %s (version %s)', locked.pk,
                row.pk, actor.uuid, role, row.version)
    return row


def decline(work_order, actor, role, appointment_id, expected_version, automatic=False):
    """Decline the requested appointment `appointment_id` of `work_order` as the admin user
    `actor` (the expiry job writes with `automatic` true), in the caller's transaction, against
    the appointment's own `expected_version`: state `declined`, version + 1, the event
    `appointment.declined` (the admin site releases the hold) and, for an upcoming call, an
    `appointment_declined` message (`appointment_expired` when `automatic`). Returns the
    `Appointment`. Raises AppointmentGone, StaleAppointment, AppointmentRefused (not
    requested, outside the window)."""
    locked, row = _answer(work_order, actor, appointment_id, expected_version)
    row.state = DECLINED
    row.version += 1
    row.save(update_fields=['state', 'version'])
    outbox.record(APPOINTMENT_DECLINED, row.pk, row.version, event_payload(row))
    if row.end > timezone.now():
        notifications.appointment_message(
            row, Message.APPOINTMENT_EXPIRED if automatic else Message.APPOINTMENT_DECLINED)
    logger.info('work order %s: appointment %s declined%s by %s as %s (version %s)', locked.pk,
                row.pk, ' automatically' if automatic else '', actor.uuid, role, row.version)
    return row


def staff_appointments(work_order):
    """The work order's appointments, soonest first, for the staff read."""
    return list(Appointment.objects.filter(work_order_id=work_order.pk).order_by('start', 'id'))


def _entry(appointment, zone, with_link):
    start = appointment.start.astimezone(zone)
    end = appointment.end.astimezone(zone)
    cancelled = appointment.state == CANCELLED
    declined = appointment.state == DECLINED
    requested = appointment.state == REQUESTED
    link = (appointment.link if with_link and not cancelled and not declined and not requested
            and appointment.link.lower().startswith('https://') else '')
    return {'id': appointment.pk, 'date': date_format(start, 'l j F Y'),
            'time': date_format(start, 'H:i'), 'end_time': date_format(end, 'H:i'),
            'minutes': int((appointment.end - appointment.start).total_seconds() // 60),
            'link': link, 'cancelled': cancelled, 'declined': declined, 'requested': requested}


def doctor_view(patient, now=None):
    """What the patient file's appointments slot shows: `{'zone': <name>, 'upcoming': [...],
    'past': [...], 'calls': CallsStatus | None, 'can_book': bool, 'calls_used_up': bool}`, or None when the case is outside the stage window
    or has neither an appointment nor an allowance.
    Times are in the doctor's zone, formatted in the active language; the specialist is not
    named; a past entry carries no link."""
    work_order = patients_service.current_work_order(patient)
    if not in_window(work_order):
        return None
    rows = list(Appointment.objects.filter(work_order_id=work_order.pk,
                                           state__in=(REQUESTED, CONFIRMED, DECLINED, CANCELLED)
                                           ).order_by('start', 'id'))
    calls = calls_status(work_order)
    if not rows and calls is None:
        return None
    now = now or timezone.now()
    name, zone = profile.doctor_zone(patient.doctor)
    upcoming = [_entry(row, zone, True) for row in rows if row.end > now]
    past = [_entry(row, zone, False) for row in reversed(rows) if row.end <= now]
    return {'zone': name, 'upcoming': upcoming, 'past': past, 'calls': calls,
            'can_book': _bookable(work_order, patient.doctor),
            'calls_used_up': calls is not None and not calls.can_book}
