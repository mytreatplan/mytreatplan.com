"""A case's appointments on the admin site (epic-appointments 12.1; mytp_core 0.54.0, resource
`appointment`, area `work_orders`): staff record an appointment arranged outside the site (by
WhatsApp or email) against a work order and read the case's appointments, which the doctor sees
on the patient file from Assigned through Approved (appointments.service).

The record is the work order (its UUID is the `object_id`, so the role's scope and the assignee
check come for free). Its version is fixed at 1, as the subscription's and the patient work
order's: each write creates one appointment, a work order's version moves with stage changes,
and the idempotency key (integration.remote.remote_write) stops a duplicate.

`GET /api/v1/remote/appointments?id=<work order uuid>` (integration.remote.remote_read, logged
first): `appointments`, soonest first, each `{appointment_id, work_order_id, specialist_uuid,
start, end, state, origin, specialist_zone, doctor_zone, link, recorded_by, recorded_at,
version}` (`link` null when there is none; the link is shown to staff only). The write names are
in the answer as null (a role's fields include its writable names).

`POST` to the same route (idempotent): `changes` exactly one of `{"record": {"start",
"minutes", "link"}}` (`AppointmentChanges`: UTC start, 15 to 60 minutes on 5-minute steps, an
optional https link), `{"change": {"appointment_id", "expected_version", "start", "minutes",
"link"}}` (0.55.0, 12.2: at least one of the last three) and `{"cancel": {"appointment_id",
"expected_version"}}`, then (0.60.0, 12.7) `{"confirm": {"appointment_id", "expected_version"}}`
and `{"decline": {"appointment_id", "expected_version", "automatic"}}` for a `requested`
appointment (the specialist, or the admin site's expiry job with `automatic` true). The record is still the work order (scope and assignee) and its fixed
version is 1; the version a change or cancel races is the appointment's own (inside the change):
a stale one is 409 `stale_version` with the current version, an unknown appointment a 404.
`update` is a thin adapter (AD-15) over `appointments.service.record`, `change` or `cancel` as
`admin_actor(<staff uuid>)`. A case outside Assigned through Approved, without an assignee, with
a patient marked for deletion, or a length over the doctor's cap is a 409 `refused` with a text
for the staff member (`Refused`). The answer's `appointment_id` is the new appointment.

The event `appointment.recorded` is written in the same transaction (no link, patient or name).
No patient name, link or file in a log line (AD-23)."""
import logging
import uuid
from datetime import UTC, datetime

from appointments import service as appointments_service
from mytp_core import access
from mytp_core.contracts import utc_text
from patients.models import WorkOrder

from .remote import RecordGone, Refused, StaleVersion

logger = logging.getLogger(__name__)

RESOURCE = access.APPOINTMENT
#: The record's version: fixed (each write is a create).
VERSION = 1
WRITE_NAMES = ('record', 'change', 'cancel', 'confirm', 'decline')


def load(object_id=None):
    """The work order `object_id`, or None (none named, not a UUID, or no such case)."""
    if object_id is None:
        return None
    try:
        pk = uuid.UUID(str(object_id))
    except ValueError:
        return None
    return WorkOrder.objects.filter(pk=pk).first()


def version(work_order):
    """The record's fixed version."""
    return VERSION


def assignee(work_order):
    """The assigned admin user's UUID (text), or None: the `assigned` scope's check."""
    return str(work_order.assignee_uuid) if work_order.assignee_uuid else None


def _item(row):
    return {'appointment_id': str(row.pk), 'work_order_id': str(row.work_order_id),
            'specialist_uuid': str(row.specialist_uuid), 'start': utc_text(row.start),
            'end': utc_text(row.end), 'state': row.state, 'origin': row.origin,
            'specialist_zone': row.specialist_zone, 'doctor_zone': row.doctor_zone,
            'link': row.link or None,
            'recorded_by': str(row.recorded_by_uuid) if row.recorded_by_uuid else None,
            'recorded_at': utc_text(row.recorded_at), 'version': row.version,
            'over_allowance': row.over_allowance}


def build(work_order, appointment=None, appointments=True):
    """Every field of the resource, JSON-ready (the contract's `AppointmentData`).
    `appointments` False (a write's answer) leaves the list null; `appointment` (the new row)
    sets the answer's `appointment_id`."""
    data = {name: None for name in WRITE_NAMES}
    data['appointments'] = None
    data['appointment_id'] = str(appointment.pk) if appointment is not None else None
    if appointments:
        data['appointments'] = [_item(row)
                                for row in appointments_service.staff_appointments(work_order)]
    return data


def _start(text):
    """The aware UTC datetime of the contract's `...Z` text."""
    return datetime.fromisoformat(text.replace('Z', '+00:00')).astimezone(UTC)


def update(object_id, expected_version, changes, *, actor, role, answer):
    """Record, change, cancel, confirm or decline the appointment in `changes` (`{'record': {...}}`,
    `{'change': ...}`, `{'cancel': ...}`, `{'confirm': ...}` or `{'decline': ...}`, already checked by the contract and the role's writable fields) on the work order `object_id` as `actor`
    (`subscriptions.service.admin_actor`) with the token's `role`, in the caller's
    transaction. `answer` is a dict that receives the new `appointment`. Returns the work
    order; RecordGone when it does not exist; StaleVersion when `expected_version` is not 1;
    Refused (409, with a text) when the service refuses (nothing written)."""
    work_order = load(object_id)
    if work_order is None:
        raise RecordGone(object_id)
    if expected_version != VERSION:
        raise StaleVersion(VERSION)
    try:
        if 'record' in changes:
            asked = changes['record']
            row = appointments_service.record(work_order, actor, role, _start(asked['start']),
                                              asked['minutes'], asked.get('link'))
        elif 'change' in changes:
            asked = changes['change']
            start = _start(asked['start']) if asked.get('start') else None
            row = appointments_service.change(
                work_order, actor, role, asked['appointment_id'], asked['expected_version'],
                start, asked.get('minutes'), asked.get('link'))
        elif 'cancel' in changes:
            asked = changes['cancel']
            row = appointments_service.cancel(work_order, actor, role, asked['appointment_id'],
                                              asked['expected_version'])
        elif 'confirm' in changes:
            asked = changes['confirm']
            row = appointments_service.confirm(work_order, actor, role, asked['appointment_id'],
                                               asked['expected_version'])
        else:
            asked = changes['decline']
            row = appointments_service.decline(
                work_order, actor, role, asked['appointment_id'], asked['expected_version'],
                bool(asked.get('automatic')))
    except appointments_service.AppointmentGone:
        raise RecordGone(object_id) from None
    except appointments_service.StaleAppointment as stale:
        raise StaleVersion(stale.current) from None
    except appointments_service.AppointmentRefused as refusal:
        logger.info('work order %s: appointment refused for %s as %s', work_order.pk,
                    actor.uuid, role)
        raise Refused(refusal.message) from None
    answer['appointment'] = row
    return work_order
