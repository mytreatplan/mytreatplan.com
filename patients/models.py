"""Patients and work orders (epic-ordering 9.1, AD-5, AD-15, AD-21).

`Patient`: one per patient of a doctor, regional (AD-2: the names, reference and comments
are field-encrypted and stay on this site; only the code travels centrally). The code
(`EU-7K3QX9MD`) is generated at random, never derived from the patient's data. It could in principle be
drawn again after its patient is deleted, which is negligible (and invoices keep only the
code). A patient is never deleted on its own here: erasing the doctor hides the patients
(`erased`), and the purge archives them (the archive app) and then deletes them with the
account. `WorkOrder`: one case of a patient, one per patient-service order line
(epic-ordering 9.8); `order_line_id` is the order line that started it (unique: the hooks
are idempotent) and `order_id` its order. A patient has at most one work order in a live
stage (`mytp_core.stages.LIVE_STAGES`), also a partial unique constraint. A
`pending_payment` work order with an `order_id` waits for its bank transfer and blocks the
patient (an application check, `patients.service.blocking_work_order`); one without (a
manual one, opened by clinical ops before it is paid: 9.9, `patients.service.
create_manual_work_order`) never blocks. A manual work order has no `order_line_id` until
its order is paid; while that order waits for a bank transfer it carries the order's
`order_id` (and so blocks, like a 9.8 hold). `IceDeduction` (epic-ordering 9.7): one ICE credit taken by a planning line,
following the planning order through its hooks.

`Patient` and `WorkOrder` are written only by `patients.service`: a change locks the row,
checks the version, raises it by one and stores who made it. `IceDeduction` is written only
by `patients.ice`.
"""
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from accounts.crypto import EncryptedCharField
from mytp_core import stages
from payments.models import ACTOR_TYPES, AppendOnly


class Patient(models.Model):
    # AD-5: crosses sites; the UUID is its global id.
    CROSSES_SITES = True

    ACTIVE, INACTIVE, ERASED, DELETING = 'active', 'inactive', 'erased', 'deleting'
    STATUSES = [(ACTIVE, 'Active'), (INACTIVE, 'Inactive'), (ERASED, 'Erased'),
                (DELETING, 'Deleting')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # PROTECT: nothing deletes a doctor under its patients by accident. The purge
    # (`accounts.erasure.purge_erased`) deletes the work orders and patients explicitly,
    # only after the account's archive object is written and verified (9.12).
    doctor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                               related_name='patients')
    code = models.CharField(max_length=11, unique=True)
    first_name = EncryptedCharField(max_length=150, blank=True)
    surname = EncryptedCharField(max_length=150, blank=True)
    # The doctor's own reference for the patient.
    reference = EncryptedCharField(max_length=100, blank=True)
    comments = EncryptedCharField(max_length=2000, blank=True)
    # The staff's own comment on the patient (epic-clinical-ops 11.6): one editable text,
    # encrypted like `comments` (null until written, so the release before this one can still
    # insert rows), with the admin user who last wrote it and when; no history. A write raises
    # `version` and adds no event.
    admin_comment = EncryptedCharField(max_length=4000, blank=True, null=True)
    admin_comment_by_uuid = models.UUIDField(null=True, blank=True)
    admin_comment_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default=ACTIVE)
    # The portrait (epic-ordering 9.2, patients.portrait): `portrait` is shown, `portrait_pending`
    # is the newest upload waiting for its scan. SET_NULL: the object row is removed by the
    # deletion task; the patient stays.
    portrait = models.ForeignKey('storage.StoredObject', on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name='+')
    portrait_pending = models.ForeignKey('storage.StoredObject', on_delete=models.SET_NULL,
                                         null=True, blank=True, related_name='+')
    version = models.PositiveIntegerField(default=1)
    actor_type = models.CharField(max_length=10, choices=ACTOR_TYPES)
    actor_uuid = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at', 'code']

    def __str__(self):
        return self.code

    @property
    def display_name(self):
        """The name, else the doctor's reference, else '' (never shown for an erased
        patient)."""
        if self.status == self.ERASED:
            return ''
        name = f'{self.first_name} {self.surname}'.strip()
        return name or self.reference


class PatientDeletion(models.Model):
    """The trace of a patient's deletion after 48 hours (epic-case-lifecycle 10.7, AD-19),
    written by `patients.service.mark_for_deletion` and kept after the patient is gone: the
    patient's id and code (no foreign key, so the row outlives the patient), who marked it
    (actor type, UUID and, for staff, the role the token carried), `marked_at`, `due_at`
    (the mark + 48 hours), `previous_status` (what `cancel_deletion` puts back), then
    `cancelled_at` (the doctor cancelled; refused once `archive_started_at` is set) or `deleted_at` and `archive_key` (the job deleted
    the patient after its archive object was verified). A patient has at most one open row
    (neither cancelled nor deleted). No patient name, ever (AD-23)."""

    DELETE_AFTER = timedelta(hours=48)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    patient_id = models.UUIDField(db_index=True)
    code = models.CharField(max_length=11)
    actor_type = models.CharField(max_length=10, choices=ACTOR_TYPES)
    actor_uuid = models.UUIDField(null=True, blank=True)
    actor_role = models.CharField(max_length=40, blank=True, default='')
    marked_at = models.DateTimeField(default=timezone.now)
    due_at = models.DateTimeField(db_index=True)
    previous_status = models.CharField(max_length=10)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    archive_key = models.CharField(max_length=100, blank=True, default='')
    # Set by the deletion job under the patient's lock before it writes the archive: from then
    # on the doctor can no longer cancel (the write-once archive must match what is deleted).
    archive_started_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['marked_at', 'id']
        constraints = [models.UniqueConstraint(
            fields=('patient_id',),
            condition=Q(cancelled_at__isnull=True, deleted_at__isnull=True),
            name='patients_one_open_deletion')]

    def __str__(self):
        return f'Deletion of patient {self.patient_id}'


class WorkOrder(models.Model):
    CROSSES_SITES = True

    STAGE_CHOICES = [(stage, stage.replace('_', ' ').capitalize()) for stage in stages.STAGES]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name='work_orders')
    # The order line that started the case; unique, so a replayed hook adds nothing. None
    # for a manual work order until its order is paid (epic-ordering 9.9: the paid line then
    # adopts it); PostgreSQL allows any number of NULLs under `unique`.
    order_line_id = models.UUIDField(unique=True, null=True, blank=True)
    # The order of that line (epic-ordering 9.8), set on every row an order creates. A
    # `pending_payment` row with it is a bank-transfer work order (it blocks the patient);
    # without it, a manual one (9.9, never blocking). It also finds an order's rows when
    # the order's line ids changed. A plain UUID, no database link.
    order_id = models.UUIDField(null=True, blank=True, db_index=True)
    product_id = models.UUIDField(null=True, blank=True)
    code = models.CharField(max_length=64, blank=True, default='')
    stage = models.CharField(max_length=32, choices=STAGE_CHOICES)
    # The admin user the case was assigned to (the `assign` move, epic-case-lifecycle 10.1);
    # a plain UUID, no database link. None until assigned.
    assignee_uuid = models.UUIDField(null=True, blank=True)
    # A proposed assignee held for the 24 h confirmation (epic-case-lifecycle 10.10): set
    # only in `pending_assignment`, cleared by every firm `assign`. No stage, no history.
    proposed_assignee_uuid = models.UUIDField(null=True, blank=True)
    proposed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    proposed_by_uuid = models.UUIDField(null=True, blank=True)
    proposed_by_role = models.CharField(max_length=40, blank=True, default='', db_default='')
    # How and when the case got its assignee (epic-clinical-ops 11.1): `direct` (the `assign`
    # move), `confirmed` (staff confirmed the proposal), `automatic` (the 24 h job) or
    # `reassigned`; '' on a row from before 11.1. Set by the move service in the same
    # transaction as the assignee.
    assignment_method = models.CharField(max_length=16, blank=True, default='', db_default='')
    assigned_at = models.DateTimeField(null=True, blank=True)
    # The two staff notes (11.1): one editable text each, encrypted like `Patient.comments`
    # (null until written, so the release before this one can still insert rows), with the
    # admin user who last wrote it and when; no history. A write raises `version` and adds
    # no stage change, history row or event.
    comment = EncryptedCharField(max_length=4000, blank=True, null=True)
    comment_by_uuid = models.UUIDField(null=True, blank=True)
    comment_at = models.DateTimeField(null=True, blank=True)
    planning_notes = EncryptedCharField(max_length=4000, blank=True, null=True)
    planning_notes_by_uuid = models.UUIDField(null=True, blank=True)
    planning_notes_at = models.DateTimeField(null=True, blank=True)
    # The call allowance (epic-appointments 12.3), recorded once when the order is paid: the
    # calls and the minutes per call from the product plus the subscription's call extras that
    # day (both None for a product without calls, or a row not paid yet), and whether the
    # doctor was on Premium then (it lifts the length cap of a recorded call to 60 minutes).
    # Nothing changes them afterwards.
    calls = models.PositiveIntegerField(null=True, blank=True)
    call_minutes = models.PositiveIntegerField(null=True, blank=True)
    call_premium = models.BooleanField(default=False)
    # When the allowance was recorded (the hook or the backfill), also when it recorded no
    # calls: None means "not recorded yet", so a recorded row is never rewritten.
    call_allowance_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    actor_type = models.CharField(max_length=10, choices=ACTOR_TYPES)
    actor_uuid = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['created_at', 'id']
        constraints = [models.UniqueConstraint(
            fields=('patient',), condition=Q(stage__in=sorted(stages.LIVE_STAGES)),
            name='patients_one_live_work_order')]


class StageChangeQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise AppendOnly('the stage changes are append-only')

    def delete(self):
        raise AppendOnly('the stage changes are append-only')


class StageChange(models.Model):
    """One stage change of a work order (epic-case-lifecycle 10.1), append-only: written
    with the change, by `patients.service` (creation included: `from_stage` is empty).
    `move` names the move (`mytp_core.moves`) and stays empty for a change that is not a
    named move (payment, cancel, ICE close, creation). `version` is the work order's
    version after the change. No patient data."""

    id = models.BigAutoField(primary_key=True)
    # CASCADE: the history goes with its work order (the erasure purge deletes the work
    # orders; nothing else ever deletes one).
    work_order = models.ForeignKey(WorkOrder, on_delete=models.CASCADE,
                                   related_name='stage_changes')
    move = models.CharField(max_length=40, blank=True, default='')
    from_stage = models.CharField(max_length=32, blank=True, default='')
    to_stage = models.CharField(max_length=32)
    version = models.PositiveIntegerField()
    actor_type = models.CharField(max_length=10, choices=ACTOR_TYPES)
    actor_uuid = models.UUIDField(null=True, blank=True)
    at = models.DateTimeField(default=timezone.now)

    objects = StageChangeQuerySet.as_manager()

    class Meta:
        ordering = ['at', 'id']

    def __str__(self):
        return f'{self.from_stage or "-"} -> {self.to_stage}'

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise AppendOnly('the stage changes are append-only')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AppendOnly('the stage changes are append-only')


class IceDeduction(models.Model):
    """One ICE credit taken by a planning line (epic-ordering 9.7; user decisions
    2026-11-25). It follows the planning order through the `payments.hooks` receivers of
    `patients.ice`, as a voucher redemption does: `reserved` when the order is created,
    `consumed` when it is paid, `released` when it is cancelled or expires before payment.
    A released row stays as history and never counts as a use; a consumed one is never
    released (a refunded planning order keeps it: the ICE is not offered again).

    `ice_line_id` is the paid ICE order line whose `net` is the credit; `order_id` and
    `order_line_id` the planning order and line that take it (`order_line_id` is the line's
    id when the deduction was reserved or consumed: re-choosing the fiscal entity re-creates
    the lines). All plain UUIDs, with no database link (the doctor's account may go). The
    database allows one live (reserved or consumed) deduction per ICE line, so two orders
    racing for one ICE fail as `payments.service.HookFailed`. `amount` is the credit the
    planning line took (its `ice`, at most the ICE line's net). No patient name is kept."""

    CROSSES_SITES = True

    RESERVED, CONSUMED, RELEASED = 'reserved', 'consumed', 'released'
    STATES = [(RESERVED, 'Reserved'), (CONSUMED, 'Consumed'), (RELEASED, 'Released')]
    LIVE_STATES = (RESERVED, CONSUMED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ice_line_id = models.UUIDField()
    order_id = models.UUIDField()
    order_line_id = models.UUIDField()
    doctor_uid = models.UUIDField()
    patient_code = models.CharField(max_length=32)
    state = models.CharField(max_length=10, choices=STATES)
    amount = models.DecimalField(max_digits=17, decimal_places=2)
    currency = models.CharField(max_length=3)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['created_at', 'id']
        indexes = [models.Index(fields=['order_id'], name='ice_deduction_order')]
        constraints = [
            models.UniqueConstraint(fields=['order_line_id'], name='ice_deduction_one_per_line'),
            models.UniqueConstraint(
                fields=['ice_line_id'], condition=Q(state__in=['reserved', 'consumed']),
                name='ice_deduction_live_once'),
            models.CheckConstraint(condition=Q(state__in=['reserved', 'consumed', 'released']),
                                   name='ice_deduction_state'),
        ]

    def __str__(self):
        return f'ICE deduction {self.pk} ({self.state})'
