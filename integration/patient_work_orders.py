"""A manual work order created for a patient by clinical staff (epic-clinical-ops 11.8; mytp_core
0.48.0, resource `patient_work_order`, area `work_orders`): the Sysadmin and the Clinical Manager
only (other roles 403). The 13.12 manual orders build on it.

The record is the patient: its `object_id` is the patient's own UUID (as the `patient`
resource), and its version is fixed at 1 (as the subscription's): each write creates one work
order, and the idempotency key (integration.remote.remote_write) stops a duplicate. There is no
read: the route answers writes only.

`POST /api/v1/remote/patient-work-orders`: `{"product_id": <catalogue product UUID>}`, the
contract's `PatientWorkOrderChanges`. `update` is a thin adapter (AD-15) over
`patients.service.create_manual_work_order` as `admin_actor(<staff uuid>)` with the token's role
in the trace. Before it creates anything the region checks, in this order:

- the patient is `active`, and its doctor is an active, not erased client account: else
  `Refused` (409 `refused`, the text is shown to the staff member);
- the product is a case product (`patients.service.MANUAL_CATEGORIES`) that is active and
  within its validity dates today: else `InvalidChange` (400: the admin site only offers such
  products, so this is a forged or stale id);
- the doctor could buy it (`cart.service.check_product_buyable`: the product among the doctor's
  subscription offers, the VirtuaOrtho variant, retainers only after a finished treatment): else
  `Refused` with the cart's reason, so the doctor never gets a row they cannot buy.

The answer carries the new work order's UUID and code (`work_order_id`, `code`; `product_id`
reads null). The doctor's message (`notifications.service.case_message`, kind
`case_pending_payment`) is written in the same transaction and its send queued for the commit,
so a refused or rolled-back create sends nothing. No price, order or cart line is made here.
No patient name is in an answer's data, a log line or a task argument (AD-23)."""
import logging
import uuid
from types import SimpleNamespace

from accounts.client_sync import is_client
from cart import service as cart
from catalogue import resolver
from notifications import service as notifications
from notifications.models import Message
from patients import service
from patients.models import Patient

from .remote import InvalidChange, RecordGone, Refused, StaleVersion

logger = logging.getLogger(__name__)

RESOURCE = 'patient_work_order'
#: The record's version: fixed, as there is nothing to be stale about (each write is a create).
VERSION = 1

#: The texts of a refusal, shown to the staff member (fixed, no patient data).
PATIENT_NOT_ACTIVE = 'The patient is not active, so no work order can be opened for them.'
DOCTOR_NOT_ACTIVE = "The doctor's account is not active, so no work order can be opened."
NOT_OFFERED = ('This product is not among the services the doctor\'s subscription offers, so '
               'the doctor could not buy it.')
NOT_FINISHED = 'Retainers are only for a patient whose treatment is finished.'
NOT_BUYABLE = 'The doctor could not buy this product.'
REFUSALS = {cart.NOT_OFFERED: NOT_OFFERED, cart.NOT_FINISHED: NOT_FINISHED}


def load(object_id=None):
    """The patient as a record (`pk` the patient's UUID, `patient`, `work_order` None), or
    None: none named (no default record), not a UUID, no such patient or an erased one."""
    if object_id is None:
        return None
    try:
        pk = uuid.UUID(str(object_id))
    except ValueError:
        return None
    patient = (Patient.objects.select_related('doctor').filter(pk=pk)
               .exclude(status=Patient.ERASED).first())
    if patient is None:
        return None
    return SimpleNamespace(pk=patient.pk, patient=patient, work_order=None)


def version(record):
    """The record's fixed version."""
    return VERSION


def build(record):
    """Every field of the resource, JSON-ready (the contract's `PatientWorkOrderData`): the
    new work order's UUID and code; the product of the write reads null."""
    work_order = record.work_order
    return {'work_order_id': str(work_order.pk) if work_order is not None else None,
            'code': work_order.code if work_order is not None else None,
            'product_id': None}


def _doctor_active(doctor):
    return (doctor is not None and doctor.is_active and doctor.erased_at is None
            and is_client(doctor))


def update(object_id, expected_version, changes, *, actor, role):
    """Create a manual work order for the patient `object_id` and the product in `changes`
    (already checked by the contract and the role's writable fields) as `actor`
    (`subscriptions.service.admin_actor`) with the token's `role`, in the caller's transaction,
    and queue the doctor's message for the commit. Returns the record with its new
    `work_order`; RecordGone when the patient does not exist; StaleVersion when
    `expected_version` is not 1; Refused when the patient or the doctor is not active or the
    doctor could not buy the product; InvalidChange when the product is not an active case
    product of this region (nothing created)."""
    found = load(object_id)
    if found is None:
        raise RecordGone(object_id)
    if expected_version != VERSION:
        raise StaleVersion(VERSION)
    patient = found.patient
    doctor = patient.doctor
    if patient.status != Patient.ACTIVE:
        logger.info('patient %s: work order refused for %s as %s: not active', found.pk,
                    actor.uuid, role)
        raise Refused(PATIENT_NOT_ACTIVE)
    if not _doctor_active(doctor):
        logger.info('patient %s: work order refused for %s as %s: doctor not active', found.pk,
                    actor.uuid, role)
        raise Refused(DOCTOR_NOT_ACTIVE)
    product = resolver.product(changes['product_id'])
    if (product is None or product.category not in service.MANUAL_CATEGORIES
            or not product.active or not product.offered_on(resolver.today())):
        logger.info('patient %s: work order refused for %s as %s: not a case product',
                    found.pk, actor.uuid, role)
        raise InvalidChange('not an active product a case is made of')
    try:
        cart.check_product_buyable(doctor, patient, product)
    except cart.CartRefused as refusal:
        logger.info('patient %s: work order refused for %s as %s: %s', found.pk, actor.uuid,
                    role, refusal.code)
        raise Refused(REFUSALS.get(refusal.code, NOT_BUYABLE)) from None
    try:
        work_order = service.create_manual_work_order(
            doctor, patient.code, product.pk, actor=actor)
    except service.WorkOrderRefused:
        # The patient was deactivated between the check and the row lock.
        raise Refused(PATIENT_NOT_ACTIVE) from None
    logger.info('patient %s: work order %s created by %s as %s', found.pk, work_order.pk,
                actor.uuid, role)
    notifications.case_message(work_order, Message.PENDING_PAYMENT)
    found.work_order = work_order
    return found
