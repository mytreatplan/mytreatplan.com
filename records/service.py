"""The records a doctor uploads for a case (epic-case-lifecycle 10.5, L4 and L3), modelled
on `patients.portrait`.

The storage purpose `case_records` (registered in RecordsConfig.ready): uploads by a
signed-in doctor (a client account, not erased), any file type, up to 1 GiB; no download
at all (the staff download is 10.6). One file per work order (`CaseRecords`).

- the widget uploads through /storage/sign/ and /storage/complete/, then posts the
  object's id (`attach`): only an object of this purpose uploaded by the doctor, without an
  owner and not being deleted, and only for the live work order of the doctor's own
  patient while it is in `pending_registers_upload` (`NotAttachable` otherwise: the view
  answers 404 or a message). The object becomes the doctor's (`owner`) and the work order's
  file; an earlier file is deleted (a second upload replaces the first). An object the scan
  already rejected is linked all the same, so the page can say why it was refused;
- an upload never attached is deleted by the hourly sweep (`unclaimed_after`); an attached
  one stays (`in_use`);
- `complete` (Records complete) needs a clean attached file and then applies the doctor's
  move `records_complete` (`patients.service.apply_move`);
- `statuses` is what the page shows for every work order of the patient that has a file.

Staff (10.6, AD-19): the admin site downloads the file over the signed remote resource
`case_records` (integration.case_records, storage.service.staff_download_url: the doctor
still has no download), and marks it uploaded to the maker (`mark_uploaded`, the one write
path, AD-15): once Records complete is done and the file is clean, set once and never
undone. The hourly job `delete_marked_records` (`delete_due`) deletes each file whose mark
is at least `DELETE_AFTER` (7 days) old, as the system, and records `deleted_at`; the row
stays, with the mark. The page then shows "Queued for deletion on <date>" and "Deleted on
<date>".

Every deletion goes through storage.service.delete with the patient's code in the
DeletionTrace. Nothing here logs a file name, a key, a URL or a patient's name (AD-23).
"""
import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts import photo as profile_photo
from catalogue import resolver
from mytp_core import stages
from patients import service as patients_service
from patients.models import Patient, StageChange, WorkOrder
from payments.service import doctor_actor
from storage import purposes, service
from storage.models import DeletionTrace, StoredObject

from .models import CaseRecords

logger = logging.getLogger(__name__)

PURPOSE = 'case_records'
MAX_SIZE = purposes.MAX_SCANNED_SIZE
# A 1 GiB upload takes a while, but the clock starts when it is recorded, and the page
# attaches it at once.
UNCLAIMED_AFTER = timedelta(hours=6)
MOVE = 'records_complete'
# How long a file is kept after staff marked it uploaded to the maker (AD-19).
DELETE_AFTER = timedelta(days=7)

# What the page shows for a file.
CHECKING = 'checking'
WAITING = 'waiting'
PROCESSED = 'processed'
REFUSED = 'refused'
QUEUED = 'queued'      # marked uploaded to the maker: deleted on the mark + 7 days
DELETED = 'deleted'    # deleted by the job

storage_available = profile_photo.storage_available


class NotAttachable(Exception):
    """The object may not become this case's records (the view answers 404)."""


class NotUploadable(Exception):
    """The case is not waiting for records (the doctor's page changed meanwhile)."""


class NotReady(Exception):
    """Records complete without a clean attached file."""


class NotMarkable(Exception):
    """The mark without a records file, before Records complete, or without a clean file
    (none, still being checked, refused or being deleted): nothing changed."""


# --- The purpose ----------------------------------------------------------------------

def can_upload(user):
    return profile_photo.can_upload(user)


def can_download(user, obj):
    """No portal user: the doctor has no download of the records. Staff download through
    the signed remote resource (storage.service.staff_download_url, 10.6), which does not
    use this hook."""
    return False


def in_use(obj):
    return CaseRecords.objects.filter(stored_object=obj).exists()


def register():
    purposes.register(PURPOSE, can_upload, can_download, max_size=MAX_SIZE,
                      unclaimed_after=UNCLAIMED_AFTER, in_use=in_use)


# --- Changes --------------------------------------------------------------------------

def _delete(obj, actor, patient):
    service.delete(obj, actor, patient.code)
    # A rejected object already has the scan's system trace (no patient code): add it.
    DeletionTrace.objects.filter(object_id=obj.pk, patient_code='').update(
        patient_code=patient.code)


def _locked_waiting(doctor, code):
    """Under locks: the doctor's own patient `code` and the patient's live work order in
    `pending_registers_upload`. Raises NotAttachable (no such patient) or NotUploadable."""
    get_user_model().objects.select_for_update().filter(pk=doctor.pk).first()
    patient = (Patient.objects.select_for_update()
               .filter(doctor_id=doctor.pk, code=code)
               .exclude(status__in=(Patient.ERASED, Patient.DELETING)).first())
    if patient is None:
        raise NotAttachable
    work_order = (WorkOrder.objects.select_for_update()
                  .filter(patient_id=patient.pk,
                          stage__in=sorted(stages.LIVE_STAGES)).first())
    if work_order is None or work_order.stage != stages.PENDING_REGISTERS_UPLOAD:
        raise NotUploadable
    return patient, work_order


def attach(doctor, code, object_id):
    """Link the uploaded object `object_id` as the records of the doctor's patient `code`
    (their live work order waiting for records). Returns the work order. Raises
    NotAttachable for anything that is not the doctor's own unclaimed upload of this
    purpose for their own patient, NotUploadable when the case is not waiting for records."""
    if not can_upload(doctor):
        raise NotAttachable
    with transaction.atomic():
        patient, work_order = _locked_waiting(doctor, code)
        obj = (StoredObject.objects.select_for_update()
               .filter(pk=object_id, purpose=PURPOSE, uploaded_by_id=doctor.pk,
                       owner__isnull=True, delete_requested_at__isnull=True).first())
        if obj is None:
            raise NotAttachable
        obj.owner_id = doctor.pk
        obj.save(update_fields=['owner'])
        actor = doctor_actor(doctor)
        row = CaseRecords.objects.select_for_update().filter(work_order=work_order).first()
        earlier = None
        if row is None:
            CaseRecords.objects.create(work_order=work_order, stored_object=obj,
                                       actor_type=actor.type, actor_uuid=actor.uuid)
        else:
            earlier = row.stored_object
            row.stored_object = obj
            row.actor_type, row.actor_uuid = actor.type, actor.uuid
            row.attached_at = timezone.now()
            row.save()
        if earlier is not None and earlier.pk != obj.pk:
            _delete(earlier, doctor, patient)
        return work_order


def complete(doctor, code, expected_version):
    """Records complete: the doctor's move `records_complete`, once a clean file is
    attached. Returns the moved work order. Raises NotAttachable (not the doctor's
    patient), NotUploadable (the case is not waiting for records), NotReady (no clean
    file: none, still being checked, refused or being deleted) and
    `patients.service.StaleVersion` / `MoveRefused`, with nothing changed."""
    if not can_upload(doctor):
        raise NotAttachable
    with transaction.atomic():
        _patient, work_order = _locked_waiting(doctor, code)
        row = (CaseRecords.objects.select_for_update(of=('self',)).filter(work_order=work_order)
               .select_related('stored_object').first())
        obj = row.stored_object if row is not None else None
        if (obj is None or obj.state != StoredObject.CLEAN
                or obj.delete_requested_at is not None):
            raise NotReady
        return patients_service.apply_move(work_order, MOVE, expected_version,
                                           doctor_actor(doctor))


# --- Staff: the mark and the deletion (10.6) ------------------------------------------

def delete_after(row):
    """When the job deletes the file of `row` (the mark + DELETE_AFTER), or None."""
    return row.marked_at + DELETE_AFTER if row.marked_at is not None else None


def is_clean(obj):
    """A downloadable records file: there, clean and its deletion not asked."""
    return (obj is not None and obj.state == StoredObject.CLEAN
            and obj.delete_requested_at is None)


def mark_uploaded(work_order, expected_version, actor, role=''):
    """Staff mark the records of `work_order` uploaded to the maker (AD-15, AD-19): `actor`
    an admin actor (`subscriptions.service.admin_actor`), `role` the admin role the token
    carried. Under the work order's and the records row's locks: a row already marked
    changes nothing (the mark is set once and never undone; decision 2026-11-29) and the
    work order is returned as it is; else `patients.service.StaleVersion` unless
    `expected_version` is current; `NotMarkable` without a records row, before Records
    complete (the work order has no `records_complete` stage change; decision 2026-11-29)
    or without a clean file. Then the mark (when, who, role) and the work order's version
    + 1 (no stage change, no event). Returns the locked work order."""
    if getattr(actor, 'type', None) != 'admin' or getattr(actor, 'uuid', None) is None:
        raise patients_service.InvalidActor('the mark is made by an admin user')
    with transaction.atomic():
        locked = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
        if Patient.objects.filter(pk=locked.patient_id, status=Patient.DELETING).exists():
            # A patient marked for deletion is read-only for staff too (10.7).
            raise NotMarkable
        row = (CaseRecords.objects.select_for_update(of=('self',))
               .filter(work_order_id=locked.pk).select_related('stored_object').first())
        if row is None:
            raise NotMarkable
        if row.marked_at is not None:
            return locked
        if locked.version != expected_version:
            raise patients_service.StaleVersion(locked.version)
        completed = StageChange.objects.filter(work_order_id=locked.pk, move=MOVE).exists()
        if not completed or not is_clean(row.stored_object):
            raise NotMarkable
        now = timezone.now()
        row.marked_at, row.marked_by_uuid, row.marked_by_role = now, actor.uuid, role[:40]
        row.save(update_fields=['marked_at', 'marked_by_uuid', 'marked_by_role'])
        locked.version += 1
        locked.actor_type, locked.actor_uuid = actor.type, actor.uuid
        locked.updated_at = now
        locked.save(update_fields=['version', 'actor_type', 'actor_uuid', 'updated_at'])
        logger.info('records of work order %s marked uploaded to the maker', locked.pk)
        return locked


def delete_due(now=None):
    """Delete every records file whose mark is at least DELETE_AFTER old (the hourly job
    `delete_marked_records`), each in its own transaction: under the row's lock, a row
    already deleted is skipped; else the file goes through storage.service.delete as the
    system with the patient's code (the DeletionTrace: object UUID, patient code, system,
    time; never a name) and the row records `deleted_at`. Returns the number of rows
    deleted. A rerun deletes nothing more; a storage failure is retried by the storage
    tasks and the sweep."""
    now = now or timezone.now()
    due = list(CaseRecords.objects.filter(marked_at__lte=now - DELETE_AFTER,
                                          deleted_at__isnull=True)
               .order_by('marked_at', 'pk').values_list('pk', flat=True))
    deleted = 0
    for pk in due:
        with transaction.atomic():
            row = (CaseRecords.objects.select_for_update(of=('self',))
                   .filter(pk=pk, deleted_at__isnull=True)
                   .select_related('stored_object', 'work_order__patient').first())
            if row is None:
                continue
            if row.stored_object is not None:
                _delete(row.stored_object, None, row.work_order.patient)
            row.deleted_at = now
            row.save(update_fields=['deleted_at'])
            deleted += 1
            logger.info('records of work order %s deleted, 7 days after the mark',
                        row.work_order_id)
    return deleted


# --- Showing it -----------------------------------------------------------------------

def waiting_work_order(patient):
    """The patient's live work order when it waits for records, else None."""
    work_order = patients_service.live_work_order(patient)
    if work_order is not None and work_order.stage == stages.PENDING_REGISTERS_UPLOAD:
        return work_order
    return None


def statuses(patient):
    """The file status of each work order of `patient` that has a records file, newest
    first: dicts with `work_order`, `service` (the product's public name, else the work
    order's code, as the patient file names it), `status` (CHECKING, WAITING, PROCESSED,
    REFUSED, QUEUED or DELETED), `reason` (`unscannable`, `infected` or '' for a refused
    file) and `date` (QUEUED: the day it will be deleted, the mark + 7 days; DELETED: the
    day it was; else None). Until the mark the statuses are 10.5's; a row whose object is
    gone or being deleted, and not marked, shows nothing."""
    rows = (CaseRecords.objects.filter(work_order__patient_id=patient.pk)
            .filter(Q(stored_object__isnull=False) | Q(marked_at__isnull=False))
            .select_related('work_order', 'stored_object')
            .order_by('-work_order__created_at', '-work_order_id'))
    done = set(StageChange.objects.filter(
        work_order__patient_id=patient.pk, to_stage=stages.PRESCRIPTION_DONE)
        .values_list('work_order_id', flat=True))
    result = []
    for row in rows:
        obj = row.stored_object
        date = None
        if row.deleted_at is not None:
            status, date = DELETED, row.deleted_at
        elif row.marked_at is not None:
            status, date = QUEUED, delete_after(row)
        elif obj is None or obj.delete_requested_at is not None:
            continue
        elif obj.state == StoredObject.REJECTED:
            status = REFUSED
        elif obj.state == StoredObject.QUARANTINE:
            status = CHECKING
        elif row.work_order_id in done:
            status = PROCESSED
        else:
            status = WAITING
        order = row.work_order
        product = resolver.product(order.product_id) if order.product_id else None
        result.append({'work_order': order, 'status': status, 'date': date,
                       'service': product.public_name if product is not None else order.code,
                       'reason': (obj.reject_reason or '') if status == REFUSED else ''})
    return result
