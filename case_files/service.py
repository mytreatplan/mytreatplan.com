"""The files staff attach to a case (epic-clinical-ops 11.14: case study files; 11.15 adds the
treatment videos under another `kind`), the flow of `stl.service` (10.9) for any product
category.

The storage purpose `case_file` (registered in CaseFilesConfig.ready): no portal user uploads
it (`can_upload` is False: `/storage/sign/` refuses it); only the patient's own doctor
downloads, the clean files that staff have not removed.

Staff (the admin site, over the signed remote resource `case_file`, integration.case_files)
attach the files straight to the region's bucket, in three writes under the work order's lock
at its `expected_version`:

- `start`: a `CaseFile` row (`uploading`: `attached_at` null) and a presigned single PUT
  (`storage.s3.presign_put`, 15 minutes, bound to the size and content type) for a new
  `quarantine/<uuid>` key. The version is not changed. The file's extension and declared type
  must be in `mytp_core.contracts.CASE_FILE_TYPES`;
- `complete`: the object must be in the bucket at the declared size (HeadObject); the row is
  marked completed (listed as `checking`) and the answer goes back at once, the version + 1. A
  background task (`case_files.tasks`, `finish`) then copies the bytes to a new object key with
  the download name as metadata, checks the copy's size, creates the `StoredObject` (quarantine,
  `owner` the patient's doctor so that account erasure releases it, `uploaded_by` null), enqueues
  the scan and drops the upload key; a failed copy leaves the row `refused`. The scan runs on
  the copy, so a later PUT to the upload key cannot change what is scanned. A file the scan
  cannot check fully (`unscannable`, `limit_exceeded`) is rejected like an infected one and
  never offered;
- `remove`: any stage; the row keeps who and when; the object goes through
  `storage.service.delete(obj, None, patient.code)`. The version + 1.

Files are taken once the work order is paid: any stage but `pending_payment` and `cancelled`
(`NotAllowed` otherwise: the remote answer is a 409). A patient marked for deletion takes no
write. Nothing here logs a file name, a key or a URL (AD-23): the original name lives in the
encrypted fields of the row and of the object only.
"""
import logging
import unicodedata
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from catalogue import resolver
from catalogue.models import Product
from mytp_core import stages
from mytp_core.contracts import CASE_FILE_TYPES, CASE_FILE_VIDEO_TYPES, case_file_extension
from mytp_core.tasks import enqueue_on_commit
from patients import service as patients_service
from patients.models import Patient, WorkOrder
from storage import purposes, s3
from storage import service as storage_service
from storage.models import DeletionTrace, StoredObject
from storage.tasks import scan_object_task

from .models import CASE_STUDY, KINDS, LABEL_MAX_LENGTH, NAME_MAX_LENGTH, TREATMENT_VIDEO, CaseFile
from .tasks import finish_case_file_task

logger = logging.getLogger(__name__)

PURPOSE = 'case_file'
MAX_SIZE = purposes.MAX_SCANNED_SIZE
UNCLAIMED_AFTER = timedelta(hours=6)
# Every stage takes files once the work order is paid (decision 2a).
REFUSED_STAGES = (stages.PENDING_PAYMENT, stages.CANCELLED)
MAX_FILES = 200
STALE_UPLOAD_AFTER = timedelta(days=1)
DOWNLOAD_REASON = 'case_file_download'
PLAY_REASON = 'case_video_play'

UPLOADING = 'uploading'
CHECKING = 'checking'
REFUSED = 'refused'
CLEAN = 'clean'
DELETING = 'deleting'


class NotAllowed(Exception):
    """The write cannot apply: a stage that takes no files, a type that is not allowed, no
    such file, no object in the bucket, a wrong size, too many files. Nothing changed."""


class FileRefused(NotAllowed):
    """A start the region refuses with a message for the staff member (a size over the limit,
    a type that is not allowed, a case that takes no files): answered 409 `refused`."""

    def __init__(self, message):
        self.message = message
        super().__init__(message)


SIZE_REFUSED = 'The file is empty or over 1 GB.'
TYPE_REFUSED = 'This file type is not allowed. Use PDF, PowerPoint, Keynote, Word, ZIP, MP4 or MOV.'
STAGE_REFUSED = 'The case is not paid yet or is cancelled, so it takes no files.'
VIDEO_TYPE_REFUSED = 'This file type is not allowed. Use MP4, MOV, M4V or WebM.'
LABEL_REFUSED = 'The label is required: 1 to 40 characters.'
VIDEO_CASE_REFUSED = 'Treatment sequence videos are only for VirtuaOrtho cases.'
# The categories that take treatment videos (decision 4c, 2026-12-03).
VIDEO_CATEGORIES = (Product.VIRTUAORTHO_ONE, Product.VIRTUAORTHO_DIGITALTWIN, Product.ODB,
                    Product.SPARK_ON_DEMAND)


class NotConfigured(RuntimeError):
    """A STORAGE_* setting the bucket needs is empty."""


class BucketUnreadable(RuntimeError):
    """The bucket could not be read (S3 failed): the write may be tried again."""


# --- The purpose ----------------------------------------------------------------------

def can_upload(user):
    """No portal user uploads case files: staff do, over the signed remote resource."""
    return False


def can_download(user, obj):
    """The patient's own doctor, for a file staff have not removed (the caller,
    `storage.purposes.may_download`, has already required a clean object)."""
    row = (CaseFile.objects.filter(stored_object_id=obj.pk, removed_at__isnull=True)
           .select_related('work_order__patient').first())
    if row is None:
        return False
    patient = row.work_order.patient
    return patient.doctor_id == user.pk and patient.status != Patient.ERASED


def in_use(obj):
    return CaseFile.objects.filter(stored_object=obj).exists()


def register():
    purposes.register(PURPOSE, can_upload, can_download, max_size=MAX_SIZE,
                      unclaimed_after=UNCLAIMED_AFTER, in_use=in_use)


# --- The file's name and type ---------------------------------------------------------

def clean_name(name):
    """The file's own name: no folders, no control characters, at most NAME_MAX_LENGTH
    characters ('' when nothing usable is left)."""
    if not isinstance(name, str):
        return ''
    name = name.replace('\\', '/').rsplit('/', 1)[-1]
    name = ''.join(ch for ch in name if unicodedata.category(ch)[0] != 'C').strip()
    return name[:NAME_MAX_LENGTH]


def clean_label(label):
    """A treatment video's label: plain text, trimmed, control characters
    removed (the caller refuses one over LABEL_MAX_LENGTH; '' when nothing
    usable is left, or not text)."""
    if not isinstance(label, str):
        return ''
    label = ''.join(ch for ch in label if unicodedata.category(ch)[0] != 'C').strip()
    return label


def type_allowed(name, content_type, kind=CASE_STUDY):
    """Whether `name`'s extension is an allowed one for `kind` and `content_type` (its
    parameters ignored) one of that extension's types."""
    types = CASE_FILE_VIDEO_TYPES if kind == TREATMENT_VIDEO else CASE_FILE_TYPES
    allowed = types.get(case_file_extension(name))
    return (allowed is not None
            and (content_type or '').split(';', 1)[0].strip().lower() in allowed)


# --- Staff writes ---------------------------------------------------------------------

def _check_actor(actor):
    if getattr(actor, 'type', None) != 'admin' or getattr(actor, 'uuid', None) is None:
        raise patients_service.InvalidActor('the case files are changed by an admin user')


def _lock(work_order, expected_version, any_stage=False):
    """The work order under its lock at `expected_version` (else
    `patients.service.StaleVersion`), paid and not cancelled (else NotAllowed; `any_stage`:
    for a removal), its patient not marked for deletion."""
    locked = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
    if locked.version != expected_version:
        raise patients_service.StaleVersion(locked.version)
    if not any_stage and locked.stage in REFUSED_STAGES:
        raise FileRefused(STAGE_REFUSED)
    if Patient.objects.filter(pk=locked.patient_id, status=Patient.DELETING).exists():
        raise NotAllowed
    return locked


def _bump(locked, actor, now):
    locked.version += 1
    locked.actor_type, locked.actor_uuid = actor.type, actor.uuid
    locked.updated_at = now
    locked.save(update_fields=['version', 'actor_type', 'actor_uuid', 'updated_at'])


def start(work_order, expected_version, actor, role, size, content_type, kind, name,
          label=None):
    """Start the upload of one file: returns `(work_order, row, url, expires_at)`, `url` a
    presigned PUT for `size` bytes of `content_type` (15 minutes). Raises
    `patients.service.StaleVersion`, NotAllowed (a stage that takes no files, a size outside
    1 byte to MAX_SIZE, a kind, name or type that is not allowed, MAX_FILES reached; the
    size, type and stage refusals are `FileRefused`, with a message) or NotConfigured. Changes no version."""
    _check_actor(actor)
    if (missing := s3.missing_setting()):
        raise NotConfigured(f'{missing} is not set')
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= MAX_SIZE:
        raise FileRefused(SIZE_REFUSED)
    name = clean_name(name)
    if kind not in KINDS:
        raise NotAllowed
    if kind == TREATMENT_VIDEO:
        if patients_service.product_category(work_order) not in VIDEO_CATEGORIES:
            raise FileRefused(VIDEO_CASE_REFUSED)
        label = clean_label(label)
        if not label or len(label) > LABEL_MAX_LENGTH:
            raise FileRefused(LABEL_REFUSED)
        if not type_allowed(name, content_type, kind):
            raise FileRefused(VIDEO_TYPE_REFUSED)
    else:
        label = ''
        if not type_allowed(name, content_type):
            raise FileRefused(TYPE_REFUSED)
    try:
        content_type = s3.content_type_of({'contentType': content_type})
    except s3.BadSignRequest:
        raise NotAllowed from None
    now = timezone.now()
    with transaction.atomic():
        locked = _lock(work_order, expected_version)
        CaseFile.objects.filter(work_order_id=locked.pk, attached_at__isnull=True,
                                removed_at__isnull=True,
                                started_at__lt=now - STALE_UPLOAD_AFTER).delete()
        if CaseFile.objects.filter(work_order_id=locked.pk,
                                   removed_at__isnull=True).count() >= MAX_FILES:
            raise NotAllowed
        row = CaseFile.objects.create(
            id=s3.new_object_id(), work_order=locked, kind=kind, size=size,
            content_type=content_type, original_name=name, label=label, started_at=now,
            started_by_uuid=actor.uuid, started_by_role=role[:40])
        url = s3.presign_put(s3.quarantine_key(row.pk), size, content_type)
        expires_at = now + timedelta(seconds=s3.SIGNED_URL_EXPIRES)
    logger.info('work order %s: case file upload started', locked.pk)
    return locked, row, url, expires_at


def _bucket_size(row):
    """The bytes the bucket holds for `row`'s key, or None when there is no object."""
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        return s3.head_size(s3.quarantine_key(row.pk))
    except ClientError as exc:
        if s3.is_not_found(exc):
            return None
        logger.warning('case files: HeadObject failed for %s (%s)', row.pk,
                       s3.describe_error(exc))
        raise BucketUnreadable from None
    except BotoCoreError as exc:
        logger.warning('case files: HeadObject failed for %s (%s)', row.pk, type(exc).__name__)
        raise BucketUnreadable from None


def delete_key(row):
    """Delete the row's upload key (`quarantine/<row id>`, which holds no stored object)."""
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        s3.delete_keys([s3.quarantine_key(row.pk)])
    except (ClientError, BotoCoreError) as exc:
        # The object stays until the orphan sweep removes it; it has no row, so it is never
        # served.
        logger.warning('case files: deleting %s failed (%s)', row.pk, s3.describe_error(exc))


def complete(work_order, expected_version, actor, role, object_id):
    """Complete the upload of the file `object_id`: check the bytes are in the bucket at the
    declared size and mark the row completed (listed as `checking`); the copy, the object and
    the scan follow in the background (`finish`). Returns the locked work order at once. A file
    already completed changes nothing (no new version). Raises
    `patients.service.StaleVersion`, NotAllowed (no such file, removed, a stage that takes no
    files, no object in the bucket, or one of another size: that one is deleted from the
    bucket), NotConfigured or BucketUnreadable."""
    _check_actor(actor)
    if (missing := s3.missing_setting()):
        raise NotConfigured(f'{missing} is not set')
    row = CaseFile.objects.filter(pk=object_id, work_order_id=work_order.pk).first()
    if row is None or row.removed_at is not None:
        raise NotAllowed
    held = _bucket_size(row) if row.attached_at is None else None
    now = timezone.now()
    with transaction.atomic():
        locked = _lock(work_order, expected_version)
        row = (CaseFile.objects.select_for_update()
               .filter(pk=object_id, work_order_id=locked.pk, removed_at__isnull=True).first())
        if row is None:
            raise NotAllowed
        if row.attached_at is not None:
            return locked
        if held is None:
            raise NotAllowed
        if held != row.size:
            logger.warning('case files: upload %s has %s bytes, %s declared; deleted',
                           row.pk, held, row.size)
            delete_key(row)
            raise NotAllowed
        patient = Patient.objects.get(pk=locked.patient_id)
        if patient.status in (Patient.ERASED, Patient.DELETING):
            raise NotAllowed
        row.attached_at = now
        row.completed_by_uuid, row.completed_by_role = actor.uuid, role[:40]
        row.save(update_fields=['attached_at', 'completed_by_uuid', 'completed_by_role'])
        _bump(locked, actor, now)
        enqueue_on_commit(finish_case_file_task, str(row.pk))
    logger.info('work order %s: case file completed', locked.pk)
    return locked


def _object_id_of(row):
    """The stored object's UUID for `row`: fixed by the row, so a repeated run copies to the
    same key."""
    return uuid.uuid5(row.pk, 'case-file-object')


def finish(row_id):
    """The background step of `complete`: copy the upload key to the file's own object key (the
    download name as the copy's metadata), check the copy's size, then create the
    `StoredObject` (quarantine, owner the doctor), enqueue its scan and drop the upload key.
    The scan runs on the copy, so a later PUT to the upload key changes nothing. A failed copy
    or a copy of another size sets `failed_at` (the row shows `refused`). Returns 'linked',
    'skipped' (gone, removed, refused or linked already: nothing is done) or 'refused'. Safe to
    run again."""
    from botocore.exceptions import BotoCoreError, ClientError
    row = CaseFile.objects.filter(pk=row_id).first()
    if row is None or row.stored_object_id is not None or row.failed_at is not None:
        return 'skipped'
    if row.removed_at is not None or row.attached_at is None:
        if row.removed_at is not None:
            delete_key(row)
        return 'skipped'
    new_id = _object_id_of(row)
    try:
        s3.copy_object(s3.quarantine_key(row.pk), s3.quarantine_key(new_id),
                       content_type=row.content_type,
                       content_disposition=s3.content_disposition(row.original_name or 'file'))
        copied = s3.head_size(s3.quarantine_key(new_id))
    except (ClientError, BotoCoreError) as exc:
        logger.warning('case files: copying upload %s failed (%s)', row.pk,
                       s3.describe_error(exc))
        return _refuse(row, new_id)
    if copied != row.size:
        logger.warning('case files: the copy of upload %s has %s bytes, %s declared', row.pk,
                       copied, row.size)
        return _refuse(row, new_id)
    with transaction.atomic():
        locked = (CaseFile.objects.select_for_update().filter(pk=row.pk).first())
        patient = Patient.objects.filter(pk=locked.work_order.patient_id).first() \
            if locked is not None else None
        if (locked is None or locked.removed_at is not None or locked.stored_object_id
                or locked.failed_at or patient is None
                or patient.status in (Patient.ERASED, Patient.DELETING)):
            # The object's key is the live object's once the row is linked: never delete it
            # then (a second or overlapping run).
            if not StoredObject.objects.filter(pk=new_id).exists():
                s3.delete_keys([s3.quarantine_key(new_id)])
            delete_key(row)
            return 'skipped'
        obj = StoredObject.objects.create(
            id=new_id, purpose=PURPOSE, owner_id=patient.doctor_id, uploaded_by=None,
            size=locked.size, content_type=locked.content_type,
            original_name=locked.original_name)
        locked.stored_object = obj
        locked.save(update_fields=['stored_object'])
        transaction.on_commit(lambda: delete_key(row))
        enqueue_on_commit(scan_object_task, str(obj.pk))
    logger.info('case file %s linked', row.pk)
    return 'linked'


def _refuse(row, new_id):
    """The file could not be made: the row shows `refused`, the keys are dropped."""
    changed = CaseFile.objects.filter(pk=row.pk, stored_object__isnull=True,
                                  failed_at__isnull=True).update(failed_at=timezone.now())
    if not changed or StoredObject.objects.filter(pk=new_id).exists():
        # Linked meanwhile (or already failed): the copy's key is the live object's, keep it.
        return 'skipped'
    try:
        s3.delete_keys([s3.quarantine_key(new_id)])
    except Exception as exc:  # noqa: BLE001 - the orphan sweep takes what stays
        logger.warning('case files: dropping a failed copy failed (%s)', type(exc).__name__)
    delete_key(row)
    return 'refused'


def remove(work_order, expected_version, actor, role, object_id):
    """Remove the file `object_id`: the row keeps who and when, the object is deleted
    (storage.service.delete, as the system, with the patient's code in the trace). Returns
    the locked work order. A file already removed changes nothing. Raises
    `patients.service.StaleVersion` or NotAllowed (no such file; a patient marked for
    deletion)."""
    _check_actor(actor)
    now = timezone.now()
    with transaction.atomic():
        locked = _lock(work_order, expected_version, any_stage=True)
        row = (CaseFile.objects.select_for_update(of=('self',))
               .filter(pk=object_id, work_order_id=locked.pk)
               .select_related('stored_object').first())
        if row is None:
            raise NotAllowed
        if row.removed_at is not None:
            return locked
        row.removed_at, row.removed_by_uuid, row.removed_by_role = now, actor.uuid, role[:40]
        row.save(update_fields=['removed_at', 'removed_by_uuid', 'removed_by_role'])
        obj = row.stored_object
        if obj is not None:
            code = Patient.objects.values_list('code', flat=True).get(pk=locked.patient_id)
            storage_service.delete(obj, None, code)
            DeletionTrace.objects.filter(object_id=obj.pk, patient_code='').update(
                patient_code=code)
        _bump(locked, actor, now)
    logger.info('work order %s: case file removed', locked.pk)
    return locked


# --- Showing it -----------------------------------------------------------------------

def state_of(row):
    """What staff see for `row`'s file (UPLOADING, CHECKING, REFUSED, CLEAN or DELETING)."""
    obj = row.stored_object
    if row.attached_at is None:
        return UPLOADING
    if row.failed_at is not None:
        return REFUSED
    if obj is None:
        return CHECKING
    if obj.delete_requested_at is not None:
        return DELETING
    if obj.state == StoredObject.REJECTED:
        return REFUSED
    if obj.state == StoredObject.QUARANTINE:
        return CHECKING
    return CLEAN


def staff_files(work_order):
    """The files of `work_order` staff see, oldest first: the rows with a stored object,
    not removed (completed ones: `checking` until the background step links the object, or
    `refused` if it failed). Each a `CaseFile` with `.state`."""
    rows = list(CaseFile.objects.filter(work_order_id=work_order.pk, removed_at__isnull=True,
                                        attached_at__isnull=False)
                .select_related('stored_object').order_by('attached_at', 'id'))
    for row in rows:
        row.state = state_of(row)
    return rows


def doctor_cases(patient):
    """The files the doctor may download for `patient`: for each work order (newest first)
    with clean files not being deleted, a dict with `work_order`, `service` (the product's
    public name, else the work order's code), `files` (the case study files: dicts with
    `object_id`, `name`, `size` and `attached_at`, oldest first) and `videos` (the treatment
    videos, in upload order: the same plus `label`)."""
    result = []
    for order in WorkOrder.objects.filter(patient_id=patient.pk).order_by('-created_at', '-id'):
        rows = (CaseFile.objects.filter(
            work_order_id=order.pk, removed_at__isnull=True,
            stored_object__state=StoredObject.CLEAN,
            stored_object__delete_requested_at__isnull=True)
            .select_related('stored_object').order_by('attached_at', 'id'))
        files, videos = [], []
        for row in rows:
            item = {'object_id': row.pk, 'name': row.original_name,
                    'size': row.stored_object.size, 'attached_at': row.attached_at}
            if row.kind == TREATMENT_VIDEO:
                videos.append({**item, 'label': row.label})
            else:
                files.append(item)
        if not files and not videos:
            continue
        product = resolver.product(order.product_id) if order.product_id else None
        result.append({'work_order': order, 'files': files, 'videos': videos,
                       'service': product.public_name if product is not None else order.code})
    return result
