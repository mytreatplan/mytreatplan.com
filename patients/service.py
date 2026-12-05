"""The one place that writes patients and work orders (epic-ordering 9.1, AD-15, AD-21).

- `create_patient`: a patient with a generated code (region prefix, `-`, 8 random Crockford
  base32 characters from `secrets`; drawn again on a collision, never derived from the
  patient's data).
- `move_work_order`: a stage change, checked by the core's `mytp_core.stages` table, under
  the row lock and the version. The one-live-work-order rule is also a partial unique
  constraint; here it surfaces as `LiveWorkOrderExists`.
- `blocking_work_order`: what keeps a patient from a new service (epic-ordering 9.8): a
  live work order, or a bank-transfer work order (`pending_payment` with an `order_id`) of
  another order. A manual pending-payment work order (no order, 9.9) never blocks.
- `create_manual_work_order` (epic-ordering 9.9): the seam clinical ops call (later, over
  their remote write; today only tests and the fixture `patients.tests.conftest.
  manual_work_order`) to open a case for one of a doctor's patients before it is paid: a
  `pending_payment` row with the product and no order or line. It never blocks the patient;
  the doctor sees it on the home page and adds it to the cart (`cart.service.
  add_work_order`, priced at their tier then), and the order line carries its id.
  `manual_work_orders` lists a doctor's.
- The order hooks (epic-ordering 9.8), one work order per order line that carries a
  patient code, each idempotent per line:
  `hold_work_orders_for_transfer` (`transfer_approved`: created in `pending_payment`; a
  line paying for a manual work order gives that row the order's `order_id` instead, so
  it blocks the patient like a hold),
  `create_work_orders_for_order` (`paid`: the line's `pending_payment` row moves to
  `pending_assignment`, the line's manual row being adopted (its `order_line_id` and
  `order_id` set, never a second row), else one is created there; a live ICE of the
  patient of a line that is not an ICE is `closed` first) and
  `cancel_work_orders_for_order` (`cancelled`, `expired`: the order's `pending_payment`
  rows are `cancelled`, except a manual one, which only loses the order's `order_id` and
  waits again). A failure rolls the order's transition back
  (`payments.service.HookFailed`).
- `update_comments` and `set_active` (epic-case-lifecycle 10.4): the patient file's comments
  (at most 2000 characters) and active/inactive control, each under the row lock and the
  version (`StaleVersion`), storing the actor. Inactive keeps the patient listed and any
  live case going; only new orders are refused.
- `current_work_orders`: the current case (live, else latest) of many patients in one query,
  for the patient list's stage column.
- `names_for_invoice`: the invoice PDF's name lookup (invoices.patients).
- Deleting a patient after 48 hours (epic-case-lifecycle 10.7, AD-19): `mark_for_deletion`
  (the doctor, or staff over the remote `patient` write; refused with `DeletionBlocked`
  while the patient has a live or pending-payment work order; the patient becomes
  `deleting`, a `PatientDeletion` row is the trace, the cart items go), `cancel_deletion`
  (the doctor only, until the job has archived the patient) and `delete_due` (the hourly
  `delete_marked_patients` job: archive and verify, then in one transaction queue the file
  deletions, record `work_order.deleted` for each work order and delete the work orders
  and the patient). A `deleting` patient takes nothing new.

- Assignment (epic-case-lifecycle 10.10): `propose_assignee` (a proposed assignee on a case
  pending assignment, no stage change), `confirm_assignee` (firm it now) and `confirm_due`
  (the every-15-minutes job: firm a proposal 24 hours old as the system). Every firm
  `assign` clears the proposal and the receivers send the doctor `case_assigned`.
  `apply_move` also takes `reassign` (a new assignee, the same stage).

Every create and stage change records a `work_order.created` or `work_order.stage_changed`
event in the outbox (mytp-core 0.35.0), in the same transaction: the work order's id,
stage, product category and time, never the patient's name or code.

No patient name or comment is logged here.
"""
import logging
import secrets
import unicodedata
import uuid
from datetime import timedelta
from types import SimpleNamespace

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from catalogue import resolver
from catalogue.models import Product
from integration import outbox
from mytp_core import moves as core_moves
from mytp_core import stages
from mytp_core.contracts import (PATIENT_PAGE_SIZE, WORK_ORDER_CREATED, WORK_ORDER_DELETED,
                                 WORK_ORDER_STAGE_CHANGED)
from mytp_core.stages import InvalidStageTransition  # noqa: F401  (re-exported)
from subscriptions import service as subscriptions_service
from subscriptions.service import SYSTEM_ACTOR, Actor

from . import moves as move_receivers
from .models import Patient, PatientDeletion, StageChange, WorkOrder

logger = logging.getLogger(__name__)

# Crockford base32: no I, L, O, U.
CROCKFORD = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
CODE_LENGTH = 8
_CODE_TRIES = 10
ACTOR_TYPES = ('doctor', 'admin', 'system')


class PatientError(Exception):
    """Base of the refusals below: nothing was changed."""


class PatientInvalid(PatientError):
    """A patient needs a first name, a surname or a reference."""


class InvalidActor(PatientError):
    """Not an actor: a doctor or an admin user has a UUID, the system has none."""


class StaleVersion(PatientError):
    """The row changed since the caller read it."""

    def __init__(self, current):
        super().__init__(f'the row is at version {current}')
        self.current = current


class MoveRefused(PatientError):
    """A named move the stage, the actor or the arguments do not allow (a doctor move by
    an admin, a staff move by a doctor, another doctor's patient, a missing or
    unneeded assignee): nothing was changed."""


class LiveWorkOrderExists(PatientError):
    """The patient already has a work order in a live stage."""


class RetakeRefused(PatientError):
    """The work of a cancelled or expired order cannot be taken back (epic-sales-finance
    13.2): `reason` is ``patient_gone`` (a patient of it is deleted or no longer the
    buyer's) or ``patient_busy`` (a patient has a blocking work order of another order).
    Nothing was changed. Carries no patient name or code."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class DeletionBlocked(PatientError):
    """The patient has a work order in a live stage or in `pending_payment`: it cannot be
    deleted (nothing was changed)."""


class OrderInProgress(DeletionBlocked):
    """An open order (in checkout or awaiting payment) has a line for the patient: it cannot
    be deleted yet (nothing was changed)."""


class DeletionNotCancellable(PatientError):
    """The patient is not marked for deletion, or the job has already archived it: nothing
    was changed."""


class WorkOrderRefused(PatientError):
    """A paid order line could not become a work order (no such patient of the doctor), or
    a manual work order was refused (not an active patient of the doctor, or not a product
    a case is made of): nothing was created."""


def _check_actor(actor):
    if not isinstance(actor, Actor) or actor.type not in ACTOR_TYPES:
        raise InvalidActor(f'not an actor: {actor!r}')
    if (actor.type == 'system') != (actor.uuid is None):
        raise InvalidActor('the system has no UUID; a doctor or an admin user has one')


def generate_code():
    """A fresh patient code of this region, e.g. `EU-7K3QX9MD` (not checked for use)."""
    prefix = settings.REGION_PROFILE.patient_code_prefix
    return prefix + '-' + ''.join(secrets.choice(CROCKFORD) for _ in range(CODE_LENGTH))


def create_patient(doctor, *, first_name='', surname='', reference='', comments='', actor):
    """Create a patient of `doctor`; at least one of the first name, surname and reference
    is needed (`PatientInvalid`). Returns the `Patient`."""
    _check_actor(actor)
    first_name, surname = (first_name or '').strip(), (surname or '').strip()
    reference, comments = (reference or '').strip(), (comments or '').strip()
    if not (first_name or surname or reference):
        raise PatientInvalid('a first name, a surname or a reference is needed')
    now = timezone.now()
    for attempt in range(_CODE_TRIES):
        try:
            with transaction.atomic():
                return Patient.objects.create(
                    doctor=doctor, code=generate_code(), first_name=first_name,
                    surname=surname, reference=reference, comments=comments,
                    actor_type=actor.type, actor_uuid=actor.uuid, created_at=now,
                    updated_at=now)
        except IntegrityError:
            # The code is taken: draw again.
            if attempt == _CODE_TRIES - 1:
                raise


COMMENTS_MAX = 2000


def _locked_patient(patient, allow_deleting=False):
    """The locked row of a patient that is not erased and, unless `allow_deleting`, not
    marked for deletion (`PatientInvalid` for an erased, deleting or missing one)."""
    locked = Patient.objects.select_for_update().filter(pk=patient.pk).first()
    if (locked is None or locked.status == Patient.ERASED
            or (locked.status == Patient.DELETING and not allow_deleting)):
        raise PatientInvalid('no such patient')
    return locked


def _write_locked(locked, actor, **fields):
    for name, value in fields.items():
        setattr(locked, name, value)
    locked.version += 1
    locked.actor_type, locked.actor_uuid = actor.type, actor.uuid
    locked.updated_at = timezone.now()
    locked.save()
    return locked


def update_comments(patient, text, expected_version, actor):
    """Replace the patient's comments (at most 2000 characters, `PatientInvalid`), under the
    row lock: `StaleVersion` unless `expected_version` is current. The text is never logged.
    Returns the locked, updated row."""
    _check_actor(actor)
    text = (text or '').strip()
    if len(text) > COMMENTS_MAX:
        raise PatientInvalid('the comments are too long')
    with transaction.atomic():
        locked = _locked_patient(patient)
        if locked.version != expected_version:
            raise StaleVersion(locked.version)
        return _write_locked(locked, actor, comments=text)


ADMIN_COMMENT_MAX = 4000


def update_admin_comment(patient, text, expected_version, actor):
    """Replace the patient's admin comment (epic-clinical-ops 11.6: one text, at most 4000
    characters, `PatientInvalid`; written by an admin user) with who wrote it and when, under
    the row lock: `StaleVersion` unless `expected_version` is current. The version rises;
    there is no event. A patient that is erased or marked for deletion is `PatientInvalid`. The
    text is never logged. Returns the locked, updated row."""
    _check_actor(actor)
    _check_staff(actor)
    text = (text or '').strip()
    if len(text) > ADMIN_COMMENT_MAX:
        raise PatientInvalid('the comment is too long')
    with transaction.atomic():
        locked = _locked_patient(patient)
        if locked.version != expected_version:
            raise StaleVersion(locked.version)
        now = timezone.now()
        locked.admin_comment = text
        locked.admin_comment_by_uuid = actor.uuid
        locked.admin_comment_at = now
        locked.version += 1
        locked.actor_type, locked.actor_uuid = actor.type, actor.uuid
        locked.updated_at = now
        locked.save(update_fields=[
            'admin_comment', 'admin_comment_by_uuid', 'admin_comment_at', 'version',
            'actor_type', 'actor_uuid', 'updated_at'])
        logger.info('patient %s: admin comment written', locked.pk)
        return locked


def set_active(patient, active, expected_version, actor):
    """Make the patient active or inactive (a live case carries on; only new orders are
    refused), under the row lock: `StaleVersion` unless `expected_version` is current.
    Returns the locked, updated row."""
    _check_actor(actor)
    with transaction.atomic():
        locked = _locked_patient(patient)
        if locked.version != expected_version:
            raise StaleVersion(locked.version)
        return _write_locked(
            locked, actor, status=Patient.ACTIVE if active else Patient.INACTIVE)


def deletion_blocker(patient):
    """The work order that keeps `patient` from being deleted, or None (epic-case-lifecycle
    10.7): one in a live stage or in `pending_payment`, with or without an `order_id` (a
    manual one blocks too; `blocking_work_order` is not this check)."""
    return (WorkOrder.objects.filter(patient_id=patient.pk)
            .filter(Q(stage__in=sorted(stages.LIVE_STAGES)) | Q(stage=stages.PENDING_PAYMENT))
            .order_by('created_at', 'id').first())


def open_order_blocker(patient):
    """An open order (`Order.OPEN_STATES`: in checkout or awaiting payment) of the patient's
    doctor with a line that carries the patient's code, or None."""
    from payments.models import Order
    return (Order.objects.filter(user_id=patient.doctor_id, state__in=Order.OPEN_STATES,
                                 lines__patient_code=patient.code).first())


def deletion_block_reason(patient):
    """Why `patient` cannot be marked for deletion: `'case'` (a live or pending-payment work
    order), `'order'` (an open order has a line for it) or '' (nothing blocks)."""
    if deletion_blocker(patient) is not None:
        return 'case'
    return 'order' if open_order_blocker(patient) is not None else ''


def open_deletion(patient):
    """The patient's open `PatientDeletion` (neither cancelled nor deleted), or None."""
    return PatientDeletion.objects.filter(
        patient_id=patient.pk, cancelled_at__isnull=True, deleted_at__isnull=True).first()


def deletion_dues(patients):
    """`{patient id: due_at}` for the `deleting` patients among `patients`, in one query."""
    ids = [p.pk for p in patients if p.status == Patient.DELETING]
    if not ids:
        return {}
    return dict(PatientDeletion.objects.filter(
        patient_id__in=ids, cancelled_at__isnull=True, deleted_at__isnull=True)
        .values_list('patient_id', 'due_at'))


def _owns(patient, actor):
    from django.contrib.auth import get_user_model
    return (actor.type == 'doctor' and get_user_model().objects.filter(
        pk=patient.doctor_id, uid=actor.uuid).exists())


def mark_for_deletion(patient, expected_version, actor, role=''):
    """Mark `patient` for deletion in 48 hours (epic-case-lifecycle 10.7, AD-15, AD-19):
    `actor` its doctor (`PatientInvalid` for another doctor) or an admin user (`role`: the
    role the token carried, kept in the trace); `InvalidActor` for the system. Under the row
    lock: a patient already `deleting` is returned as it is (nothing changes, whatever the
    version); else `StaleVersion` unless `expected_version` is current, and `DeletionBlocked`
    while the patient has a live or pending-payment work order (`deletion_blocker`) and `OrderInProgress` (a `DeletionBlocked`) while an open order has a line for it. Then the
    patient is `deleting` (version + 1, the actor stored), its cart items are removed and a
    `PatientDeletion` row (who, `marked_at`, `due_at` = the mark + 48 hours, the earlier
    status) is written. Returns the locked, updated row."""
    _check_actor(actor)
    if actor.type == 'system':
        raise InvalidActor('the system does not mark a patient for deletion')
    from cart.models import CartItem
    with transaction.atomic():
        locked = _locked_patient(patient, allow_deleting=True)
        if actor.type == 'doctor' and not _owns(locked, actor):
            raise PatientInvalid('no such patient')
        if locked.status == Patient.DELETING:
            return locked
        if locked.version != expected_version:
            raise StaleVersion(locked.version)
        if deletion_blocker(locked) is not None:
            raise DeletionBlocked('the patient has a live or pending-payment work order')
        if open_order_blocker(locked) is not None:
            raise OrderInProgress('the patient has an order in progress')
        now = timezone.now()
        PatientDeletion.objects.create(
            patient_id=locked.pk, code=locked.code, actor_type=actor.type,
            actor_uuid=actor.uuid, actor_role=(role or '')[:40], marked_at=now,
            due_at=now + PatientDeletion.DELETE_AFTER, previous_status=locked.status)
        CartItem.objects.filter(patient_id=locked.pk).delete()
        logger.info('patient %s marked for deletion by %s', locked.pk, actor.type)
        return _write_locked(locked, actor, status=Patient.DELETING)


def cancel_deletion(patient, expected_version, actor):
    """The doctor cancels the mark until the job runs (user decision, 2026-11-30): the
    status goes back to the earlier one (stored on the `PatientDeletion` row, which gets
    `cancelled_at`). `actor` must be the patient's doctor (`InvalidActor` for anyone else:
    staff cannot cancel). `DeletionNotCancellable` when the patient is not `deleting` or the
    job has already written its archive; `StaleVersion` unless `expected_version` is
    current. Returns the locked, updated row."""
    from archive.models import PatientArchive
    _check_actor(actor)
    if actor.type != 'doctor':
        raise InvalidActor('only the patient\'s doctor cancels the deletion')
    with transaction.atomic():
        locked = _locked_patient(patient, allow_deleting=True)
        if not _owns(locked, actor):
            raise PatientInvalid('no such patient')
        if locked.status != Patient.DELETING:
            raise DeletionNotCancellable('the patient is not marked for deletion')
        if locked.version != expected_version:
            raise StaleVersion(locked.version)
        row = (PatientDeletion.objects.select_for_update()
               .filter(patient_id=locked.pk, cancelled_at__isnull=True,
                       deleted_at__isnull=True).first())
        if (row is None or row.archive_started_at is not None
                or PatientArchive.objects.filter(patient_id=locked.pk).exists()):
            raise DeletionNotCancellable('the deletion is already in progress')
        row.cancelled_at = timezone.now()
        row.save(update_fields=['cancelled_at'])
        logger.info('patient %s: deletion cancelled', locked.pk)
        return _write_locked(locked, actor, status=row.previous_status)


def fold(text):
    """Lower-case `text` and drop its accents (NFKD, combining marks removed), the form the
    chooser's search compares in (patient-list.js folds the typed term the same way)."""
    decomposed = unicodedata.normalize('NFKD', text or '')
    return ''.join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def search_text(patient):
    """What the patient chooser searches: the code, first name, surname and reference,
    folded; an erased patient carries the code only (no name ever matches it)."""
    if patient.status == Patient.ERASED:
        return fold(patient.code)
    return fold(' '.join(
        part for part in (patient.code, patient.first_name, patient.surname,
                          patient.reference) if part))


def patients_of(doctor):
    """The doctor's patients, newest first."""
    return Patient.objects.filter(doctor_id=doctor.pk)


def patient_of(doctor, code):
    """The doctor's active patient with `code`, or None (another doctor's, erased or
    unknown)."""
    return patients_of(doctor).filter(code=code, status=Patient.ACTIVE).first()


PAGE_SIZE = PATIENT_PAGE_SIZE
LIST_STATUSES = {'active': [Patient.ACTIVE], 'inactive': [Patient.INACTIVE],
                 'deleting': [Patient.DELETING],
                 'all': [Patient.ACTIVE, Patient.INACTIVE, Patient.DELETING]}


def assigned_to(admin_uuid):
    """The patients with a work order in a live stage assigned to the admin user (a queryset;
    the Clinical User's scope on the admin site, epic-clinical-ops 11.6)."""
    return Patient.objects.filter(pk__in=WorkOrder.objects.filter(
        assignee_uuid=admin_uuid, stage__in=sorted(stages.LIVE_STAGES)).values('patient_id'))


def has_live_work_order_assigned_to(patient, admin_uuid):
    """Whether `patient` has a live work order assigned to the admin user."""
    return WorkOrder.objects.filter(patient_id=patient.pk, assignee_uuid=admin_uuid,
                                    stage__in=sorted(stages.LIVE_STAGES)).exists()


def search(query, assignee=None):
    """A page of patients for the admin site's list (epic-clinical-ops 11.6): `query` a
    `mytp_core.contracts.PatientQuery`, `assignee` an admin user's UUID to keep only the
    patients with a live work order assigned to them (None: every patient); `query.client_uid`
    keeps only the patients of that doctor (0.62.0). Erased patients
    are never listed; `status` picks one state or all three. `q` is a code prefix when it has a
    hyphen, else the name's words, each of which must be in the first name and surname, without
    accents or case: the names are encrypted, so they are compared here, in the region, never in the
    database. Newest first. Returns ``(patients, total, pages)`` for `query.page` (a page
    past the end is empty); nothing is logged.
    """
    patients = Patient.objects.filter(status__in=LIST_STATUSES[query.status])
    if assignee is not None:
        patients = patients.filter(pk__in=assigned_to(assignee).values('pk'))
    if query.client_uid is not None:
        # Epic-clinical-ops 11.9: the patients of one doctor (the client page's section).
        patients = patients.filter(doctor__uid=query.client_uid)
    patients = patients.order_by('-created_at', 'code')
    term = fold(query.q).strip()
    matched = None
    if '-' in term:
        # A term with a hyphen is a patient code prefix (codes look like `EU-7K3QX9MD`): found
        # in the database, no name is decrypted.
        patients = patients.filter(code__istartswith=term)
    elif term:
        # Any other term is name words only: every word in the first name or surname (the
        # names are encrypted, so compared here, in the region).
        words = term.split()
        matched = [patient for patient in patients.iterator()
                   if all(word in fold(f'{patient.first_name} {patient.surname}')
                          for word in words)]
    total = len(matched) if matched is not None else patients.count()
    pages = -(-total // PAGE_SIZE)
    start = (query.page - 1) * PAGE_SIZE
    if matched is not None:
        return matched[start:start + PAGE_SIZE], total, pages
    return list(patients[start:start + PAGE_SIZE]), total, pages


def live_work_order(patient):
    """The patient's work order in a live stage, or None."""
    return WorkOrder.objects.filter(
        patient_id=patient.pk, stage__in=sorted(stages.LIVE_STAGES)).first()


def current_work_order(patient):
    """The case the patient's file shows: the live work order, else the latest one (by
    creation), or None when there is none."""
    return live_work_order(patient) or WorkOrder.objects.filter(
        patient_id=patient.pk).order_by('-created_at', '-id').first()


def current_work_orders(patients):
    """The current work order (`current_work_order`: the live one, else the latest) of each
    of `patients`, in one query: a dict of patient id to `WorkOrder`; a patient without a
    case is absent."""
    ids = [patient.pk for patient in patients]
    live = set(stages.LIVE_STAGES)
    chosen = {}
    for work_order in WorkOrder.objects.filter(patient_id__in=ids).order_by(
            'created_at', 'id'):
        held = chosen.get(work_order.patient_id)
        # Ascending creation: a later one replaces an earlier, but never a live one.
        if held is None or held.stage not in live:
            chosen[work_order.patient_id] = work_order
    return chosen


def blocking_work_order(patient, exclude_order=None):
    """The work order that keeps `patient` from a new service, or None (epic-ordering 9.8):
    a bank-transfer work order (`pending_payment` with an `order_id`) of an order other than
    `exclude_order` (an `Order` or its id), which always blocks and so comes first; else
    the live work order (a live ICE still lets a planning through: the caller checks it
    with `is_live_ice`). A `pending_payment` row without an order (a manual one,
    9.9) never blocks, and neither do an order's own rows when it is `exclude_order`."""
    pending = WorkOrder.objects.filter(patient_id=patient.pk, stage=stages.PENDING_PAYMENT,
                                       order_id__isnull=False)
    if exclude_order is not None:
        pending = pending.exclude(order_id=getattr(exclude_order, 'pk', exclude_order))
    return pending.order_by('created_at', 'id').first() or live_work_order(patient)


def is_ice_work_order(work_order):
    """Whether `work_order` is an ICE's. False when its product is no longer in the
    catalogue (it may be a TPS, so a second one is refused)."""
    product = resolver.product(work_order.product_id) if work_order.product_id else None
    return product is not None and product.category == Product.ICE


def is_live_ice(work_order):
    """Whether `work_order` is a live ICE work order (the only one a planning may follow)."""
    return (work_order is not None and work_order.stage in stages.LIVE_STAGES
            and is_ice_work_order(work_order))


def may_take_line(blocking, is_ice):
    """Whether a patient whose `blocking_work_order` is `blocking` may take a new service
    line: nothing blocks, or a live ICE blocks and the line is not an ICE (the one ICE rule,
    for the cart and for the order)."""
    return blocking is None or (not is_ice and is_live_ice(blocking))


# The categories whose approved work order is a "finished treatment" (epic-ordering 9.4):
# retainers follow one of them.
FINISHED_CATEGORIES = (Product.VIRTUAORTHO_ONE, Product.VIRTUAORTHO_DIGITALTWIN,
                       Product.SPARK_ON_DEMAND)


def has_finished_treatment(patient):
    """Whether the patient has a work order in stage `approved` whose product is a
    VirtuaOrtho One, a DigitalTwin or a Spark on Demand (a cancelled or closed one does not
    count). A case reaches `approved` when the doctor approves it (the `approve` move,
    epic-case-lifecycle 10.8, the `approvals` app); an approved in-house TPS does not
    count."""
    ids = list(WorkOrder.objects.filter(patient_id=patient.pk, stage=stages.APPROVED)
               .exclude(product_id=None).values_list('product_id', flat=True))
    return bool(ids) and Product.objects.filter(
        pk__in=ids, category__in=FINISHED_CATEGORIES).exists()


def product_category(work_order):
    """The catalogue category of `work_order`'s product, or '' (no product, or a product
    no longer in the catalogue)."""
    product = resolver.product(work_order.product_id) if work_order.product_id else None
    return product.category if product is not None else ''


def event_payload(work_order, at=None):
    """The payload of `work_order.created` and `work_order.stage_changed` (mytp-core 0.43.0):
    id, stage, product category, time, the assignee, the patient's code and the doctor's
    client uid (never a patient name, AD-23). `at` is when the stage was reached: the row's
    `updated_at` unless the caller says otherwise (`sync_work_order`)."""
    patient = (Patient.objects.select_related('doctor')
               .filter(pk=work_order.patient_id).first())
    return {
        'work_order_id': work_order.pk, 'stage': work_order.stage,
        'product_category': product_category(work_order), 'at': at or work_order.updated_at,
        'assignee': work_order.assignee_uuid,
        'patient_code': patient.code if patient is not None else None,
        'client_uid': patient.doctor.uid if patient is not None else None}


def _record_event(event_type, work_order, at=None):
    """The work order's event in the outbox, inside the caller's transaction (see
    `event_payload`; no patient name, mytp-core refuses one)."""
    outbox.record(event_type, work_order.pk, work_order.version,
                  event_payload(work_order, at=at))


def _record_stage_change(work_order, from_stage, move, actor, at):
    """The history row of a stage change (creation: `from_stage` empty)."""
    StageChange.objects.create(
        work_order=work_order, move=move, from_stage=from_stage, to_stage=work_order.stage,
        version=work_order.version, actor_type=actor.type, actor_uuid=actor.uuid, at=at)


def _move_locked(locked, to_stage, actor, move=''):
    """Move the locked row to `to_stage` (checked by the core's table), raise its version,
    write the history row (`move`: the named move, else empty) and record
    `work_order.stage_changed`."""
    stages.check_transition(locked.stage, to_stage, move=move or None)
    from_stage = locked.stage
    if from_stage == stages.PENDING_ASSIGNMENT and to_stage != from_stage:
        # A proposal lives only in pending_assignment (cancel, close, assign, any path).
        _clear_proposal(locked)
    locked.stage = to_stage
    locked.version += 1
    locked.actor_type, locked.actor_uuid = actor.type, actor.uuid
    locked.updated_at = timezone.now()
    try:
        with transaction.atomic():
            locked.save()
    except IntegrityError:
        raise LiveWorkOrderExists('the patient already has a live work order') from None
    _record_stage_change(locked, from_stage, move, actor, locked.updated_at)
    _record_event(WORK_ORDER_STAGE_CHANGED, locked)
    return locked


def move_work_order(work_order, to_stage, expected_version, actor):
    """Move `work_order` to `to_stage` if the core's table allows it
    (`InvalidStageTransition`) and `expected_version` is current (`StaleVersion`), with
    its `work_order.stage_changed` event. Returns the locked, updated row."""
    _check_actor(actor)
    with transaction.atomic():
        locked = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
        if locked.version != expected_version:
            raise StaleVersion(locked.version)
        return _move_locked(locked, to_stage, actor)


def _owns_patient(actor, work_order):
    return Patient.objects.filter(pk=work_order.patient_id, doctor__uid=actor.uuid).exists()


def apply_move(work_order, move, expected_version, actor, assignee=None, *,
               as_staff=False, method=None):
    """Apply the named `move` (`mytp_core.moves`) to `work_order` as `actor`
    (epic-case-lifecycle 10.1, AD-15): under the row lock, `StaleVersion` unless
    `expected_version` is current; `MoveRefused` (nothing changed) when the move is
    unknown, not allowed from the stage, or not for this kind of actor (a staff move needs
    an admin actor, a doctor move a doctor actor who owns the patient), or when `assign` or
    `reassign` has no `assignee` (an admin UUID) or another move has one. Then the stage
    change (`reassign`: the same stage) with its history row and `work_order.stage_changed`
    event, and the receivers registered for the move (`patients.moves`), inside the
    transaction. A firm `assign` clears any proposed assignee (10.10). `as_staff` lets the
    system actor (the confirmation job) make a staff move. A move restricted by category
    (`mytp_core.moves.MOVE_CATEGORIES`, 11.1: `staff_approve` is for `tps_branded` only) is
    `MoveRefused` for another category (11.13: `request_retainers`, assigned to approved, is for
    `retainers` only and takes no assignee). `assign` and `reassign` record `assignment_method`
    (`method`, else `direct` or `reassigned`) and `assigned_at`. Returns the locked,
    updated row."""
    _check_actor(actor)
    with transaction.atomic():
        locked = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
        if locked.version != expected_version:
            raise StaleVersion(locked.version)
        actor_kind = {'admin': core_moves.STAFF, 'doctor': core_moves.DOCTOR}.get(actor.type)
        if as_staff and actor.type == 'system':
            actor_kind = core_moves.STAFF
        try:
            to_stage = core_moves.check_move(move, locked.stage, actor_kind)
        except core_moves.MoveNotAllowed as refused:
            raise MoveRefused(str(refused)) from None
        if not core_moves.category_allows(move, product_category(locked)):
            raise MoveRefused(f'{move} is not allowed for this product category')
        if actor_kind == core_moves.DOCTOR and not _owns_patient(actor, locked):
            raise MoveRefused('the doctor does not own the patient')
        if (move in core_moves.ASSIGNEE_MOVES) != (assignee is not None):
            raise MoveRefused('assign and reassign need an assignee, and no other move '
                              'takes one')
        if assignee is not None:
            try:
                locked.assignee_uuid = uuid.UUID(str(assignee))
            except ValueError:
                raise MoveRefused('the assignee is not a UUID') from None
            locked.assignment_method = method or ('direct' if move == 'assign'
                                                  else 'reassigned')
            locked.assigned_at = timezone.now()
        if move == 'assign':
            _clear_proposal(locked)
        _move_locked(locked, to_stage, actor, move=move)
        move_receivers.fire(move, locked)
        return locked


def sync_work_order(work_order_id):
    """Send the work order's current state again (the command `sync_work_orders`, 11.1): under
    the row lock its version rises and `work_order.stage_changed` carries the current stage
    and the fields of `event_payload`, dated at the work order's last stage change (a note or a
    proposal moves `updated_at` without one); no history row. True when sent, False when no such
    work order. Raises the outbox's errors (the caller's transaction rolls back)."""
    with transaction.atomic():
        locked = WorkOrder.objects.select_for_update().filter(pk=work_order_id).first()
        if locked is None:
            return False
        locked.version += 1
        locked.save(update_fields=['version'])
        reached = (StageChange.objects.filter(work_order_id=locked.pk).order_by('-at', '-id')
                   .values_list('at', flat=True).first())
        _record_event(WORK_ORDER_STAGE_CHANGED, locked, at=reached)
        return True


NOTE_FIELDS = ('comment', 'planning_notes')
NOTE_MAX = 4000


def update_note(work_order, field, text, expected_version, actor):
    """Replace the work order's `comment` or `planning_notes` (epic-clinical-ops 11.1: one
    text each, at most 4000 characters, `PatientInvalid`) with who wrote it and when, under
    the row lock: `StaleVersion` unless `expected_version` is current. The version rises;
    there is no stage change, history row or event. The text is never logged. Returns the
    locked, updated row."""
    _check_actor(actor)
    _check_staff(actor)
    if field not in NOTE_FIELDS:
        raise PatientInvalid('not a note')
    text = (text or '').strip()
    if len(text) > NOTE_MAX:
        raise PatientInvalid('the note is too long')
    with transaction.atomic():
        locked = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
        if locked.version != expected_version:
            raise StaleVersion(locked.version)
        now = timezone.now()
        setattr(locked, field, text)
        setattr(locked, f'{field}_by_uuid', actor.uuid)
        setattr(locked, f'{field}_at', now)
        locked.version += 1
        locked.actor_type, locked.actor_uuid = actor.type, actor.uuid
        locked.updated_at = now
        locked.save(update_fields=[
            field, f'{field}_by_uuid', f'{field}_at', 'version', 'actor_type', 'actor_uuid',
            'updated_at'])
        logger.info('work order %s: %s written', locked.pk, field)
        return locked


def _clear_proposal(locked):
    locked.proposed_assignee_uuid = locked.proposed_at = None
    locked.proposed_by_uuid, locked.proposed_by_role = None, ''


CONFIRM_AFTER = timedelta(hours=24)
CONFIRMED = 'confirmed'


def firm_after(work_order):
    """When the proposal on `work_order` becomes firm by itself (`proposed_at` + 24 h), or
    None without a proposal."""
    if (work_order.stage != stages.PENDING_ASSIGNMENT
            or work_order.proposed_assignee_uuid is None or work_order.proposed_at is None):
        return None
    return work_order.proposed_at + CONFIRM_AFTER


def _check_staff(actor):
    if getattr(actor, 'type', None) != 'admin' or getattr(actor, 'uuid', None) is None:
        raise InvalidActor('the proposal is made by an admin user')


def propose_assignee(work_order, expected_version, assignee, actor, role=''):
    """Staff propose `assignee` (an admin user's UUID) for a case in `pending_assignment`
    (epic-case-lifecycle 10.10): stored on the work order with the time, the proposing
    admin and role, and the version + 1; no stage change, history row or event.
    `StaleVersion` unless `expected_version` is current; `MoveRefused` (nothing changed)
    when the stage is not `pending_assignment`, a proposal is already pending, or
    `assignee` is not a UUID. Returns the locked, updated row."""
    _check_actor(actor)
    _check_staff(actor)
    try:
        proposed = uuid.UUID(str(assignee))
    except ValueError:
        raise MoveRefused('the assignee is not a UUID') from None
    with transaction.atomic():
        locked = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
        if locked.version != expected_version:
            raise StaleVersion(locked.version)
        if locked.stage != stages.PENDING_ASSIGNMENT:
            raise MoveRefused('only a case pending assignment takes a proposal')
        if locked.proposed_assignee_uuid is not None:
            raise MoveRefused('a proposal is already pending')
        now = timezone.now()
        locked.proposed_assignee_uuid, locked.proposed_at = proposed, now
        locked.proposed_by_uuid, locked.proposed_by_role = actor.uuid, (role or '')[:40]
        locked.version += 1
        locked.actor_type, locked.actor_uuid = actor.type, actor.uuid
        locked.updated_at = now
        locked.save(update_fields=[
            'proposed_assignee_uuid', 'proposed_at', 'proposed_by_uuid', 'proposed_by_role',
            'version', 'actor_type', 'actor_uuid', 'updated_at'])
        logger.info('work order %s: assignee proposed', locked.pk)
        return locked


def confirm_assignee(work_order, expected_version, actor):
    """Staff confirm the pending proposal now: the `assign` move to the proposed assignee
    as `actor` (stage `assigned`, proposal cleared, history row, event, the doctor's
    `case_assigned` message). `StaleVersion` unless `expected_version` is current;
    `MoveRefused` when the case has no proposal (or is no longer pending assignment).
    Returns the locked, updated row."""
    _check_actor(actor)
    _check_staff(actor)
    with transaction.atomic():
        locked = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
        if locked.version != expected_version:
            raise StaleVersion(locked.version)
        if locked.proposed_assignee_uuid is None:
            raise MoveRefused('the case has no proposal to confirm')
        return apply_move(locked, 'assign', locked.version, actor,
                          assignee=locked.proposed_assignee_uuid, method='confirmed')


def _confirm_one(work_order_id, now):
    """Firm one due proposal as the system, under the row lock: CONFIRMED, or SKIPPED (the
    case is no longer in `pending_assignment`, the proposal went, or it is not due yet)."""
    with transaction.atomic():
        locked = (WorkOrder.objects.select_for_update(of=('self',))
                  .filter(pk=work_order_id).first())
        if (locked is None or locked.stage != stages.PENDING_ASSIGNMENT
                or locked.proposed_assignee_uuid is None
                or locked.proposed_at is None or locked.proposed_at > now - CONFIRM_AFTER):
            return SKIPPED
        apply_move(locked, 'assign', locked.version, SYSTEM_ACTOR,
                   assignee=locked.proposed_assignee_uuid, as_staff=True, method='automatic')
        return CONFIRMED


def _confirm_one_safely(work_order_id, now):
    """`_confirm_one` with any exception contained to this case: its transaction rolls
    back, it is reported by work order id only (AD-23) and counted FAILED."""
    try:
        return _confirm_one(work_order_id, now)
    except Exception as error:  # noqa: BLE001 - one case never stops the job
        from accounts.login_guard import report_error
        report_error(logger, f'Assignment confirmation error for work order {work_order_id}',
                     'assignment_confirmation.action', 'confirm', error)
        return FAILED


def confirm_due(now=None, *, stats=None):
    """Firm every proposal 24 hours old (the every-15-minutes job `confirm_due_assignments`,
    epic-case-lifecycle 10.10): each on its own as the system, through the `assign` move
    (see `_confirm_one`). A case no longer pending assignment is skipped; a rerun does
    nothing more. Returns the number of cases assigned; `stats`, when given, receives
    `skipped` and `failed`."""
    now = now or timezone.now()
    due = list(WorkOrder.objects.filter(
        stage=stages.PENDING_ASSIGNMENT, proposed_assignee_uuid__isnull=False,
        proposed_at__lte=now - CONFIRM_AFTER).order_by('proposed_at', 'id')
        .values_list('pk', flat=True))
    outcomes = [_confirm_one_safely(pk, now) for pk in due]
    if stats is not None:
        stats['skipped'] = outcomes.count(SKIPPED)
        stats['failed'] = outcomes.count(FAILED)
    return outcomes.count(CONFIRMED)


# The categories a manual work order may carry (epic-ordering 9.9): the services a cart
# item is made of (a planning, an ICE, a VirtuaOrtho service).
MANUAL_CATEGORIES = (Product.TPS_BRANDED, Product.TPS_IN_HOUSE, Product.ICE,
                     Product.VIRTUAORTHO_ONE, Product.VIRTUAORTHO_DIGITALTWIN, Product.ODB,
                     Product.RETAINERS, Product.SPARK_ON_DEMAND)


def create_manual_work_order(doctor, patient_code, product_id, *, actor):
    """Open a manual work order for `doctor`'s active patient `patient_code` (patients are
    named by code across sites, AD-23) and the catalogue product `product_id`, before it
    is paid (epic-ordering 9.9). The seam clinical ops will call (epic-clinical-ops adds
    the remote resource, write and screen; `actor` is then their admin user).

    The row is in `pending_payment` with the product and no order or order line, and its
    `work_order.created` event is recorded. It never blocks the patient's other services;
    no price is stored (the doctor's tier prices it when they add it to the cart). The
    doctor cannot decline it. Returns the `WorkOrder`; `WorkOrderRefused` (nothing
    created) when the code is not one of the doctor's active patients or the product is
    unknown or not a case service; `InvalidActor` for a bad actor."""
    _check_actor(actor)
    patient = patient_of(doctor, patient_code) if doctor is not None else None
    if patient is None:
        raise WorkOrderRefused('not an active patient of the doctor')
    product = resolver.product(product_id) if product_id else None
    if product is None or product.category not in MANUAL_CATEGORIES:
        raise WorkOrderRefused('not a product a case is made of')
    now = timezone.now()
    with transaction.atomic():
        # The row lock: a patient marked for deletion meanwhile takes no work order.
        if not Patient.objects.select_for_update().filter(
                pk=patient.pk, status=Patient.ACTIVE).exists():
            raise WorkOrderRefused('not an active patient of the doctor')
        work_order = WorkOrder.objects.create(
            patient=patient, order_line_id=None, order_id=None, product_id=product.pk,
            code=product.code or '', stage=stages.PENDING_PAYMENT, actor_type=actor.type,
            actor_uuid=actor.uuid, created_at=now, updated_at=now)
        _record_stage_change(work_order, '', '', actor, now)
        _record_event(WORK_ORDER_CREATED, work_order)
    return work_order


def _manual_rows():
    """Manual work orders: `pending_payment` with no order line (9.9)."""
    return WorkOrder.objects.filter(stage=stages.PENDING_PAYMENT, order_line_id__isnull=True)


def manual_work_orders(doctor):
    """The doctor's manual work orders waiting to be paid (of their active patients),
    oldest first, with their patients: free ones and those whose order waits for a bank
    transfer (`order_id` set)."""
    return list(_manual_rows().filter(
        patient__doctor_id=doctor.pk, patient__status=Patient.ACTIVE)
        .select_related('patient').order_by('created_at', 'id'))


def manual_work_order_of(doctor, work_order_id):
    """The doctor's manual work order `work_order_id` (a UUID or its string), or None."""
    try:
        work_order_id = uuid.UUID(str(work_order_id))
    except ValueError:
        return None
    return next((row for row in manual_work_orders(doctor) if row.pk == work_order_id), None)


def _manual_work_order(line, patient):
    """The locked manual row `line` pays for (its `work_order_id`): the patient's
    `pending_payment` row with no order line, or None (none named, or it is gone, cancelled
    or already adopted)."""
    work_order_id = getattr(line, 'work_order_id', None)
    if not work_order_id:
        return None
    return _manual_rows().select_for_update().filter(
        pk=work_order_id, patient_id=patient.pk).first()


def _save_locked(locked):
    """Save a change of the locked row that is not a stage change (its `order_id`): its
    version is raised, no event is recorded (the stage is the same)."""
    locked.version += 1
    locked.actor_type, locked.actor_uuid = SYSTEM_ACTOR.type, SYSTEM_ACTOR.uuid
    locked.updated_at = timezone.now()
    locked.save(update_fields=['order_id', 'version', 'actor_type', 'actor_uuid',
                               'updated_at'])
    return locked


def allowance(product, tier, subscription):
    """The call allowance ``(calls, minutes, premium)`` of `product` for a doctor on `tier`
    with `subscription` (epic-appointments 12.3): `resolver.calls`, so the subscription's
    extras count; ``(None, None, premium)`` for a product without calls."""
    premium = tier == subscriptions_service.PREMIUM
    if product is None:
        return None, None, premium
    found = resolver.calls(product, subscription or SimpleNamespace(call_extras=None))
    if found is None:
        return None, None, premium
    return found[0], found[1], premium


def _record_allowance(row, line, order):
    """Set the call allowance on `row` (not saved), the work order `line` of the paid `order`
    just made live: the product's calls plus the call extras of the doctor's subscription on
    the payment day (`order.paid_at` in the site zone). Called only as the row leaves
    `pending_payment`, so it is recorded once and never changed."""
    paid_at = order.paid_at or timezone.now()
    held = subscriptions_service.effective(order.user, timezone.localtime(paid_at).date(),
                                           log_drift=False)
    product = resolver.product(line.product_id) if line.product_id else None
    row.calls, row.call_minutes, row.call_premium = allowance(product, held.tier,
                                                              held.subscription)
    row.call_allowance_at = timezone.now()


def _create_work_order(order, line, patient, stage):
    """A work order of `line` in `stage`, with its `work_order.created` event."""
    now = timezone.now()
    try:
        with transaction.atomic():
            work_order = WorkOrder.objects.create(
                patient=patient, order_line_id=line.pk, order_id=order.pk,
                product_id=line.product_id, code=line.code, stage=stage,
                actor_type=SYSTEM_ACTOR.type, actor_uuid=None, created_at=now,
                updated_at=now)
    except IntegrityError:
        raise LiveWorkOrderExists(
            f'order {order.pk}: the patient already has a live work order') from None
    _record_stage_change(work_order, '', '', SYSTEM_ACTOR, now)
    _record_event(WORK_ORDER_CREATED, work_order)
    return work_order


def _is_case(line):
    """Whether an order line is a case (epic-ordering 9.8: every line that names a patient,
    any service; a test or subscription line names none)."""
    return bool(line.patient_code)


def _is_ice_line(line):
    product = resolver.product(line.product_id) if line.product_id else None
    return product is not None and product.category == Product.ICE


def _case_lines(order):
    """(line, patient) for each case line of `order`, in order; `WorkOrderRefused` when a
    line names no active patient of the buyer."""
    found = []
    for line in order.lines.exclude(patient_code='').order_by('position'):
        if not _is_case(line):
            continue
        # The patient's row lock (an order's hook runs in its transaction): a mark for deletion
        # cannot slip in between this check and the work order, and a patient marked before
        # is refused.
        patient = Patient.objects.select_for_update().filter(
            code=line.patient_code, doctor_id=order.user_id, status=Patient.ACTIVE).first()
        if patient is None:
            raise WorkOrderRefused(f'order {order.pk}: line {line.position} names no '
                                   f'patient of the buyer')
        found.append((line, patient))
    return found


def _line_work_order(order, line, patient):
    """The locked work order of `line`: by its line id, else (the line ids changed) the
    order's row for the patient (a patient is named once per order). None if there is none."""
    rows = WorkOrder.objects.select_for_update()
    # A `cancelled` row is final: when a late bank transfer reopens the order (13.2) the
    # restore detaches its line (`restore_work_orders_for_reopen`) and makes a new row, so
    # the fallback never takes a cancelled one for the order's work order.
    return (rows.filter(order_line_id=line.pk).first()
            or rows.filter(order_id=order.pk, patient_id=patient.pk)
            .exclude(stage=stages.CANCELLED).order_by('created_at', 'id').first())


def hold_work_orders_for_transfer(order):
    """The `transfer_approved` receiver: a work order in `pending_payment` for each case
    line of `order` (it blocks the patient until the order is paid or cancelled). Fired
    each time the transfer is chosen: a line that has one already gets nothing more. A
    patient's live ICE stays live until the planning is paid.
    A line that pays for a manual work order (9.9) gives that row the order's `order_id`
    (no new row), so it blocks the patient until the order is paid, cancelled or expires;
    `WorkOrderRefused` when that row is held by another order's transfer."""
    for line, patient in _case_lines(order):
        if _line_work_order(order, line, patient) is not None:
            continue
        manual = _manual_work_order(line, patient)
        if manual is None:
            _create_work_order(order, line, patient, stages.PENDING_PAYMENT)
        elif manual.order_id is None:
            manual.order_id = order.pk
            _save_locked(manual)
        elif manual.order_id != order.pk:
            raise WorkOrderRefused(f'order {order.pk}: line {line.position} pays for a work '
                                   f'order held by another order')


def _close_live_ice(patient):
    """A planning of `patient` was paid: their live ICE work order, if any, is `closed`
    (never `cancelled`, user decision 2026-11-25)."""
    live = WorkOrder.objects.select_for_update().filter(
        patient_id=patient.pk, stage__in=sorted(stages.LIVE_STAGES)).first()
    if live is not None and is_ice_work_order(live):
        _move_locked(live, stages.CLOSED, SYSTEM_ACTOR)


def create_work_orders_for_order(order):
    """The `paid` receiver: a work order in `pending_assignment` for each case line of the
    paid `order` (a line that names a patient): the line's `pending_payment` row (a bank
    transfer) moves there; else the manual work order the line pays for (9.9) is adopted
    (its `order_line_id` and `order_id` set) and moves there; else one is created. For a
    line that is not an ICE, the patient's live ICE work order is `closed` first.
    Idempotent per order line. Raises `WorkOrderRefused` (also when the line's manual work
    order is held by another order's bank transfer, as at transfer approval) or
    `LiveWorkOrderExists` (the one-live rule, checked again here), which roll the payment
    back."""
    for line, patient in _case_lines(order):
        existing = (_line_work_order(order, line, patient)
                    or _manual_work_order(line, patient))
        if existing is not None and existing.stage != stages.PENDING_PAYMENT:
            continue
        if existing is not None and existing.order_line_id is None \
                and existing.order_id not in (None, order.pk):
            raise WorkOrderRefused(f'order {order.pk}: line {line.position} pays for a work '
                                   f'order held by another order')
        if not _is_ice_line(line):
            _close_live_ice(patient)
        if existing is not None:
            if existing.order_line_id is None:
                # A manual work order: this line adopts it (never a second row).
                existing.order_line_id, existing.order_id = line.pk, order.pk
            # The allowance is saved by the move's own save, in the same transaction.
            _record_allowance(existing, line, order)
            _move_locked(existing, stages.PENDING_ASSIGNMENT, SYSTEM_ACTOR)
        else:
            created = _create_work_order(order, line, patient, stages.PENDING_ASSIGNMENT)
            _record_allowance(created, line, order)
            created.save(update_fields=['calls', 'call_minutes', 'call_premium',
                                        'call_allowance_at'])


def cancel_work_orders_for_order(order):
    """The `cancelled` and `expired` receiver: the order's `pending_payment` work orders
    (a bank transfer that never came) are `cancelled`, except a manual one (9.9, no order
    line): it loses the order's `order_id` and is a plain manual work order again (still
    `pending_payment`, no longer blocking, on the doctor's home page). Idempotent."""
    for work_order in WorkOrder.objects.select_for_update().filter(
            order_id=order.pk, stage=stages.PENDING_PAYMENT).order_by('created_at', 'id'):
        if work_order.order_line_id is None:
            work_order.order_id = None
            _save_locked(work_order)
        else:
            _move_locked(work_order, stages.CANCELLED, SYSTEM_ACTOR)


def _retake_patients(order, lock=False):
    """(line, patient) for each case line of the cancelled or expired `order`, or the reason
    it cannot be taken back: ``patient_gone`` (a patient is not an active patient of the
    buyer any more: it wins over the other reason, for the whole order) or ``patient_busy`` (a
    patient has a blocking work order of another order, `_patient_free`)."""
    found = []
    for line in order.lines.exclude(patient_code='').order_by('position'):
        patients = Patient.objects.select_for_update() if lock else Patient.objects
        patient = None
        if order.user_id is not None:
            patient = patients.filter(code=line.patient_code, doctor_id=order.user_id,
                                      status=Patient.ACTIVE).first()
        if patient is None:
            return 'patient_gone'
        found.append((line, patient))
    for line, patient in found:
        blocking = blocking_work_order(patient, exclude_order=order)
        if not may_take_line(blocking, _is_ice_line(line)):
            return 'patient_busy'
    return found


def retake_block(order):
    """None when every patient of the cancelled or expired `order` can have its work back,
    else ``patient_gone`` or ``patient_busy`` (epic-sales-finance 13.2). Reads only."""
    found = _retake_patients(order)
    return found if isinstance(found, str) else None


def restore_work_orders_for_reopen(order):
    """A late bank transfer reopens the cancelled or expired `order` (13.2): give each case
    line its work order back, in `pending_payment` as when the transfer was approved
    (`hold_work_orders_for_transfer`), so the `paid` receiver (`create_work_orders_for_order`)
    turns it live. A `cancelled` work order is final: it stays as history (its line detached,
    its `order_id` kept) and a new row is created; a manual work order the line pays for (9.9)
    is held again. Under the patients' row locks. Raises `RetakeRefused` (``patient_gone`` or
    ``patient_busy``), changing nothing; the caller's transaction rolls back anything else.
    Idempotent: a line that has a work order already gets nothing more."""
    found = _retake_patients(order, lock=True)
    if isinstance(found, str):
        raise RetakeRefused(found)
    for line, patient in found:
        for old in WorkOrder.objects.select_for_update().filter(
                order_line_id=line.pk, stage=stages.CANCELLED):
            WorkOrder.objects.filter(pk=old.pk).update(order_line_id=None)
        if _line_work_order(order, line, patient) is not None:
            continue
        manual = _manual_work_order(line, patient)
        if manual is None:
            _create_work_order(order, line, patient, stages.PENDING_PAYMENT)
        elif manual.order_id is None:
            manual.order_id = order.pk
            _save_locked(manual)
        elif manual.order_id != order.pk:
            raise RetakeRefused('patient_busy')


def cancel_work_orders_for_refund(order):
    """The `refunded` receiver (epic-sales-finance 13.4): the paid `order` was refunded in
    full, so the work it paid for stops. Under the settlement's lock every non-final work
    order of the order, a manual one included, is `cancelled` by the system. A work order
    already `cancelled` or `closed` is left as it is. It NEVER refuses: the money is already
    back (or the refund is being settled by staff, `payments.refunds.resolve`), so a refusal
    would leave a refund nothing could settle. An `approved` work order (a retainers one
    requested from the maker is too: 11.13) is final, so it is left as it is and one Sentry
    alert names the order by its UUID only (no patient, no free text). Idempotent. The order's
    rows are found by `order_id` and by its lines' ids."""
    rows = WorkOrder.objects.select_for_update().filter(
        Q(order_id=order.pk) | Q(order_line_id__in=list(order.lines.values_list('pk', flat=True)))
    ).order_by('created_at', 'id')
    approved = False
    for row in rows:
        if row.stage == stages.APPROVED:
            approved = True
        elif row.stage not in stages.FINAL_STAGES:
            _move_locked(row, stages.CANCELLED, SYSTEM_ACTOR)
    if approved:
        from payments.service import report_attention  # payments does not import patients
        report_attention(order.pk, 'refunded with an approved work order left as it is')


def names_for_invoice(user, codes):
    """`{code: name}` for the codes of `user`'s patients that have a name or a reference;
    an erased patient or another doctor's code is left out."""
    found = {}
    for patient in patients_of(user).filter(code__in=list(codes), status=Patient.ACTIVE):
        name = patient.display_name
        if name:
            found[patient.code] = name
    return found


# --- The deletion job (epic-case-lifecycle 10.7) --------------------------------------

DELETED, SKIPPED, FAILED = 'deleted', 'skipped', 'failed'


def _queue_file_deletions(patient):
    """Inside the deletion transaction: every file of `patient` goes through
    `storage.service.delete` (as the system, with the patient's code in the trace): the
    portrait and the pending one, the records file of each work order that is not deleted
    yet, and the STL and case files not removed; the STL upload keys are dropped when the
    transaction commits. A file whose deletion is already asked is left to its task."""
    from records.models import CaseRecords
    from case_files.models import CaseFile
    from storage import service as storage_service
    from stl.models import CaseStlFile

    objects = [patient.portrait, patient.portrait_pending]
    objects += [row.stored_object for row in CaseRecords.objects.filter(
        work_order__patient_id=patient.pk, deleted_at__isnull=True)
        .select_related('stored_object')]
    stl_rows = list(CaseStlFile.objects.filter(
        work_order__patient_id=patient.pk, removed_at__isnull=True)
        .select_related('stored_object'))
    objects += [row.stored_object for row in stl_rows]
    file_rows = list(CaseFile.objects.filter(
        work_order__patient_id=patient.pk, removed_at__isnull=True)
        .select_related('stored_object'))
    objects += [row.stored_object for row in file_rows]
    for obj in objects:
        if obj is not None and obj.delete_requested_at is None:
            storage_service.delete(obj, None, patient.code)
    if stl_rows or file_rows:
        transaction.on_commit(lambda: _drop_upload_keys(
            [row.pk for row in stl_rows], [row.pk for row in file_rows]))


def _drop_upload_keys(row_ids, file_ids=()):
    """The STL rows' and the case-file rows' upload keys (`quarantine/<row id>`), best effort:
    a key that stays is removed by the storage sweep (it has no object row, so it is never
    served)."""
    from case_files.models import CaseFile
    from case_files.service import delete_key
    from stl.models import CaseStlFile
    from stl.service import _delete_key

    for row_id in row_ids:
        try:
            _delete_key(CaseStlFile(pk=row_id))
        except Exception as error:  # noqa: BLE001 - one key never stops the others
            logger.warning('patient deletion: an STL upload key stays (%s)',
                           type(error).__name__)
    for row_id in file_ids:
        try:
            delete_key(CaseFile(pk=row_id))
        except Exception as error:  # noqa: BLE001 - one key never stops the others
            logger.warning('patient deletion: a case file upload key stays (%s)',
                           type(error).__name__)


def _remove_patient(locked, deletion, archive, now):
    """The deletion transaction's work, under the patient's lock: queue the file
    deletions, record `work_order.deleted` per work order (at its next version), delete the
    work orders and the patient and set `deleted_at` and the archive key on the trace."""
    _queue_file_deletions(locked)
    for work_order in WorkOrder.objects.select_for_update().filter(
            patient_id=locked.pk).order_by('created_at', 'id'):
        outbox.record(WORK_ORDER_DELETED, work_order.pk, work_order.version + 1,
                      {'work_order_id': work_order.pk, 'at': now})
    WorkOrder.objects.filter(patient_id=locked.pk).delete()
    Patient.objects.filter(pk=locked.pk).delete()
    deletion.deleted_at = now
    deletion.archive_key = archive.object_key
    deletion.save(update_fields=['deleted_at', 'archive_key'])


def _report_failure(patient_id, error, action='archive'):
    from accounts.login_guard import report_error
    from archive.service import ArchiveError

    detail = str(error) if isinstance(error, ArchiveError) else ''
    report_error(logger, f'Patient deletion error for patient {patient_id}',
                 'patient_deletion.action', action, error, detail)


def _claim(deletion_id):
    """Under the patient's lock: recheck the open trace `deletion_id` and, when the patient
    still qualifies, set `archive_started_at` (once: a claimed row keeps its first time) and
    commit, so the doctor can no longer cancel. Returns the patient, or None (it no longer
    qualifies: not `deleting`, its doctor erased, a live or pending-payment work order; it
    keeps its mark and is logged by its id)."""
    with transaction.atomic():
        deletion = PatientDeletion.objects.select_for_update().filter(
            pk=deletion_id, cancelled_at__isnull=True, deleted_at__isnull=True).first()
        patient = (Patient.objects.select_for_update().filter(
            pk=deletion.patient_id, status=Patient.DELETING).first()
            if deletion is not None else None)
        if patient is None or patient.doctor.is_erased:
            return None
        if deletion_blocker(patient) is not None:
            logger.warning('patient %s: deletion skipped, it has a live or pending-payment '
                           'work order', patient.pk)
            return None
        if deletion.archive_started_at is None:
            deletion.archive_started_at = timezone.now()
            deletion.save(update_fields=['archive_started_at'])
        return patient


def _delete_one(deletion_id, now, client):
    """Archive, then delete, the patient of the open trace `deletion_id`: DELETED, SKIPPED
    (see `_claim`) or FAILED (the archive or the bucket failed: every live row is kept for the
    next run, which continues the claimed row; the archive write is idempotent)."""
    from archive import service as archive_service

    patient = _claim(deletion_id)
    if patient is None:
        return SKIPPED
    deletion = PatientDeletion.objects.get(pk=deletion_id)
    try:
        # Outside the deletion transaction (an object cannot be rolled back): written and
        # verified before any live row goes.
        archive = archive_service.write_patient(patient, deletion, client=client)
    except Exception as error:  # noqa: BLE001 - one patient never stops the job
        _report_failure(patient.pk, error)
        return FAILED
    with transaction.atomic():
        locked = Patient.objects.select_for_update().filter(
            pk=patient.pk, status=Patient.DELETING).first()
        deletion = PatientDeletion.objects.select_for_update().filter(
            pk=deletion_id, cancelled_at__isnull=True, deleted_at__isnull=True).first()
        if locked is None or deletion is None or deletion_blocker(locked) is not None:
            logger.warning('patient %s: deletion skipped after the archive', patient.pk)
            return SKIPPED
        _remove_patient(locked, deletion, archive, now)
    logger.info('patient %s deleted', patient.pk)
    return DELETED


def _delete_one_safely(deletion_id, now, client):
    """`_delete_one`, with any exception contained to this patient: its transaction rolls
    back, it is reported to Sentry by patient id (no names, AD-23) and counted FAILED, and the
    job goes on to the next patient."""
    try:
        return _delete_one(deletion_id, now, client)
    except Exception as error:  # noqa: BLE001 - one patient never stops the job
        patient_id = (PatientDeletion.objects.filter(pk=deletion_id)
                      .values_list('patient_id', flat=True).first())
        _report_failure(patient_id, error, action='delete')
        return FAILED


def delete_due(now=None, *, client=None, stats=None):
    """Delete every patient whose mark is 48 hours old (the hourly job
    `delete_marked_patients`; epic-case-lifecycle 10.7), each on its own: see `_delete_one`
    and the module doc. Refuses (`ImproperlyConfigured`) while an ARCHIVE_* setting is unset,
    deleting nothing, as the account purge does. Returns the number of patients deleted;
    `stats`, when given, receives `skipped` and `failed`. A rerun deletes nothing more."""
    from accounts.erasure import check_archive_settings
    from storage import s3 as storage_s3

    check_archive_settings()
    now = now or timezone.now()
    client = client or storage_s3.make_archive_client()
    due = list(PatientDeletion.objects.filter(
        cancelled_at__isnull=True, deleted_at__isnull=True, due_at__lte=now,
        patient_id__in=Patient.objects.filter(status=Patient.DELETING).values('pk'))
        .order_by('due_at', 'id').values_list('pk', flat=True))
    outcomes = [_delete_one_safely(pk, now, client) for pk in due]
    if stats is not None:
        stats['skipped'] = outcomes.count(SKIPPED)
        stats['failed'] = outcomes.count(FAILED)
    return outcomes.count(DELETED)
