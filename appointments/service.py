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
- a length over the cap of the doctor's current tier. TEMPORARY SEAM: 60 minutes on Premium,
  else 30. Entry 12.3 replaces `max_minutes` with the allowance recorded on the work order at
  payment.

A call in the past or the future is recorded alike (decision 2a). The doctor's view
(`doctor_view`) lists the upcoming calls (not yet ended; soonest first) with the date, time,
length and link, then the past ones (latest first) without the link, in the doctor's time zone;
the specialist is never named (decision 7b); nothing outside the stage window.
"""
import logging
import zoneinfo
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from django.utils.formats import date_format

from accounts import profile
from integration import outbox
from integration.models import AdminDirectoryEntry
from mytp_core import stages
from mytp_core.contracts import APPOINTMENT_RECORDED
from patients import service as patients_service
from patients.models import Patient, WorkOrder
from subscriptions import service as subscriptions

from .models import CONFIRMED, RECORDED, Appointment

logger = logging.getLogger(__name__)

WINDOW = stages.APPOINTMENT_STAGES
# TEMPORARY (12.1): the call length cap by the doctor's current tier, until 12.3 records the
# allowance on the work order at payment.
PREMIUM_MAX_MINUTES = 60
DEFAULT_MAX_MINUTES = 30

STAGE_REFUSED = 'Appointments can only be recorded from Assigned through Approved.'
NO_ASSIGNEE_REFUSED = 'The case has no assigned specialist, so no appointment can be recorded.'
PATIENT_REFUSED = 'The patient is marked for deletion, so no appointment can be recorded.'
LENGTH_REFUSED = 'The call can last at most %(minutes)d minutes for this doctor.'


class AppointmentRefused(Exception):
    """The appointment cannot be recorded (the case's state, or a length over the cap):
    nothing changed. `message` is a fixed text for the staff member, never patient data."""

    def __init__(self, message):
        self.message = message
        super().__init__(message)


def max_minutes(doctor):
    """The longest call staff may record for `doctor`'s cases: 60 on Premium, else 30.
    TEMPORARY: 12.3 replaces this with the allowance recorded at payment."""
    tier = subscriptions.effective(doctor, log_drift=False).tier
    return PREMIUM_MAX_MINUTES if tier == subscriptions.PREMIUM else DEFAULT_MAX_MINUTES


def specialist_zone(admin_uuid):
    """The specialist's zone name from the admin directory, else the site's."""
    entry = AdminDirectoryEntry.objects.filter(pk=admin_uuid).first()
    name = entry.time_zone if entry is not None and entry.time_zone else settings.TIME_ZONE
    try:
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return settings.TIME_ZONE
    return name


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
    cap = max_minutes(doctor)
    if minutes > cap:
        raise AppointmentRefused(LENGTH_REFUSED % {'minutes': cap})
    now = timezone.now()
    appointment = Appointment.objects.create(
        work_order=locked, specialist_uuid=locked.assignee_uuid, start=start,
        end=start + timedelta(minutes=minutes),
        specialist_zone=specialist_zone(locked.assignee_uuid),
        doctor_zone=profile.doctor_zone(doctor)[0], link=link or '', origin=RECORDED,
        state=CONFIRMED, recorded_by_uuid=actor.uuid, recorded_by_role=role[:40],
        recorded_at=now, version=1)
    outbox.record(APPOINTMENT_RECORDED, appointment.pk, appointment.version,
                  event_payload(appointment))
    logger.info('work order %s: appointment %s recorded by %s as %s', locked.pk,
                appointment.pk, actor.uuid, role)
    return appointment


def staff_appointments(work_order):
    """The work order's appointments, soonest first, for the staff read."""
    return list(Appointment.objects.filter(work_order_id=work_order.pk).order_by('start', 'id'))


def _entry(appointment, zone, with_link):
    start = appointment.start.astimezone(zone)
    end = appointment.end.astimezone(zone)
    link = appointment.link if with_link and appointment.link.lower().startswith('https://') else ''
    return {'id': appointment.pk, 'date': date_format(start, 'l j F Y'),
            'time': date_format(start, 'H:i'), 'end_time': date_format(end, 'H:i'),
            'minutes': int((appointment.end - appointment.start).total_seconds() // 60),
            'link': link}


def doctor_view(patient, now=None):
    """What the patient file's appointments slot shows: `{'zone': <name>, 'upcoming': [...],
    'past': [...]}`, or None when the case is outside the stage window or has no appointment.
    Times are in the doctor's zone, formatted in the active language; the specialist is not
    named; a past entry carries no link."""
    work_order = patients_service.current_work_order(patient)
    if not in_window(work_order):
        return None
    rows = list(Appointment.objects.filter(work_order_id=work_order.pk,
                                           state=CONFIRMED).order_by('start', 'id'))
    if not rows:
        return None
    now = now or timezone.now()
    name, zone = profile.doctor_zone(patient.doctor)
    upcoming = [_entry(row, zone, True) for row in rows if row.end > now]
    past = [_entry(row, zone, False) for row in reversed(rows) if row.end <= now]
    return {'zone': name, 'upcoming': upcoming, 'past': past}
