"""A patient created in a doctor's account by clinical staff (epic-clinical-ops 11.7; mytp_core
0.47.0, resource `doctor_patient`, area `patients`): the Sysadmin and the Clinical Manager only
(other roles 403). The 13.12 manual orders need this write.

The record is the doctor: its `object_id` is the account's `uid`, the client record the admin site
already holds (AD-5), and its version is fixed at 1 (as the subscription's): each write creates
one patient, and the idempotency key (integration.remote.remote_write) stops a duplicate. There
is no read: the route answers writes only.

`POST /api/v1/remote/doctor-patients`: `{"first_name": ..., "surname": ..., "reference": ...}`,
the contract's `DoctorPatientChanges` (both names, or a reference; trimmed; 150, 150, 100
characters). `update` is a thin adapter (AD-15) over `patients.service.create_patient` as
`admin_actor(<staff uuid>)` with the token's role in the trace; the answer carries the new
patient's UUID and generated code (`patient_id`, `code`) and the names read null. The doctor's
email (`patients.tasks.send_patient_created`) is queued on commit, so a refused or rolled-back
create sends nothing; its argument is the patient's UUID only. An inactive, erased, staff or
unknown doctor is a 404; a write the service refuses is a 400 `invalid_body`. No patient name,
comment or reference is in an answer's data, a log line or a task argument (AD-23)."""
import logging
import uuid
from types import SimpleNamespace

from django.contrib.auth import get_user_model

from accounts.client_sync import is_client
from mytp_core import access
from mytp_core.tasks import enqueue_on_commit
from patients import service
from patients.tasks import send_patient_created

from .remote import InvalidChange, RecordGone, StaleVersion

logger = logging.getLogger(__name__)

RESOURCE = access.DOCTOR_PATIENT
#: The record's version: fixed, as there is nothing to be stale about (each write is a create).
VERSION = 1


def load(object_id=None):
    """The doctor as a record (`pk` the doctor's `uid`, `user`, `patient` None), or None: none
    named (no default record), not a UUID, no such doctor, an erased, deactivated or staff
    account."""
    if object_id is None:
        return None
    try:
        uid = uuid.UUID(str(object_id))
    except ValueError:
        return None
    user = (get_user_model().objects
            .filter(uid=uid, erased_at__isnull=True, is_active=True).first())
    if user is None or not is_client(user):
        return None
    return SimpleNamespace(pk=user.uid, user=user, patient=None)


def version(record):
    """The record's fixed version."""
    return VERSION


def build(record):
    """Every field of the resource, JSON-ready (the contract's `DoctorPatientData`): the new
    patient's UUID and code; the names of the write read null."""
    patient = record.patient
    return {'patient_id': str(patient.pk) if patient is not None else None,
            'code': patient.code if patient is not None else None,
            'first_name': None, 'surname': None, 'reference': None}


def update(object_id, expected_version, changes, *, actor, role):
    """Create a patient of the doctor `object_id` from a remote write's `changes` (already
    checked by the contract and the role's writable fields) as `actor`
    (`subscriptions.service.admin_actor`) with the token's `role`, in the caller's transaction,
    and queue the doctor's email for the commit. Returns the record with its new `patient`;
    RecordGone when the doctor does not exist or is not active; StaleVersion when
    `expected_version` is not 1; InvalidChange when the service refuses (nothing created)."""
    found = load(object_id)
    if found is None:
        raise RecordGone(object_id)
    if expected_version != VERSION:
        raise StaleVersion(VERSION)
    first_name, surname = changes.get('first_name', ''), changes.get('surname', '')
    reference = changes.get('reference', '')
    if not reference and not (first_name and surname):
        # The contract already refuses this; the region does too (400).
        raise InvalidChange('a patient needs both names or a reference')
    try:
        patient = service.create_patient(
            found.user, first_name=first_name, surname=surname, reference=reference,
            actor=actor)
    except service.PatientInvalid:
        logger.info('doctor %s: patient create refused by %s as %s', found.pk, actor.uuid, role)
        raise InvalidChange('a patient needs both names or a reference') from None
    logger.info('doctor %s: patient %s created by %s as %s', found.pk, patient.pk, actor.uuid,
                role)
    enqueue_on_commit(send_patient_created, str(patient.pk))
    found.patient = patient
    return found
