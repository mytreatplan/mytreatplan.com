"""A doctor's subscription on the admin site (epic-subscriptions 8.10; mytp_core 0.41.0,
resource `subscription`, area `clients`): staff assign a manual subscription (for example
"Ormco Premium") to a doctor, or end it. Only the Sysadmin and the Commercial Manager (every
region their token allows); every other role gets 403.

The record is the doctor: its `object_id` is the account's `uid`, the client record the admin
site already holds (AD-5). Its version is the subscription record's own (`block.version` of
`client.updated`), not the account's sync version.

`GET /api/v1/remote/subscriptions?id=<doctor uid>` (integration.remote.remote_read, the read
logged first): the record's `level`, the catalogue row's `subscription_id` and `code`,
`manual`, `status`, `started_on`, `ends_on`, `billing_period`, `auto_renew` and the included
cases granted, used and left (`subscriptions.service.client_block`); `end_now` and `consent`
are names of the write and read null. No money, card or patient data.

`POST` to the same route (integration.remote.remote_write), at the record's
`expected_version`: `{"subscription_id": <manual row>, "ends_on": <optional date>, "consent":
true}` or `{"end_now": true, "consent": true}` (the contract refuses a write without the
consent). `update` is a thin adapter (AD-15) over `subscriptions.service.assign_manual` /
`end_manual` as `admin_actor(<staff uuid>)` with the token's role in the trace: the change is
applied at once in the write's transaction, the doctor's `client.updated` goes in it. A stale
version is a 409 `stale_version` with the current one (nothing changed). A write the record
cannot take (a row that is not an active manual one of the catalogue, an end date in the
past, `end_now` on a standard record) is a 400 `invalid_body` (nothing changed). No doctor
data in an answer or a log line (AD-23).
"""
import logging
import uuid
from datetime import date
from types import SimpleNamespace

from django.contrib.auth import get_user_model

from accounts.client_sync import is_client
from catalogue import resolver
from mytp_core import access
from subscriptions import service

from .remote import InvalidChange, RecordGone

logger = logging.getLogger(__name__)

RESOURCE = access.SUBSCRIPTION


def _client(object_id):
    """The doctor (a client, not erased) whose `uid` is `object_id`, or None."""
    try:
        uid = uuid.UUID(str(object_id))
    except ValueError:
        return None
    user = get_user_model().objects.filter(uid=uid, erased_at__isnull=True).first()
    return user if user is not None and is_client(user) else None


def load(object_id=None):
    """The doctor's subscription as a record (`pk` the doctor's `uid`, `user`, `subscription`:
    the subscription record), or None: none named (no default record), not a UUID, no such
    doctor, an erased or staff account, a doctor without a record."""
    if object_id is None:
        return None
    user = _client(object_id)
    record = service.record_of(user) if user is not None else None
    if record is None:
        return None
    return SimpleNamespace(pk=user.uid, user=user, subscription=record)


def version(found):
    """The subscription record's own version."""
    return found.subscription.version


def _day(value):
    return value.isoformat() if value is not None else None


def build(found):
    """Every field of the resource, JSON-ready (the contract's `SubscriptionData`)."""
    block = service.client_block(found.user)
    return {**block, 'started_on': _day(block['started_on']),
            'ends_on': _day(block['ends_on']), 'end_now': None, 'consent': None}


def update(object_id, expected_version, changes, *, actor, role):
    """Apply a remote write's `changes` (already checked by the contract and the role's
    writable fields) to the subscription of the doctor `object_id` as `actor`
    (`subscriptions.service.admin_actor`) with the token's `role`, in the caller's
    transaction: `assign_manual` or `end_manual`. Returns the record; RecordGone when the
    doctor does not exist; StaleVersion when the version moved on (nothing changed);
    InvalidChange when the record cannot take it (nothing changed)."""
    found = load(object_id)
    if found is None:
        raise RecordGone(object_id)
    try:
        if changes.get('end_now'):
            service.end_manual(found.user, expected_version=expected_version, actor=actor)
        else:
            row = resolver.subscription_by_id(changes['subscription_id'])
            if row is None:
                raise InvalidChange('not in the catalogue')
            ends_on = date.fromisoformat(changes['ends_on']) if changes.get('ends_on') else None
            service.assign_manual(found.user, row, expected_version=expected_version,
                                  actor=actor, ends_on=ends_on)
    except service.ChangeRefused as refused:
        logger.info('subscription of doctor %s: change refused (%s) by %s as %s', found.pk,
                    type(refused).__name__, actor.uuid, role)
        raise InvalidChange(str(refused)) from None
    return load(object_id)
