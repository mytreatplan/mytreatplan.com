"""A patient's deletion on the admin site (epic-case-lifecycle 10.7; mytp_core 0.39.0,
resource `patient`, area `patients`): staff mark a patient for deletion in 48 hours; the
region deletes it (patients.service.delete_due, AD-19). Only the Sysadmin and the Clinical
Manager (every patient); other roles get 403.

The record is one of the patient's work orders: its UUID is the `object_id` the admin site
already holds, so no patient id reaches it (the answer's `object_id` is that work order's).
A patient with no work order has no such id, so only its doctor can mark it. The record's
version is the patient's.

`GET /api/v1/remote/patients?id=<work order uuid>` (integration.remote.remote_read, the read
logged first): the patient's `code`, `status` (`active`, `inactive` or `deleting`), `delete`
(whether it is marked) and `due_at` (when it will be deleted, null if not marked); no
patient name or data.

`POST` to the same route (integration.remote.remote_write): `{"delete": true}` for the work
order the request's `object_id` names, at the patient's `expected_version`. `update` is a
thin adapter (AD-15) over `patients.service.mark_for_deletion` as
`admin_actor(<staff uuid>)` with the token's role in the trace. A patient with a live or
pending-payment work order, or a stale version, is answered 409 `stale_version` with the
current version (nothing changed), as the work-order moves are; a patient already marked
answers its current state. No patient name or data in an answer or a log line (AD-23).
"""
import logging
import uuid

from mytp_core import access
from mytp_core.contracts import utc_text
from patients import service
from patients.models import WorkOrder

from .remote import RecordGone, StaleVersion

logger = logging.getLogger(__name__)

RESOURCE = access.PATIENT


def load(object_id=None):
    """The work order `object_id` (the record is keyed by it), or None (none named, not a
    UUID, no such work order or its patient is erased)."""
    if object_id is None:
        return None
    try:
        pk = uuid.UUID(str(object_id))
    except ValueError:
        return None
    return (WorkOrder.objects.filter(pk=pk).select_related('patient')
            .exclude(patient__status='erased').first())


def version(work_order):
    """The patient's version (not the work order's)."""
    return work_order.patient.version


def build(work_order):
    """Every field of the resource, JSON-ready (the contract's `PatientData`)."""
    patient = work_order.patient
    deleting = patient.status == patient.DELETING
    open_row = service.open_deletion(patient) if deleting else None
    return {
        'code': patient.code,
        'status': patient.status,
        'delete': deleting,
        'due_at': utc_text(open_row.due_at) if open_row is not None else None,
    }


def update(object_id, expected_version, changes, *, actor, role):
    """Apply a remote write's `changes` (`{"delete": true}`, already checked by the contract
    and the role's writable fields) to the patient of the work order `object_id` as `actor`
    (`subscriptions.service.admin_actor`) with the token's `role`, in the caller's
    transaction: the one service call, `patients.service.mark_for_deletion`. Returns the work
    order; RecordGone when it does not exist; StaleVersion when the version moved on or the
    patient is blocked (nothing changed)."""
    work_order = load(object_id)
    if work_order is None:
        raise RecordGone(object_id)
    try:
        service.mark_for_deletion(work_order.patient, expected_version, actor, role=role)
    except service.StaleVersion as stale:
        raise StaleVersion(stale.current) from None
    except service.DeletionBlocked:
        logger.info('work order %s: patient deletion refused (live or pending-payment work '
                    'order)', work_order.pk)
        raise StaleVersion(work_order.patient.version) from None
    except service.PatientInvalid:
        raise RecordGone(object_id) from None
    return load(object_id)
