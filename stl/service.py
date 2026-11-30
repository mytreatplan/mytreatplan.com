"""The STL files of an in-house case (epic-case-lifecycle 10.9, L8, AD-9, AD-19).

The storage purpose `case_stl` (registered in StlConfig.ready): no portal user uploads it
(`can_upload` is False: `/storage/sign/` refuses it); only the doctor downloads, and only
the clean files of an `approved` in-house case of their own patient (`can_download`).

Staff (the admin site, over the signed remote resource `case_stl`, integration.case_stl)
attach the files straight to the region's bucket, in three writes, each under the work
order's lock at its `expected_version`:

- `start`: a `CaseStlFile` row (`uploading`: `attached_at` null, no stored object yet) and a presigned single PUT
  (`storage.s3.presign_put`, 15 minutes, bound to the size and content type) for a new
  `quarantine/<uuid>` key. The version is not changed;
- `complete`: the object must be in the bucket at the declared size (HeadObject); the
  `StoredObject` is created (quarantine, `owner` the patient's doctor so that account
  erasure releases it, `uploaded_by` null), linked, and its scan enqueued after commit, as
  for every upload. The version + 1 (no stage change, no event). A second `complete` of the
  same file changes nothing. A wrong size deletes the object from the bucket;
- `remove`: any stage (the version and the category only); the row keeps who removed it and when (`removed_at`); the object goes through
  `storage.service.delete(obj, None, patient.code)` (trace actor `system`). The version + 1.

Only a `tps_in_house` work order in `ALLOWED_STAGES` takes files (`NotAllowed` otherwise:
the remote answer is a 409). A file started and never completed has no object: it is never
listed or offered; the bucket's orphan sweep removes its bytes (storage.sweep, a day), and
`start` drops the work order's stale rows. A linked object stays in use (`in_use`).

Nothing here logs a file name, a key or a URL (AD-23); files have no name at all.
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from catalogue import resolver
from catalogue.models import Product
from mytp_core import stages
from mytp_core.tasks import enqueue_on_commit
from patients import service as patients_service
from patients.models import Patient, WorkOrder
from storage import purposes, s3
from storage import service as storage_service
from storage.models import DeletionTrace, StoredObject
from storage.tasks import scan_object_task

from .models import CaseStlFile

logger = logging.getLogger(__name__)

PURPOSE = 'case_stl'
MAX_SIZE = purposes.MAX_SCANNED_SIZE
# A linked object has an owner from the moment it exists, so the sweep's unclaimed rule is a
# safety net only (an object made without its owner would be removed).
UNCLAIMED_AFTER = timedelta(hours=6)
# Stages that take files (decision 2026-11-29).
ALLOWED_STAGES = (stages.IN_DEVELOPMENT, stages.PENDING_REVIEW, stages.PENDING_APPROVAL,
                  stages.APPROVED)
MAX_FILES = 200
# A started upload not completed this long after is dropped by the next `start`.
STALE_UPLOAD_AFTER = timedelta(days=1)
# The access reason of the doctor's download (the RemoteAccess row).
DOWNLOAD_REASON = 'stl_download'
# The type of a start that gives none.
DEFAULT_TYPE = 'application/octet-stream'

# What staff see for a file (mytp_core.contracts.CASE_STL_STATES).
UPLOADING = 'uploading'
CHECKING = 'checking'
REFUSED = 'refused'
CLEAN = 'clean'
DELETING = 'deleting'

# The extension a download is saved with, from the declared type; the original file name
# is never kept, so a type without an entry saves as the bare object UUID.
_EXTENSIONS = {'model/stl': 'stl', 'application/sla': 'stl', 'application/vnd.ms-pki.stl': 'stl',
               'application/x-stl': 'stl', 'model/3mf': '3mf', 'application/zip': 'zip',
               'application/x-zip-compressed': 'zip'}


class NotAllowed(Exception):
    """The write cannot apply: not an in-house case, a stage that takes no files, no such
    file, no object in the bucket, a wrong size, too many files. Nothing changed."""


class NotConfigured(RuntimeError):
    """A STORAGE_* setting the bucket needs is empty."""


class BucketUnreadable(RuntimeError):
    """The bucket could not be read (S3 failed): the write may be tried again."""


# --- The purpose ----------------------------------------------------------------------

def can_upload(user):
    """No portal user uploads STL files: staff do, over the signed remote resource."""
    return False


def is_in_house(work_order):
    product = resolver.product(work_order.product_id) if work_order.product_id else None
    return product is not None and product.category == Product.TPS_IN_HOUSE


def can_download(user, obj):
    """The patient's own doctor, and only on an `approved` in-house work order, for a file
    staff have not removed (the caller, `storage.purposes.may_download`, has already
    required a clean object)."""
    row = (CaseStlFile.objects.filter(stored_object_id=obj.pk, removed_at__isnull=True)
           .select_related('work_order__patient').first())
    if row is None:
        return False
    work_order = row.work_order
    patient = work_order.patient
    return (work_order.stage == stages.APPROVED and patient.doctor_id == user.pk
            and patient.status != Patient.ERASED and is_in_house(work_order))


def in_use(obj):
    return CaseStlFile.objects.filter(stored_object=obj).exists()


def register():
    purposes.register(PURPOSE, can_upload, can_download, max_size=MAX_SIZE,
                      unclaimed_after=UNCLAIMED_AFTER, in_use=in_use)


# --- Staff writes ---------------------------------------------------------------------

def _check_actor(actor):
    if getattr(actor, 'type', None) != 'admin' or getattr(actor, 'uuid', None) is None:
        raise patients_service.InvalidActor('the STL files are changed by an admin user')


def _lock(work_order, expected_version, any_stage=False):
    """The work order under its lock at `expected_version` (else
    `patients.service.StaleVersion`), still an in-house case in a stage that takes files
    (else NotAllowed; `any_stage`: the category only, for a removal)."""
    locked = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
    if locked.version != expected_version:
        raise patients_service.StaleVersion(locked.version)
    if (not any_stage and locked.stage not in ALLOWED_STAGES) or not is_in_house(locked):
        raise NotAllowed
    if not any_stage and Patient.objects.filter(pk=locked.patient_id,
                                                status=Patient.DELETING).exists():
        # A patient marked for deletion takes no new file (epic-case-lifecycle 10.7).
        raise NotAllowed
    return locked


def _bump(locked, actor, now):
    locked.version += 1
    locked.actor_type, locked.actor_uuid = actor.type, actor.uuid
    locked.updated_at = now
    locked.save(update_fields=['version', 'actor_type', 'actor_uuid', 'updated_at'])


def start(work_order, expected_version, actor, role, size, content_type, extension=''):
    """Start the upload of one file: returns `(work_order, row, url, expires_at)`, `url` a
    presigned PUT for `size` bytes of `content_type` (15 minutes). Raises
    `patients.service.StaleVersion`, NotAllowed (not an in-house case or a stage that takes
    files, a size outside 1 byte to MAX_SIZE, a malformed type, MAX_FILES reached) or
    NotConfigured. Changes no version."""
    _check_actor(actor)
    if (missing := s3.missing_setting()):
        raise NotConfigured(f'{missing} is not set')
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= MAX_SIZE:
        raise NotAllowed
    try:
        content_type = s3.content_type_of({'contentType': content_type}) or DEFAULT_TYPE
    except s3.BadSignRequest:
        raise NotAllowed from None
    extension = (extension or '')[:10]
    now = timezone.now()
    with transaction.atomic():
        locked = _lock(work_order, expected_version)
        CaseStlFile.objects.filter(work_order_id=locked.pk, attached_at__isnull=True,
                                   removed_at__isnull=True,
                                   started_at__lt=now - STALE_UPLOAD_AFTER).delete()
        if CaseStlFile.objects.filter(work_order_id=locked.pk,
                                      removed_at__isnull=True).count() >= MAX_FILES:
            raise NotAllowed
        row = CaseStlFile.objects.create(
            id=s3.new_object_id(), work_order=locked, size=size, content_type=content_type,
            extension=extension, started_at=now, started_by_uuid=actor.uuid, started_by_role=role[:40])
        url = s3.presign_put(s3.quarantine_key(row.pk), size, content_type)
        expires_at = now + timedelta(seconds=s3.SIGNED_URL_EXPIRES)
    logger.info('work order %s: STL upload started', locked.pk)
    return locked, row, url, expires_at


def _bucket_size(row):
    """The bytes the bucket holds for `row`'s key, or None when there is no object."""
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        return s3.head_size(s3.quarantine_key(row.pk))
    except ClientError as exc:
        if s3.is_not_found(exc):
            return None
        logger.warning('stl: HeadObject failed for %s (%s)', row.pk, s3.describe_error(exc))
        raise BucketUnreadable from None
    except BotoCoreError as exc:
        logger.warning('stl: HeadObject failed for %s (%s)', row.pk, type(exc).__name__)
        raise BucketUnreadable from None


def _delete_key(row):
    """Delete the row's upload key (`quarantine/<row id>`, which holds no stored object)."""
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        s3.delete_keys([s3.quarantine_key(row.pk)])
    except (ClientError, BotoCoreError) as exc:
        # The object stays until the orphan sweep removes it; it has no row, so it is
        # never served.
        logger.warning('stl: deleting %s failed (%s)', row.pk, s3.describe_error(exc))


def _original_name(row):
    if row.extension:
        return f'file.{row.extension}'
    extension = _EXTENSIONS.get(row.content_type.split(';', 1)[0].strip().lower())
    return f'file.{extension}' if extension else ''


def complete(work_order, expected_version, actor, role, object_id):
    """Complete the upload of the file `object_id`: link the stored object and enqueue its
    scan. Returns the locked work order. A file already completed changes nothing (no new
    version). Raises `patients.service.StaleVersion`, NotAllowed (no such file, removed,
    not an in-house case or a stage that takes files, no object in the bucket, or one of
    another size: that one is deleted from the bucket), NotConfigured or BucketUnreadable."""
    from botocore.exceptions import BotoCoreError, ClientError
    _check_actor(actor)
    if (missing := s3.missing_setting()):
        raise NotConfigured(f'{missing} is not set')
    row = CaseStlFile.objects.filter(pk=object_id, work_order_id=work_order.pk).first()
    if row is None or row.removed_at is not None:
        raise NotAllowed
    held = _bucket_size(row) if row.attached_at is None else None
    now = timezone.now()
    with transaction.atomic():
        locked = _lock(work_order, expected_version)
        row = (CaseStlFile.objects.select_for_update()
               .filter(pk=object_id, work_order_id=locked.pk, removed_at__isnull=True).first())
        if row is None:
            raise NotAllowed
        if row.attached_at is not None:
            return locked
        if held is None:
            raise NotAllowed
        if held != row.size:
            logger.warning('stl: upload %s has %s bytes, %s declared; deleted', row.pk, held,
                           row.size)
            _delete_key(row)
            raise NotAllowed
        patient = Patient.objects.get(pk=locked.patient_id)
        if patient.status in (Patient.ERASED, Patient.DELETING):
            raise NotAllowed
        # The presigned PUT stays usable for its 15 minutes: the bytes are copied to the
        # stored object's own key (a new UUID the PUT never names) and the upload key is
        # deleted once this commits, so a later PUT cannot change what is scanned.
        object_id = s3.new_object_id()
        try:
            s3.copy_object(s3.quarantine_key(row.pk), s3.quarantine_key(object_id))
        except (ClientError, BotoCoreError) as exc:
            logger.warning('stl: copying upload %s failed (%s)', row.pk,
                           s3.describe_error(exc))
            raise BucketUnreadable from None
        obj = StoredObject.objects.create(
            id=object_id, purpose=PURPOSE, owner_id=patient.doctor_id, uploaded_by=None,
            size=row.size, content_type=row.content_type, original_name=_original_name(row))
        row.stored_object = obj
        row.attached_at = now
        row.completed_by_uuid, row.completed_by_role = actor.uuid, role[:40]
        row.save(update_fields=['stored_object', 'attached_at', 'completed_by_uuid',
                                'completed_by_role'])
        _bump(locked, actor, now)
        transaction.on_commit(lambda: _delete_key(row))
        # The virus scan, once the row is committed; only the object's UUID goes into it.
        enqueue_on_commit(scan_object_task, str(obj.pk))
    logger.info('work order %s: STL file attached', locked.pk)
    return locked


def remove(work_order, expected_version, actor, role, object_id):
    """Remove the file `object_id`: the row keeps who and when, the object is deleted
    (storage.service.delete, as the system, with the patient's code in the trace). Returns
    the locked work order. A file already removed changes nothing. Raises
    `patients.service.StaleVersion` or NotAllowed (no such file, not an in-house case or a
    stage that takes files)."""
    _check_actor(actor)
    now = timezone.now()
    with transaction.atomic():
        locked = _lock(work_order, expected_version, any_stage=True)
        row = (CaseStlFile.objects.select_for_update(of=('self',))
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
            # A rejected object already has the scan's system trace (no patient code).
            DeletionTrace.objects.filter(object_id=obj.pk, patient_code='').update(
                patient_code=code)
        _bump(locked, actor, now)
    logger.info('work order %s: STL file removed', locked.pk)
    return locked


# --- Showing it -----------------------------------------------------------------------

def state_of(row):
    """What staff see for `row`'s file (UPLOADING, CHECKING, REFUSED, CLEAN or DELETING)."""
    obj = row.stored_object
    if row.attached_at is None:
        return UPLOADING
    if obj.delete_requested_at is not None:
        return DELETING
    if obj.state == StoredObject.REJECTED:
        return REFUSED
    if obj.state == StoredObject.QUARANTINE:
        return CHECKING
    return CLEAN


def staff_files(work_order):
    """The files of `work_order` staff see, oldest first: the rows with a stored object,
    not removed (`uploading` ones are not listed). Each a `CaseStlFile` with `.state`."""
    rows = list(CaseStlFile.objects.filter(work_order_id=work_order.pk,
                                           removed_at__isnull=True,
                                           attached_at__isnull=False,
                                           stored_object__isnull=False)
                .select_related('stored_object').order_by('attached_at', 'id'))
    for row in rows:
        row.state = state_of(row)
    return rows


def approved_cases(patient):
    """The STL files the doctor may download for `patient`: for each `approved` in-house
    work order (newest first) that has clean files not being deleted, a dict with
    `work_order`, `service` (the product's public name, else the work order's code) and
    `files` (dicts with `object_id`, `size` and `attached_at`, oldest first)."""
    result = []
    orders = WorkOrder.objects.filter(patient_id=patient.pk, stage=stages.APPROVED).order_by(
        '-created_at', '-id')
    for order in orders:
        if not is_in_house(order):
            continue
        rows = (CaseStlFile.objects.filter(
            work_order_id=order.pk, removed_at__isnull=True,
            stored_object__state=StoredObject.CLEAN,
            stored_object__delete_requested_at__isnull=True)
            .select_related('stored_object').order_by('attached_at', 'id'))
        files = [{'object_id': row.pk, 'size': row.stored_object.size,
                  'attached_at': row.attached_at} for row in rows]
        if not files:
            continue
        product = resolver.product(order.product_id)
        result.append({'work_order': order, 'files': files,
                       'service': product.public_name if product is not None else order.code})
    return result
