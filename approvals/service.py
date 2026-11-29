"""The doctor's approval of a case (epic-case-lifecycle 10.8, L7, L3).

A case may be approved when the patient's live work order is in `pending_approval` and its
product is one of `APPROVABLE_CATEGORIES` (the user's decision, 2026-11-29: an in-house
TPS, a VirtuaOrtho One or a DigitalTwin; a third-party TPS, Spark and every other category
have no approval path). `approve` checks both again under the locks, because
`patients.service.apply_move` does not check the category, then applies the doctor's move
`approve` through it: the stage change to the final `approved` with its history row and
`work_order.stage_changed` event. Nothing is sent to anyone. `approved` is not a live
stage, so the case ends; an approved VirtuaOrtho case unlocks retainers
(`patients.service.has_finished_treatment`), an approved in-house TPS does not.

Nothing here logs a patient's name (AD-23).
"""
from django.contrib.auth import get_user_model
from django.db import transaction

from accounts.client_sync import is_client
from catalogue.models import Product
from mytp_core import stages
from patients import service as patients_service
from patients.models import Patient, WorkOrder
from payments.service import doctor_actor

MOVE = 'approve'
APPROVABLE_CATEGORIES = (Product.TPS_IN_HOUSE, Product.VIRTUAORTHO_ONE,
                         Product.VIRTUAORTHO_DIGITALTWIN)


class NotFound(Exception):
    """Not the doctor's own patient (another doctor's, erased or unknown): the view
    answers 404."""


class NotApprovable(Exception):
    """The patient's case is not waiting for this doctor's approval (no live case, another
    stage, or a category without an approval path): nothing changed."""


def _may_approve(work_order):
    return (work_order is not None and work_order.stage == stages.PENDING_APPROVAL
            and patients_service.product_category(work_order) in APPROVABLE_CATEGORIES)


def approvable(patient):
    """The patient's live work order when the doctor may approve it, else None."""
    work_order = patients_service.live_work_order(patient)
    return work_order if _may_approve(work_order) else None


def own_patient(doctor, code):
    """The doctor's patient `code` (active or inactive, not erased). Raises NotFound."""
    if not is_client(doctor) or doctor.is_erased:
        raise NotFound
    patient = (Patient.objects.filter(doctor_id=doctor.pk, code=code)
               .exclude(status=Patient.ERASED).first())
    if patient is None:
        raise NotFound
    return patient


def approve(doctor, code, expected_version):
    """The doctor approves their patient `code`'s case: the move `approve` from
    `pending_approval` to `approved`. Returns the moved work order. Raises NotFound (not
    the doctor's patient), NotApprovable (no live case waiting for approval, or a category
    without an approval path) and `patients.service.StaleVersion` / `MoveRefused`, with
    nothing changed. Locks the doctor, the patient and the live work order, in that
    order (as records.service does)."""
    if not is_client(doctor) or doctor.is_erased:
        raise NotFound
    with transaction.atomic():
        get_user_model().objects.select_for_update().filter(pk=doctor.pk).first()
        patient = (Patient.objects.select_for_update()
                   .filter(doctor_id=doctor.pk, code=code)
                   .exclude(status=Patient.ERASED).first())
        if patient is None:
            raise NotFound
        work_order = (WorkOrder.objects.select_for_update()
                      .filter(patient_id=patient.pk,
                              stage__in=sorted(stages.LIVE_STAGES)).first())
        if not _may_approve(work_order):
            raise NotApprovable
        return patients_service.apply_move(work_order, MOVE, expected_version,
                                           doctor_actor(doctor))
