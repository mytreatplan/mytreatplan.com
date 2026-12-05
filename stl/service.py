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
- `complete`: the object must be in the bucket at the declared size (HeadObject); the row is
  marked completed (listed as `checking`) and the version + 1 (no stage change, no event), and
  the rest runs in the background (`finish`, 11.4, as 11.14's case files): the server-side
  copy, the `StoredObject` (quarantine, `owner` the patient's doctor so that account erasure
  releases it, `uploaded_by` null) and its scan, enqueued after commit as for every upload. A
  failed copy leaves the row `refused`. A second `complete` of the same file changes nothing.
  A wrong size deletes the object from the bucket;
- `set_link` (11.4): the work order's third-party download link (`CaseStlLink`), in a stage
  that takes files; clearing it (the empty text) in any stage. The version + 1;
- `remove`: any stage (the version and the category only); the row keeps who removed it and when (`removed_at`); the object goes through
  `storage.service.delete(obj, None, patient.code)` (trace actor `system`). The version + 1.

Only a `tps_in_house` work order in `ALLOWED_STAGES` takes files (`NotAllowed` otherwise:
the remote answer is a 409). A file started and never completed has no object: it is never
listed or offered; the bucket's orphan sweep removes its bytes (storage.sweep, a day), and
`start` drops the work order's stale rows. A linked object stays in use (`in_use`).

Nothing here logs a file name, a key or a URL (AD-23); files have no name at all.
"""
import logging
import uuid
from datetime import timedelta

from django.db import transaction
from pydantic import ValidationError
from django.utils import timezone

from catalogue import resolver
from catalogue.models import Product
from mytp_core import stages
from mytp_core.contracts import CASE_STL_LINK_MAX, CaseStlChanges
from mytp_core.tasks import enqueue_on_commit
from patients import service as patients_service
from patients.models import Patient, WorkOrder
from storage import purposes, s3
from storage import service as storage_service
from storage.models import DeletionTrace, StoredObject
from storage.tasks import scan_object_task

from .models import CaseStlFile, CaseStlLink
from .tasks import finish_stl_task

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
    if Patient.objects.filter(pk=locked.patient_id, status=Patient.DELETING).exists():
        # A patient marked for deletion is read-only for staff too (epic-case-lifecycle 10.7):
        # no new file and no removal.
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
    """Complete the upload of the file `object_id`: check the bytes are in the bucket at the
    declared size and mark the row completed (listed as `checking`); the copy, the object and
    the scan follow in the background (`finish`). Returns the locked work order at once. A file
    already completed changes nothing (no new version). Raises
    `patients.service.StaleVersion`, NotAllowed (no such file, removed, not an in-house case or
    a stage that takes files, no object in the bucket, or one of another size: that one is
    deleted from the bucket), NotConfigured or BucketUnreadable."""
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
        row.attached_at = now
        row.completed_by_uuid, row.completed_by_role = actor.uuid, role[:40]
        row.save(update_fields=['attached_at', 'completed_by_uuid', 'completed_by_role'])
        _bump(locked, actor, now)
        enqueue_on_commit(finish_stl_task, str(row.pk))
    logger.info('work order %s: STL file completed', locked.pk)
    return locked


def _object_id_of(row):
    """The stored object's UUID for `row`: fixed by the row, so a repeated run copies to the
    same key."""
    return uuid.uuid5(row.pk, 'case-stl-object')


def finish(row_id):
    """The background step of `complete`: copy the upload key to the file's own object key
    (a new UUID the presigned PUT never names, so a later PUT changes nothing), check the
    copy's size, then create the `StoredObject` (quarantine, owner the doctor), enqueue its
    scan and drop the upload key. A failed copy or a copy of another size sets `failed_at` (the
    row shows `refused`). Returns 'linked', 'skipped' (gone, removed, refused or linked
    already: nothing is done) or 'refused'. Safe to run again."""
    from botocore.exceptions import BotoCoreError, ClientError
    row = CaseStlFile.objects.filter(pk=row_id).first()
    if row is None or row.stored_object_id is not None or row.failed_at is not None:
        return 'skipped'
    if row.removed_at is not None or row.attached_at is None:
        if row.removed_at is not None:
            _delete_key(row)
        return 'skipped'
    new_id = _object_id_of(row)
    try:
        s3.copy_object(s3.quarantine_key(row.pk), s3.quarantine_key(new_id))
        copied = s3.head_size(s3.quarantine_key(new_id))
    except (ClientError, BotoCoreError) as exc:
        logger.warning('stl: copying upload %s failed (%s)', row.pk, s3.describe_error(exc))
        return _refuse(row, new_id)
    if copied != row.size:
        logger.warning('stl: the copy of upload %s has %s bytes, %s declared', row.pk, copied,
                       row.size)
        return _refuse(row, new_id)
    with transaction.atomic():
        locked = CaseStlFile.objects.select_for_update().filter(pk=row.pk).first()
        patient = Patient.objects.filter(pk=locked.work_order.patient_id).first() \
            if locked is not None else None
        if (locked is None or locked.removed_at is not None or locked.stored_object_id
                or locked.failed_at or patient is None
                or patient.status in (Patient.ERASED, Patient.DELETING)):
            # The object's key is the live object's once the row is linked: never delete it
            # then (a second or overlapping run).
            if not StoredObject.objects.filter(pk=new_id).exists():
                s3.delete_keys([s3.quarantine_key(new_id)])
            _delete_key(row)
            return 'skipped'
        obj = StoredObject.objects.create(
            id=new_id, purpose=PURPOSE, owner_id=patient.doctor_id, uploaded_by=None,
            size=locked.size, content_type=locked.content_type,
            original_name=_original_name(locked))
        locked.stored_object = obj
        locked.save(update_fields=['stored_object'])
        transaction.on_commit(lambda: _delete_key(row))
        enqueue_on_commit(scan_object_task, str(obj.pk))
    logger.info('stl file %s linked', row.pk)
    return 'linked'


def _refuse(row, new_id):
    """The file could not be made: the row shows `refused`, the keys are dropped."""
    changed = CaseStlFile.objects.filter(pk=row.pk, stored_object__isnull=True,
                                  failed_at__isnull=True).update(failed_at=timezone.now())
    if not changed or StoredObject.objects.filter(pk=new_id).exists():
        # Linked meanwhile (or already failed): the copy's key is the live object's, keep it.
        return 'skipped'
    try:
        s3.delete_keys([s3.quarantine_key(new_id)])
    except Exception as exc:  # noqa: BLE001 - the orphan sweep takes what stays
        logger.warning('stl: dropping a failed copy failed (%s)', type(exc).__name__)
    _delete_key(row)
    return 'refused'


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
    """The files of `work_order` staff see, oldest first: the completed rows, not removed
    (`checking` until the background step links the object, `refused` if it failed;
    `uploading` ones are not listed). Each a `CaseStlFile` with `.state`."""
    rows = list(CaseStlFile.objects.filter(work_order_id=work_order.pk,
                                           removed_at__isnull=True,
                                           attached_at__isnull=False)
                .select_related('stored_object').order_by('attached_at', 'id'))
    for row in rows:
        row.state = state_of(row)
    return rows


class BadLink(Exception):
    """The link is not an https link of at most CASE_STL_LINK_MAX characters with a host and no
    credentials (mytp_core checks it too: this is the portal's own check, decision 3a)."""


def checked_link(value):
    """`value` (stripped) when it is an acceptable link, else BadLink; '' stays ''."""
    value = value.strip() if isinstance(value, str) else value
    if not isinstance(value, str) or len(value) > CASE_STL_LINK_MAX:
        raise BadLink
    if value == '':
        return ''
    try:
        return CaseStlChanges.model_validate({'set_link': value}).set_link
    except ValidationError:
        raise BadLink from None


def link_of(work_order):
    """The work order's third-party download link, or '' when there is none."""
    return (CaseStlLink.objects.filter(work_order_id=work_order.pk)
            .values_list('url', flat=True).first() or '')


def set_link(work_order, expected_version, actor, role, url):
    """Set (or, with '', clear) the work order's third-party link. A link needs an in-house
    case in a stage that takes files; clearing needs the category only. The version + 1.
    Returns the locked work order. Raises `patients.service.StaleVersion`, NotAllowed (not an
    in-house case, a stage that takes no files, a patient marked for deletion) or BadLink."""
    _check_actor(actor)
    url = checked_link(url)
    now = timezone.now()
    with transaction.atomic():
        locked = _lock(work_order, expected_version, any_stage=url == '')
        if url:
            CaseStlLink.objects.update_or_create(
                work_order_id=locked.pk,
                defaults={'url': url, 'set_at': now, 'set_by_uuid': actor.uuid,
                          'set_by_role': role[:40]})
        else:
            CaseStlLink.objects.filter(work_order_id=locked.pk).delete()
        _bump(locked, actor, now)
    logger.info('work order %s: STL link %s', locked.pk, 'set' if url else 'cleared')
    return locked


def approved_cases(patient):
    """The STL files the doctor may download for `patient`: for each `approved` in-house
    work order (newest first) that has clean files not being deleted, a dict with
    `work_order`, `service` (the product's public name, else the work order's code), `files`
    (dicts with `object_id`, `size` and `attached_at`, oldest first) and `link` (the third-party
    link, '' when none). A case with a link and no clean file is listed too."""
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
        link = link_of(order)
        if not files and not link:
            continue
        product = resolver.product(order.product_id)
        result.append({'work_order': order, 'files': files, 'link': link,
                       'service': product.public_name if product is not None else order.code})
    return result
