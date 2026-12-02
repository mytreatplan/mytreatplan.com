"""The email task of a patient created for a doctor by staff (epic-clinical-ops 11.7): one try,
once per patient (`run_once`). The argument is the patient's UUID only (no name in a task
argument, AD-23); a failure is logged by UUID and exception type, nothing is marked sent, and
staff can run it again by hand. No automatic retry."""
import logging
import uuid

from django.tasks import task

from mytp_core.tasks import run_once

from . import emails
from .models import Patient

logger = logging.getLogger(__name__)

PATIENT_CREATED_EFFECT = 'patient_created_by_staff'


@task
def send_patient_created(patient_id):
    """Send the doctor the email of the patient `patient_id` created by the clinical team, once.
    True when sent now, False when sent before or not due (the patient is gone, erased or in
    deletion), None on a failure."""
    try:
        patient = (Patient.objects.select_related('doctor')
                   .filter(pk=uuid.UUID(str(patient_id))).first())
        if patient is None or patient.status in (Patient.ERASED, Patient.DELETING):
            return False
        return run_once(PATIENT_CREATED_EFFECT, patient.pk,
                        lambda: emails.build_patient_created(patient).send())
    except Exception as failure:  # noqa: BLE001 - logged by UUID; no mark was kept
        logger.error('patient created email not sent: patient %s (%s)', patient_id,
                     type(failure).__name__)
        return None
