"""Patients on the admin site (epic-case-lifecycle 10.7, widened by epic-clinical-ops 11.6;
mytp_core 0.46.0, resource `patient`, area `patients`): the admin site lists the region's
patients, opens a patient's file and changes it. Nothing of a patient is stored there (AD-23).

The record is the patient's own UUID (`Patient.pk`, a global id that is not personal data;
decision, user, 2026-12-02). One of the patient's work-order UUIDs (the 10.7 key) still names
the patient on a read or a write; the answer's `object_id` is then the id asked for. The
record's version is the patient's.

`POST /api/v1/remote/patients/search` (integration.remote.remote_list, the query in the signed
body: a search term never travels in a URL): the patients that match the closed
`mytp_core.contracts.PatientQuery` (`q`: a code prefix, or the words of the name without
accents or case, compared here in the region because the names are encrypted; `status`,
default `active`; `page`, 50 per page; erased patients never), newest first, each logged in the
access log. The answer is paged (`page`, `pages`, `total`) and carries the code, status, mark,
due time and names only. The Sysadmin and the Clinical Manager get every patient, a Clinical
User only the patients with a live work order assigned to them.

`GET /api/v1/remote/patients?id=<patient uuid or work order uuid>` (integration.remote.
remote_read, the read logged first): the file. `code`, `status`, `delete` (marked for
deletion) and `due_at`; the names; the doctor's comment (read only); the admin comment with who
wrote it and when; and the work orders (id, code, product category, stage, assignee, `live`).
No reference and no financial data. A Clinical User reads a patient only when they are
assigned a live work order of it.

`POST` to the same route (integration.remote.remote_write): exactly one of `{"delete": true}`
(the mark for deletion in 48 hours, Sysadmin and Clinical Manager), `{"admin_comment": text}`
(all three roles) and `{"active": true|false}` (Sysadmin and Clinical Manager) for the record
the request's `object_id` names, at the patient's `expected_version`. `update` is a thin
adapter (AD-15) over `patients.service` (`mark_for_deletion`, `update_admin_comment`,
`set_active`) as `admin_actor(<staff uuid>)` with the token's role in the trace. A patient with
a live or pending-payment work order, or an open order, a stale version, or a patient the
change does not suit now (one marked for deletion) is answered 409 `stale_version` with the
current version (nothing changed), as the work-order moves are. No patient name in a log line
(AD-23).
"""
import logging
import uuid

from mytp_core import access, stages
from mytp_core.contracts import patient_query, utc_text
from patients import service
from patients.models import Patient, WorkOrder

from .remote import Paged, RecordGone, StaleVersion

logger = logging.getLogger(__name__)

RESOURCE = access.PATIENT

#: The fields only a single read sends (the list leaves them out, and its access log too).
SINGLE_READ_ONLY = frozenset({
    'doctor_comment', 'admin_comment', 'admin_comment_by', 'admin_comment_at', 'work_orders',
    'active'})


class Record:
    """A patient as the record `pk` names it: the patient's own UUID, or the UUID of one of its
    work orders (the 10.7 key). `integration.remote` logs and answers with `pk`."""

    def __init__(self, patient, pk):
        self.patient = patient
        self.pk = pk


def parse_query(body):
    """The `PatientQuery` of the request's signed body; ValueError when it is not valid
    (`integration.remote.remote_list` answers 400)."""
    return patient_query(body)


def load(object_id=None):
    """The record `object_id` names (a patient's UUID, or one of its work orders'), or None
    (none named, not a UUID, unknown, or the patient is erased)."""
    if object_id is None:
        return None
    try:
        pk = uuid.UUID(str(object_id))
    except ValueError:
        return None
    patient = Patient.objects.filter(pk=pk).exclude(status=Patient.ERASED).first()
    if patient is not None:
        return Record(patient, patient.pk)
    work_order = (WorkOrder.objects.filter(pk=pk).select_related('patient')
                  .exclude(patient__status=Patient.ERASED).first())
    return Record(work_order.patient, work_order.pk) if work_order is not None else None


def version(record):
    """The patient's version."""
    return record.patient.version


def assignee_of(admin_uuid):
    """The `assignee` function for the ``assigned`` scope (a Clinical User): the admin user's
    UUID when the patient has a live work order assigned to them, else None."""
    def assignee(record):
        return (str(admin_uuid) if service.has_live_work_order_assigned_to(
            record.patient, admin_uuid) else None)
    return assignee


def load_all(limit, home_regions=None, query=None, assignee=None):
    """A page of the region's patients for the list: `query` the parsed `PatientQuery`,
    `assignee` the admin user's UUID the list is limited to (a Clinical User), or None for
    every patient. `limit` is the most records a list answer may carry (a page is smaller)."""
    patients, total, pages = service.search(query or patient_query(b''), assignee=assignee)
    return Paged([Record(patient, patient.pk) for patient in patients][:limit], total,
                 (query.page if query else 1), pages)


def _text(value):
    return str(value) if value else None


def _time(value):
    return utc_text(value) if value is not None else None


def _work_orders(patient):
    live = set(stages.LIVE_STAGES)
    return [{
        'id': str(work_order.pk), 'code': work_order.code,
        'product_category': service.product_category(work_order), 'stage': work_order.stage,
        'assignee': _text(work_order.assignee_uuid), 'live': work_order.stage in live,
    } for work_order in WorkOrder.objects.filter(patient_id=patient.pk).order_by(
        '-created_at', '-id')]


def build(record):
    """Every field of the resource, JSON-ready (the contract's `PatientData`)."""
    patient = record.patient
    deleting = patient.status == patient.DELETING
    open_row = service.open_deletion(patient) if deleting else None
    return {
        'code': patient.code,
        'status': patient.status,
        'delete': deleting,
        'due_at': _time(open_row.due_at) if open_row is not None else None,
        'first_name': patient.first_name,
        'surname': patient.surname,
        'doctor_comment': patient.comments or '',
        'admin_comment': patient.admin_comment or '',
        'admin_comment_by': _text(patient.admin_comment_by_uuid),
        'admin_comment_at': _time(patient.admin_comment_at),
        'work_orders': _work_orders(patient),
        # A write name only (mytp_core.access): always null, as `case_stl` does for its writes.
        'active': None,
    }


def build_row(record):
    """A list row: the code, status, mark, due time and names (a query per patient less than
    `build`; the list leaves out the fields in `SINGLE_READ_ONLY`)."""
    patient = record.patient
    deleting = patient.status == patient.DELETING
    open_row = service.open_deletion(patient) if deleting else None
    return {
        'code': patient.code,
        'status': patient.status,
        'delete': deleting,
        'due_at': _time(open_row.due_at) if open_row is not None else None,
        'first_name': patient.first_name,
        'surname': patient.surname,
    }


def update(object_id, expected_version, changes, *, actor, role=''):
    """Apply a remote write's `changes` (exactly one of `{"delete": true}`, `{"admin_comment":
    text}` and `{"active": bool}`, already checked by the contract and the role's writable
    fields) to the patient `object_id` names as `actor` (`payments.service.admin_actor`) with
    the token's `role`, in the caller's transaction: the one service call. Returns the record;
    RecordGone when it does not exist; StaleVersion when the version moved on or the change
    is refused (nothing changed)."""
    record = load(object_id)
    if record is None:
        raise RecordGone(object_id)
    patient = record.patient
    try:
        if changes.get('delete'):
            service.mark_for_deletion(patient, expected_version, actor, role=role)
        elif changes.get('admin_comment') is not None:
            service.update_admin_comment(patient, changes['admin_comment'],
                                         expected_version, actor)
        else:
            service.set_active(patient, changes['active'], expected_version, actor)
    except service.StaleVersion as stale:
        raise StaleVersion(stale.current) from None
    except service.DeletionBlocked:
        logger.info('patient %s: deletion refused (live or pending-payment work order, or an '
                    'open order)', patient.pk)
        raise StaleVersion(patient.version) from None
    except service.PatientInvalid:
        patient.refresh_from_db()
        if patient.status == Patient.ERASED:
            raise RecordGone(object_id) from None
        # Marked for deletion: still at the version, the change does not suit it now.
        logger.info('patient %s: change refused (marked for deletion)', patient.pk)
        raise StaleVersion(patient.version) from None
    return load(object_id)
