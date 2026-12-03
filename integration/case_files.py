"""A case's files on the admin site (epic-clinical-ops 11.14; mytp_core 0.51.0, resource
`case_file`, area `work_orders`): staff attach the case study files of a work order of any
category, which the doctor downloads from the patient file (case_files.service). The bytes
go straight from the staff browser to the region's bucket (a presigned single PUT); this
route only starts and completes the upload.

The record is the work order (its UUID is the `object_id`, its version the record's
version), as for `case_records`.

`GET /api/v1/remote/case-files?id=<work order uuid>` (integration.remote.remote_read, logged
first): `files`, each `{object_id, kind, name, state, size, attached_at, label}` (`state` checking, refused,
clean or deleting; a file started and not completed is not listed). The three write names
are in the answer as null (a role's fields include its writable names).

`POST` to the same route (integration.remote.remote_write; idempotent, versioned): `changes`
exactly one of `{"start_upload": {"size", "content_type", "kind", "name", "label"}}` (the answer's `upload` carries
the object's uuid and the presigned PUT URL, valid 15 minutes: the one write answer with a
URL, replayed from the stored answer for the same key until it expires),
`{"complete_upload": "<object uuid>"}` and `{"remove": "<object uuid>"}`. `update` is a thin
adapter (AD-15) over `case_files.service` as `admin_actor(<staff uuid>)`. Anything the service
refuses (a case that takes no files, a missing object, a wrong size) is answered as a 409
`stale_version`, as the other work-order writes are.

No patient name or data in an answer or a log line, and no file name in a log line (AD-23);
the files' names are in the read's answer only, for staff.
"""
import logging
import uuid

from mytp_core import access
from mytp_core.contracts import utc_text
from patients import service as patients_service
from patients.models import WorkOrder
from case_files import service as case_files_service

from .remote import RecordGone, Refused, StaleVersion

logger = logging.getLogger(__name__)

RESOURCE = access.CASE_FILE
# The names a role may write; the answer carries them as null (they are among the role's
# fields, which the answer keeps exactly).
WRITE_NAMES = ('start_upload', 'complete_upload', 'remove')


def load(object_id=None):
    """The work order `object_id`, or None (none named, not a UUID, or no such case)."""
    if object_id is None:
        return None
    try:
        pk = uuid.UUID(str(object_id))
    except ValueError:
        return None
    return WorkOrder.objects.filter(pk=pk).first()


def version(work_order):
    return work_order.version


def assignee(work_order):
    """The assigned admin user's UUID (text), or None: the `assigned` scope's check."""
    return str(work_order.assignee_uuid) if work_order.assignee_uuid else None


def _time(value):
    return utc_text(value)


def build(work_order, upload=None, files=True):
    """Every field of the resource, JSON-ready (the contract's `CaseFileData`). `files`
    False (a write's answer) leaves the list null; `upload` is set only by a start."""
    data = {name: None for name in WRITE_NAMES}
    data['files'] = None
    data['upload'] = upload
    if files:
        data['files'] = [
            {'object_id': str(row.pk), 'kind': row.kind, 'name': row.original_name,
             'state': row.state, 'size': row.size, 'attached_at': _time(row.attached_at),
             'label': row.label or None}
            for row in case_files_service.staff_files(work_order)]
    return data


def update(object_id, expected_version, changes, *, actor, role, answer):
    """Apply a remote write's `changes` (exactly one of the three, already checked by the
    contract and the role's writable fields) to the work order `object_id` as `actor`
    (`subscriptions.service.admin_actor`) with the token's `role`, in the caller's
    transaction: one `case_files.service` call. `answer` is a dict that receives the start's
    `upload`. Returns the work order; RecordGone when it does not exist; StaleVersion when
    the version moved on or the service refuses (nothing changed). StorageNotConfigured
    and BucketUnreadable go up to the view."""
    work_order = load(object_id)
    if work_order is None:
        raise RecordGone(object_id)
    try:
        if 'start_upload' in changes:
            asked = changes['start_upload']
            locked, row, url, expires_at = case_files_service.start(
                work_order, expected_version, actor, role, asked['size'],
                asked['content_type'], asked['kind'], asked['name'],
                asked.get('label'))
            answer['upload'] = {'object_id': str(row.pk), 'url': url,
                                'expires_at': _time(expires_at)}
            return locked
        if 'complete_upload' in changes:
            return case_files_service.complete(work_order, expected_version, actor, role,
                                        changes['complete_upload'])
        return case_files_service.remove(work_order, expected_version, actor, role,
                                  changes['remove'])
    except patients_service.StaleVersion as stale:
        raise StaleVersion(stale.current) from None
    except case_files_service.FileRefused as refusal:
        logger.info('work order %s: case file write refused', work_order.pk)
        raise Refused(refusal.message) from None
    except case_files_service.NotAllowed:
        logger.info('work order %s: case file write refused', work_order.pk)
        work_order.refresh_from_db()
        raise StaleVersion(work_order.version) from None
