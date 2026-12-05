"""A case's STL files on the admin site (epic-case-lifecycle 10.9; mytp_core 0.38.0,
resource `case_stl`, area `work_orders`): staff attach the STL files of an in-house case,
which the doctor downloads once the case is approved (stl.service). The bytes go straight
from the staff browser to the region's bucket (a presigned single PUT); this route only
starts and completes the upload.

The record is the work order (its UUID is the `object_id`, its version the record's
version), as for `case_records`.

`GET /api/v1/remote/case-stl?id=<work order uuid>` (integration.remote.remote_read, logged
first): `files`, each `{object_id, state, size, attached_at}` (`state` checking, refused,
clean or deleting; a file started and not completed is not listed). The write names
are in the answer as null (a role's fields include its writable names).

`POST` to the same route (integration.remote.remote_write; idempotent, versioned): `changes`
exactly one of `{"start_upload": {"size", "content_type"}}` (the answer's `upload` carries
the object's uuid and the presigned PUT URL, valid 15 minutes: the one write answer with a
URL, replayed from the stored answer for the same key until it expires),
`{"complete_upload": "<object uuid>"}` (answers at once; the copy and the scan run in the
background, `stl.service.finish`), `{"remove": "<object uuid>"}` and, from 0.61.0 (11.4),
`{"set_link": "<https link>"}` (the work order's third-party download link; the empty text
clears it). `download_link` is in a read and in every answer (null when none). `update` is a thin
adapter (AD-15) over `stl.service` as `admin_actor(<staff uuid>)`. Anything the service
refuses (a case that takes no files, a missing object, a wrong size) is answered as a 409
`stale_version`, as the other work-order writes are.

No patient name or data and no file name in an answer or a log line (AD-23).
"""
import logging
import uuid

from mytp_core import access
from mytp_core.contracts import utc_text
from patients import service as patients_service
from patients.models import WorkOrder
from stl import service as stl_service

from .remote import RecordGone, StaleVersion

logger = logging.getLogger(__name__)

RESOURCE = access.CASE_STL
# The names a role may write; the answer carries them as null (they are among the role's
# fields, which the answer keeps exactly).
WRITE_NAMES = ('start_upload', 'complete_upload', 'remove', 'set_link')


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
    """Every field of the resource, JSON-ready (the contract's `CaseStlData`). `files`
    False (a write's answer) leaves the list null; `upload` is set only by a start."""
    data = {name: None for name in WRITE_NAMES}
    data['files'] = None
    data['upload'] = upload
    # The third-party link (0.61.0): in a read and in every answer, null when there is none.
    data['download_link'] = stl_service.link_of(work_order) or None
    if files:
        data['files'] = [
            {'object_id': str(row.pk), 'state': row.state, 'size': row.size,
             'attached_at': _time(row.attached_at)}
            for row in stl_service.staff_files(work_order)]
    return data


def update(object_id, expected_version, changes, *, actor, role, answer):
    """Apply a remote write's `changes` (exactly one of the three, already checked by the
    contract and the role's writable fields) to the work order `object_id` as `actor`
    (`subscriptions.service.admin_actor`) with the token's `role`, in the caller's
    transaction: one `stl.service` call. `answer` is a dict that receives the start's
    `upload`. Returns the work order; RecordGone when it does not exist; StaleVersion when
    the version moved on or the service refuses (nothing changed). StorageNotConfigured
    and BucketUnreadable go up to the view."""
    work_order = load(object_id)
    if work_order is None:
        raise RecordGone(object_id)
    try:
        if 'start_upload' in changes:
            asked = changes['start_upload']
            locked, row, url, expires_at = stl_service.start(
                work_order, expected_version, actor, role, asked['size'],
                asked['content_type'], asked.get('extension') or '')
            answer['upload'] = {'object_id': str(row.pk), 'url': url,
                                'expires_at': _time(expires_at)}
            return locked
        if 'complete_upload' in changes:
            return stl_service.complete(work_order, expected_version, actor, role,
                                        changes['complete_upload'])
        if 'set_link' in changes:
            return stl_service.set_link(work_order, expected_version, actor, role,
                                        changes['set_link'])
        return stl_service.remove(work_order, expected_version, actor, role,
                                  changes['remove'])
    except patients_service.StaleVersion as stale:
        raise StaleVersion(stale.current) from None
    except (stl_service.NotAllowed, stl_service.BadLink):
        logger.info('work order %s: STL write refused', work_order.pk)
        work_order.refresh_from_db()
        raise StaleVersion(work_order.version) from None
