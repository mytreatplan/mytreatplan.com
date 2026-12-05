"""A doctor's free comment on the admin site (epic-clinical-ops 11.9; mytp_core 0.62.0, resource
`client_comment`, area `clients`): the "observations and comments" field of the requirements,
kept here in the doctor's region (decision 1a, user, 2026-12-05) and never on the admin site.

The record is the doctor: its `object_id` is the account's `uid` (the client record the admin site
already holds, AD-5) and its version the comment's own (`accounts.models.ClientComment.version`):
a doctor with no comment yet reads an empty text at version 1, and the first write makes version
2. Everyone who can open the client page reads it and everyone but the Financial Manager writes
it (decision 2a): the Sysadmin, the Clinical Manager, the Commercial Manager every doctor; the
Commercial Regional Manager the doctors of their HOME region (`home_region`); a Clinical User the
doctors of a live work order assigned to them (`assignee_of`).

`GET /api/v1/remote/client-comments?id=<doctor uid>` (integration.remote.remote_read, the read
logged first): `comment`, `comment_by` (the admin user's UUID), `comment_by_role` and
`comment_at`. `POST` to the same route (integration.remote.remote_write), at the record's
`expected_version`: `{"comment": text}`, the whole text (empty clears it), stored encrypted with
the admin user who wrote it and the token's role, and the version raised by one. A stale version
is a 409 `stale_version` with the current one (nothing changed). No event is emitted. The text is
never in a log line (AD-23).
"""
import logging
import uuid
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from accounts.client_sync import is_client
from accounts.models import ClientComment, instance_region
from mytp_core import access, stages
from mytp_core.contracts import utc_text
from patients.models import WorkOrder

from .remote import RecordGone, StaleVersion

logger = logging.getLogger(__name__)

RESOURCE = access.CLIENT_COMMENT


def _client(object_id):
    """The doctor (a client, not erased) whose `uid` is `object_id`, or None."""
    try:
        uid = uuid.UUID(str(object_id))
    except ValueError:
        return None
    user = get_user_model().objects.filter(uid=uid, erased_at__isnull=True).first()
    return user if user is not None and is_client(user) else None


def load(object_id=None):
    """The doctor's comment as a record (`pk` the doctor's `uid`, `user`, `row`: the stored
    `ClientComment` or None), or None: none named (no default record), not a UUID, no such
    doctor, an erased or staff account."""
    if object_id is None:
        return None
    user = _client(object_id)
    if user is None:
        return None
    return SimpleNamespace(pk=user.uid, user=user,
                           row=ClientComment.objects.filter(user_id=user.pk).first())


def version(record):
    """The comment's version: 1 until the first write, then the row's."""
    return record.row.version if record.row is not None else 1


def assignee_of(admin_uuid):
    """The `assignee` function for the ``assigned`` scope (a Clinical User): the admin user's UUID
    when they are the assignee of a live work order of this doctor, else None."""
    def assignee(record):
        live = WorkOrder.objects.filter(patient__doctor_id=record.user.pk,
                                        assignee_uuid=admin_uuid,
                                        stage__in=sorted(stages.LIVE_STAGES)).exists()
        return str(admin_uuid) if live else None
    return assignee


def home_region(record):
    """The doctor's home region (``regions`` scope; '' counts as this instance's region, as the
    sale orders'): the Commercial Regional Manager reads and writes the doctors whose home
    region is one of theirs."""
    return record.user.home_region or instance_region()


def _time(value):
    return utc_text(value) if value is not None else None


def build(record):
    """Every field of the resource, JSON-ready (the contract's `ClientCommentData`)."""
    row = record.row
    if row is None:
        return {'comment': '', 'comment_by': None, 'comment_by_role': '', 'comment_at': None}
    return {'comment': row.comment or '',
            'comment_by': str(row.comment_by_uuid) if row.comment_by_uuid else None,
            'comment_by_role': row.comment_by_role or '',
            'comment_at': _time(row.comment_at)}


def update(object_id, expected_version, changes, *, actor_uuid, role=''):
    """Apply a remote write's `changes` (`{"comment": text}`, already checked by the contract
    and the role's writable fields) to the doctor `object_id` names, written by the admin user
    `actor_uuid` with the token's `role`, in the caller's transaction: the doctor's row is locked,
    `StaleVersion` unless `expected_version` is the comment's version, then the text, the author,
    the role and the time are stored and the version rises by one. Returns the record;
    `RecordGone` when the doctor does not exist (any more). The text is never logged."""
    user = _client(object_id)
    if user is None:
        raise RecordGone(object_id)
    text = (changes['comment'] or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    with transaction.atomic():
        # One writer at a time per doctor, whether or not a row exists yet.
        get_user_model().objects.select_for_update().get(pk=user.pk)
        row = ClientComment.objects.select_for_update().filter(user_id=user.pk).first()
        current = row.version if row is not None else 1
        if current != expected_version:
            raise StaleVersion(current)
        now = timezone.now()
        if row is None:
            row = ClientComment(user=user, version=1)
        row.comment = text
        row.comment_by_uuid = uuid.UUID(str(actor_uuid))
        row.comment_by_role = role[:40]
        row.comment_at = now
        row.version = current + 1
        row.save()
    logger.info('client %s: comment written, now version %s', user.uid, row.version)
    return load(object_id)
