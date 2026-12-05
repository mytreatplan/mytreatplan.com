"""A case's records file on the admin site (epic-case-lifecycle 10.6; mytp_core 0.37.0,
resource `case_records`, area `work_orders`): staff download the scanned file the doctor
uploaded (10.5) to send it to the maker, and mark it uploaded to the maker; the region
deletes the file 7 days after the mark (records.service.delete_due, AD-19).

The record is the work order (its UUID is the `object_id`, its version the record's
version); only a work order with a records row is one (else 404).

`GET /api/v1/remote/case-records?id=<work order uuid>` (integration.remote.remote_read, the
read logged first): the file's `state` (`CASE_RECORDS_STATES`), `uploaded_to_maker`,
`marked_at`, `delete_after` and, for a clean file not being deleted, a `download_url`
valid until `expires_at` (5 minutes at most). The URL is made by
`storage.service.staff_download_url` (`read_build`), after the read's own log row: it
records the download (actor ADMIN, the staff UUID and role, the staff's reason) and
commits it before presigning (AD-9; no record, no URL: 503 `access_log_unavailable`). The
browser saves the file as `<object uuid>.<extension>`.

Since 0.61.0 (epic-clinical-ops 11.4) a read is a download only when it carries a reason
(`&reason=upload_to_maker|specialist_review|other`, and for `other` `&reason_text=<1 to 40
characters>`; `mytp_core.contracts.case_records_reason`): the stored reason
(`upload_to_maker`, `specialist_review` or `other: <text>`) is the access reason of both
rows, the read's and the download's. A read without a reason answers the state and the dates
and never a URL, so the admin's card can show the state without logging a download. A reason
that is not valid is answered 404 (logged refused, reason `context`, as 11.5's maker login).

`POST` to the same route (integration.remote.remote_write): `{"uploaded_to_maker": true}`
for the work order the request's `object_id` names, at its `expected_version`. `update` is
a thin adapter (AD-15) over `records.service.mark_uploaded` as `admin_actor(<staff
uuid>)`. A mark before Records complete or without a clean file is answered 409
`stale_version` with the current version (nothing stored), as the work-order moves are;
a row already marked answers its current state. A write's answer never carries a URL
(`build`): the stored answer of an idempotent write is replayed later.

No patient name or data and no file name in an answer or a log line (AD-23).
"""
import logging
import uuid
from datetime import timedelta

from django.utils import timezone

from mytp_core import access
from mytp_core.contracts import case_records_reason, utc_text
from mytp_core.interface import remote_actor
from patients import service as patients_service
from patients.models import WorkOrder
from records import service as records_service
from records.models import CaseRecords
from storage import s3
from storage import service as storage_service
from storage.models import StoredObject

from .remote import RecordGone, StaleVersion

logger = logging.getLogger(__name__)

RESOURCE = access.CASE_RECORDS

# The file's state (mytp_core.contracts.CASE_RECORDS_STATES).
CHECKING = 'checking'
REFUSED = 'refused'
CLEAN = 'clean'
DELETING = 'deleting'
DELETED = 'deleted'
NONE = 'none'


def load(object_id=None):
    """The work order `object_id` when it has a records row, or None (none named, not a
    UUID, no such case or no records)."""
    if object_id is None:
        return None
    try:
        pk = uuid.UUID(str(object_id))
    except ValueError:
        return None
    return WorkOrder.objects.filter(pk=pk, records__isnull=False).first()


def version(work_order):
    return work_order.version


def assignee(work_order):
    """The assigned admin user's UUID (text), or None: the `assigned` scope's check."""
    return str(work_order.assignee_uuid) if work_order.assignee_uuid else None


def _row(work_order):
    return (CaseRecords.objects.filter(work_order_id=work_order.pk)
            .select_related('stored_object').get())


def state(row):
    """The file's state: DELETED once the job deleted it (or the mark outlived the
    object), DELETING while its deletion is asked, NONE without a file, else the scan's."""
    obj = row.stored_object
    if row.deleted_at is not None or (obj is None and row.marked_at is not None):
        return DELETED
    if obj is None:
        return NONE
    if obj.delete_requested_at is not None:
        return DELETING
    if obj.state == StoredObject.REJECTED:
        return REFUSED
    if obj.state == StoredObject.QUARANTINE:
        return CHECKING
    return CLEAN


def _time(value):
    return utc_text(value) if value is not None else None


def _data(row, url=None, expires_at=None):
    return {
        'download_url': url,
        'expires_at': _time(expires_at) if url else None,
        'state': state(row),
        'uploaded_to_maker': row.marked_at is not None,
        'marked_at': _time(row.marked_at),
        'marked_by_role': row.marked_by_role or None,
        'delete_after': _time(records_service.delete_after(row)),
    }


def build(work_order):
    """Every field of the resource without a URL (a write's answer, which is stored)."""
    return _data(_row(work_order))


def asked_reason(request):
    """The reason the call claims, for a refused row: the `reason` code cut to 50 characters
    (never the free text), '' when none."""
    return (request.GET.get('reason') or '')[:50]


def stored_reason(request):
    """The access reason the call's `reason` and `reason_text` make (`case_records_reason`),
    None when they are not valid; the empty text when the call asks for no download."""
    reason = request.GET.get('reason')
    if reason is None:
        return ''
    return case_records_reason(reason, request.GET.get('reason_text'))


def read_build(request, reason=None):
    """The `build` of a read: every field, with a fresh download URL for a clean file only
    when the call has a stored `reason` (`stored_reason`; `storage.service.staff_download_url`
    records the download first). Called by remote_read only after the read is logged.
    AccessRecordFailed and NotConfigured go up to the view."""
    actor = remote_actor(request.interface_claims)

    def build_read(work_order):
        row = _row(work_order)
        if state(row) != CLEAN or not reason:
            return _data(row)
        # Taken before the URL is signed: the URL lives at least until then.
        expires_at = timezone.now() + timedelta(seconds=s3.DOWNLOAD_URL_EXPIRES)
        try:
            url = storage_service.staff_download_url(
                row.stored_object, actor, reason,
                source_site=request.interface_claims['iss'], request=request)
        except storage_service.DownloadRefused:
            # Its deletion was asked meanwhile: answer the state as it is now.
            return _data(_row(work_order))
        return _data(row, url, expires_at)
    return build_read


def update(object_id, expected_version, changes, *, actor, role):
    """Apply a remote write's `changes` (`{"uploaded_to_maker": true}`, already checked by
    the contract and the role's writable fields) to the work order `object_id` as `actor`
    (`subscriptions.service.admin_actor`) with the token's `role`, in the caller's
    transaction: the one service call, `records.service.mark_uploaded`. Returns the work
    order; RecordGone when it (or its records row) does not exist; StaleVersion when the
    version moved on or the mark is refused (nothing changed)."""
    work_order = load(object_id)
    if work_order is None:
        raise RecordGone(object_id)
    try:
        return records_service.mark_uploaded(work_order, expected_version, actor, role=role)
    except patients_service.StaleVersion as stale:
        raise StaleVersion(stale.current) from None
    except records_service.NotMarkable:
        logger.info('work order %s: records mark refused (not ready)', work_order.pk)
        work_order.refresh_from_db()
        raise StaleVersion(work_order.version) from None
