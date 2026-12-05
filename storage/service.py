"""Downloading and deleting stored files (AD-9, AD-23).

- `download_url(obj, user, reason)`: the purpose's hook decides; the access is recorded
  first in the region's access log (integration.RemoteAccess, epic-admin-interface
  entry 5, decision 2026-11-07: resource `stored_object`, the object's UUID and
  purpose, the reason as `access_reason`, the portal user's UUID, IP and User-Agent;
  never the file's name), committed before
  a presigned GET (5 minutes at most) is made. A refusal is recorded too, best effort. If
  the record cannot be written there is no URL. (Before entry 5 these were eventlog
  activity records of kind `file`; the old ones stay there until their retention ends.)
- `owner_inline_url(obj, user)`: the owner's own view of an object (AD-9 exception,
  user decision 2026-11-16: a doctor's own profile photo, shown in their pages): only
  when `obj.owner` is `user`, the object is clean and its deletion not asked; a
  presigned inline GET (5 minutes at most) and no access record. Any other access goes
  through `download_url`.
- `staff_download_url(obj, actor, reason, source_site=...)` (epic-case-lifecycle 10.6): an
  admin user's download over a signed remote call, without the purpose hook: the
  object's state, then the access record (actor ADMIN, staff UUID and role, the reason)
  committed, then the presigned GET (5 minutes at most). No record, no URL.
- `delete(obj, actor)`: marks the row (`delete_requested_at`: no download URL from then
  on) and enqueues `delete_object_task` when the transaction commits; the task removes
  the S3 object, the row, and leaves a DeletionTrace. The `sweepstorage` job enqueues it
  again for rows still marked (storage.sweep).
"""
import re

from django.core.exceptions import PermissionDenied
from django.utils import timezone

from django.conf import settings

from eventlog.service import client_ip
from integration import access_log
from integration.models import RemoteAccess
from mytp_core.tasks import enqueue_on_commit

from . import purposes, s3
from .models import DeletionTrace

REASON_RE = re.compile(r'^[a-z][a-z0-9_]{0,49}$')
_EXTENSION_RE = re.compile(r'\.([A-Za-z0-9]{1,10})$')

DOWNLOAD = 'download'
DOWNLOAD_REFUSED = 'download_refused'
# The access log's resource for a download.
RESOURCE = 'stored_object'


class DownloadRefused(PermissionDenied):
    """The purpose's hook (or the object's state) does not allow this download."""


class AccessRecordFailed(RuntimeError):
    """The access record could not be written, so no download URL is given."""


class NotConfigured(RuntimeError):
    """A STORAGE_* setting the bucket needs is empty."""


def _record(event, obj, user, reason, request):
    """Write the download (or its refusal) to the access log: the RemoteAccess row, or
    None if it could not be written."""
    values = {
        'actor_type': RemoteAccess.DOCTOR if user else RemoteAccess.SYSTEM,
        'actor_uuid': getattr(user, 'uid', None) if user else None,
        'source_site': settings.SITE,
        'source_ip': client_ip(request)[:64] if request is not None else '',
        'user_agent': (request.META.get('HTTP_USER_AGENT', '')[:512]
                       if request is not None else ''),
        'resource': RESOURCE, 'object_id': str(obj.pk), 'purpose': obj.purpose,
        'access_reason': reason,
    }
    if event == DOWNLOAD_REFUSED:
        return access_log.record_refused(reason=DOWNLOAD_REFUSED, **values)
    try:
        return access_log.record_granted(fields=['download_url'], **values)
    except access_log.AccessLogUnavailable:
        return None


def download_filename(obj):
    """The name the browser saves a download as: the object's UUID with the original
    file's extension (the name itself never goes into a URL). A case file (11.14) has none: its
    object carries its own `Content-Disposition` (`s3.content_disposition`), so the URL
    names nothing."""
    if obj.purpose == 'case_file':
        return ''
    match = _EXTENSION_RE.search(obj.original_name or '')
    return f'{obj.pk}.{match.group(1).lower()}' if match else str(obj.pk)


def download_url(obj, user, reason, *, request=None, play=False):
    """A presigned GET for `obj`, valid at most 5 minutes, for `user`, recorded with
    `reason` (a code such as `sample_page`). `play`: an inline GET valid
    `s3.PLAY_URL_EXPIRES` (1 hour) for a media element that seeks (epic-clinical-ops 11.15).
    Raises DownloadRefused (recorded), AccessRecordFailed (no URL) or NotConfigured."""
    if not isinstance(reason, str) or not REASON_RE.match(reason):
        raise ValueError('reason must be a code: lowercase letters, digits and "_"')
    if (missing := s3.missing_setting()):
        raise NotConfigured(f'{missing} is not set')
    purpose = purposes.get(obj.purpose)
    if obj.delete_requested_at is not None or not purposes.may_download(purpose, user, obj):
        _record(DOWNLOAD_REFUSED, obj, user, reason, request)
        raise DownloadRefused('this download is not allowed')
    if _record(DOWNLOAD, obj, user, reason, request) is None:
        raise AccessRecordFailed('the access record could not be written')
    if play:
        return s3.presign_download(obj.key, content_type=obj.content_type, inline=True,
                                   expires=s3.PLAY_URL_EXPIRES)
    return s3.presign_download(obj.key, content_type=obj.content_type,
                               filename=download_filename(obj))


def staff_download_url(obj, actor, reason, *, source_site, request=None):
    """A presigned GET for `obj` for an admin user of the admin site (epic-case-lifecycle
    10.6), valid at most 5 minutes: `actor` is the signed call's
    `mytp_core.interface.RemoteActor` (its `sub` and `role`; the caller has already
    applied `mytp_core.access`), `source_site` the signing site, `reason` a code. No
    purpose hook (the purposes' hooks decide for portal users); in this order: the
    object's row, read again from the database, is there, clean and its deletion not
    asked (else DownloadRefused, recorded best
    effort), the access is recorded (actor ADMIN, the staff UUID and role, the reason)
    and committed, then the URL is made. Raises AccessRecordFailed (no URL) or
    NotConfigured. Call it outside any transaction (the record is durable). `reason` is a code
    or, from 11.4, ``other: <text>`` (printable, at most 50 characters in all)."""
    if not isinstance(reason, str) or not (
            REASON_RE.match(reason) or (reason.startswith('other: ') and len(reason) <= 50
                                        and reason.isprintable())):
        raise ValueError('reason must be a code: lowercase letters, digits and "_"')
    if (missing := s3.missing_setting()):
        raise NotConfigured(f'{missing} is not set')
    values = {
        'actor_type': RemoteAccess.ADMIN, 'actor_uuid': actor.sub, 'role': actor.role,
        'source_site': source_site[:64],
        'source_ip': client_ip(request)[:64] if request is not None else '',
        'user_agent': (request.META.get('HTTP_USER_AGENT', '')[:512]
                       if request is not None else ''),
        'resource': RESOURCE, 'object_id': str(obj.pk), 'purpose': obj.purpose,
        'access_reason': reason,
    }
    # The row as it is now, not the caller's copy: a deletion asked meanwhile refuses.
    current = (type(obj).objects.filter(pk=obj.pk)
               .values('state', 'delete_requested_at').first())
    if (current is None or current['state'] != obj.CLEAN
            or current['delete_requested_at'] is not None):
        access_log.record_refused(reason=DOWNLOAD_REFUSED, **values)
        raise DownloadRefused('this download is not allowed')
    try:
        access_log.record_granted(fields=['download_url'], **values)
    except access_log.AccessLogUnavailable:
        raise AccessRecordFailed('the access record could not be written') from None
    return s3.presign_download(obj.key, content_type=obj.content_type,
                               filename=download_filename(obj))


def owner_inline_url(obj, user):
    """A presigned inline GET for `obj` for its owner `user` (see the module docstring),
    valid at most 5 minutes, with no access record. Raises DownloadRefused (not
    recorded) when `user` is not its owner or the object is not clean or is being
    deleted, NotConfigured, or the S3 client's error."""
    if (missing := s3.missing_setting()):
        raise NotConfigured(f'{missing} is not set')
    if (user is None or not getattr(user, 'is_authenticated', False) or not user.is_active
            or obj.owner_id is None
            or obj.owner_id != user.pk or obj.state != obj.CLEAN
            or obj.delete_requested_at is not None):
        raise DownloadRefused('this view is not allowed')
    return s3.presign_download(obj.key, content_type=obj.content_type, inline=True)


def actor_of(actor):
    """(actor type, actor UUID as a string or '') for a user or None (the system)."""
    if actor is None:
        return DeletionTrace.SYSTEM, ''
    return DeletionTrace.USER, str(actor.uid)


def delete(obj, actor, patient_code=''):
    """Delete `obj` (S3 object, row) after the current transaction commits, leaving a
    DeletionTrace; `actor` is the user who asked, or None for the system. Only the
    object's UUID and the actor go into the task (AD-23). The row is marked in the
    caller's transaction. `patient_code` (optional) is the code of the patient the file
    belonged to, kept in the trace (AD-9); it is a code, never a name."""
    from .models import StoredObject
    from .tasks import delete_object_task

    if obj.delete_requested_at is None:
        obj.delete_requested_at = timezone.now()
        StoredObject.objects.filter(pk=obj.pk, delete_requested_at__isnull=True).update(
            delete_requested_at=obj.delete_requested_at)
    actor_type, actor_uuid = actor_of(actor)
    if patient_code:
        # attempt 1 positionally, so the code is the task's fifth argument.
        enqueue_on_commit(delete_object_task, str(obj.pk), actor_type, actor_uuid, 1,
                          patient_code)
    else:
        enqueue_on_commit(delete_object_task, str(obj.pk), actor_type, actor_uuid)
