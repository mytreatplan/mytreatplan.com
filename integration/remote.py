"""Remote reads (epic-admin-interface entry 5, AD-4, AD-17, AD-23, interface I6): the admin
site reads one record of this region live; this region decides and logs.

`remote_read(request, resource, load, build)` is the whole flow of a read endpoint
(behind `signed_endpoint`, so the signature is checked first):

1. Only the admin site may read (another signed peer: 401 ``unknown_key``).
2. The admin user's access from the token (`mytp_core.interface.remote_actor`): ``sub`` a
   UUID, ``role`` a known role, ``regions`` region codes; then the shared rules
   (`mytp_core.access.decide`): this REGION among the actor's regions, a rule for the
   role, for the ``assigned`` scope the record's assignee is the actor, and for the
   ``regions`` scope (mytp_core 0.44.0) the record's client home region (`home_region(record)`)
   is among the actor's regions, whatever region this portal is. Any refusal
   is 403 ``forbidden``, logged best effort; an unknown record 404 ``not_found``, logged
   the same way.
3. The granted access is written to the access log and committed
   (`access_log.record_granted`) with the names of the fields to be returned, before
   any data is built. If it cannot be written: 503 ``access_log_unavailable``, no data.
4. Only then `build(record)` gives the record's fields; the answer keeps only the role's,
   exactly the names logged, as `mytp_core.contracts.remote_record`, with
   ``Cache-Control: no-store``.

A versioned resource (`version(record)`, entry 6) adds the record's version to the answer.

`remote_list(request, resource, load_all, build, version=None, query=None, omit=(),
body_query=False, assigned_list=False)`
(epic-ordering 9.18, mytp_core 0.34.0; `query`, `omit` and the home-region scope 0.44.0) is the
same flow for a list (`RemoteList`): the rules first, then every listed record logged granted
and committed in one go before any data is built. A list module's `load_all` takes
`limit, home_regions=None, query=None` (`home_regions`: the client home regions to keep for the
``regions`` scope, None for every record; `query`: what `query(request.GET)` parsed, or None).

`remote_write(request, resource, load, update, build, ...)` is the whole flow of a write
endpoint (entry 6, interface I7, AD-3, AD-15), in the order of the plan:

1. Only the admin site; the actor and this region, then the role (403 ``forbidden``,
   logged refused), as a read.
2. The body is a `RemoteWriteRequest` (closed; else 400 ``invalid_body``, logged refused);
   every changed name is in the role's writable fields (`mytp_core.access.decide_write`;
   else 403 ``forbidden``, reason ``field``, logged refused with the names); the values
   pass the resource's closed changes model (else 400). The record is loaded: the one
   the request's ``object_id`` names, when it names one (else 404: never another
   record), or the resource's default; for the ``assigned`` scope it must be the actor's
   (403).
3. The idempotency key (`RemoteWrite`, per actor): the same key with the same request
   (its hash, ``object_id`` included) gets the stored answer again, with only the fields
   the actor may read now, after a granted ``write`` row (access reason ``replay:...``)
   is committed (no row, no answer: 503); with another request 422
   ``idempotency_key_reused`` (logged refused). Nothing applied.
4. The write is logged granted and committed first: operation ``write``, ``fields`` the
   names of the fields the answer returns (as a read; decision user, 2026-11-09), and the
   names it changes in the access reason (``write:note``; `access_reason_for`). If that
   fails, 503 ``access_log_unavailable`` and nothing applied. Refused rows list the names
   the request tried to change.
5. In one transaction: the key is claimed (an insert under the unique (actor, key)
   constraint, so a concurrent retry waits and then replays), then `update` (the
   resource's service function) locks the row, checks ``expected_version`` and applies
   with version + 1, and the answer is stored with the key. A stale version rolls all of
   it back: 409 ``stale_version`` with the current version, logged refused (best effort).
6. 200 with the record as the actor may read it, ``Cache-Control: no-store``.

A write that calls a payment gateway (the sale order refund, 13.4) passes `outside`: step 5 is
then different (`_apply_outside`): the key is claimed in its own committed transaction, the
function runs with no transaction open, and the answer is stored on the key afterwards; a
refusal or a failure frees the key, and a request that finds the key claimed with no answer yet
is 409 ``refund_open``.

Nothing of the record goes into a log line, a task or the cache; the stored answer is
encrypted (`RemoteWrite.response`).
"""
import hashlib
import json
import logging
from datetime import timedelta
from typing import NamedTuple

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from pydantic import ValidationError

from eventlog.service import client_ip
from mytp_core import access, interface
from mytp_core.contracts import (MAX_LIST_RECORDS, RemoteWriteRequest, canonical_json,
                                 changes_for, error_body, remote_record,
                                 stale_version_body)
from mytp_core.contracts import remote_list as remote_list_body
from mytp_core.contracts import errors as contract_errors

from . import access_log
from .calls import not_the_admin_site
from .models import REMOTE_WRITE_RETENTION_DAYS, RemoteAccess, RemoteWrite

logger = logging.getLogger('integration.remote')

NOT_FOUND = contract_errors.NOT_FOUND


def no_store(response):
    """``Cache-Control: no-store`` (and Django's never-cache headers) on `response`."""
    add_never_cache_headers(response)
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate, private, max-age=0'
    return response


def error(code):
    body, status = contract_errors.remote_read_error(code)
    return no_store(JsonResponse(body, status=status))


def _source(request):
    return {'source_site': request.interface_claims['iss'][:64],
            'source_ip': client_ip(request)[:64],
            'user_agent': request.META.get('HTTP_USER_AGENT', '')[:512]}


def _actor_values(actor, claims):
    if actor is not None:
        return {'actor_uuid': actor.sub, 'role': actor.role}
    role = claims.get('role')
    return {'actor_uuid': None, 'role': role if role in access.ROLES else ''}


CONTEXT_REASON = 'context'  # the refusal reason of a read whose context does not fit the record
ACCESS_REASON_MAX = 50  # `RemoteAccess.access_reason`'s length


def remote_read(request, resource, object_id, load, build, assignee=None, version=None,
                home_region=None, build_fields=False, access_reason=None, reason_asked=''):
    """The answer to a remote read of `resource`. `load(object_id)` gives the record or
    None (`object_id` as asked, maybe None; the log then names the record's pk);
    `assignee(record)` its assignee UUID (for the ``assigned`` scope; None when the
    resource has none); `home_region(record)` its client's home region code (for the
    ``regions`` scope; None when the client has none, or the resource passes no function:
    a ``regions`` read is then refused); `build(record)` the dict of all its fields (JSON-ready), called
    only after the access is logged; `version(record)` its version, for a versioned
    resource (entry 6). `build_fields` (epic-clinical-ops 11.5, opt-in): `build(record, fields)`
    is called with the sorted names the role was granted, so a resource whose fields are secrets
    reads (decrypts) only those; the default `build(record)` is unchanged. `access_reason(record)`
    (opt-in) gives the reason every access row of this read carries (at most 50 characters), or
    None when the call does not fit the record (answered 404 ``not_found``, logged refused with
    reason ``context``); it runs after the role's decision (a refusal by the role is always 403),
    and `reason_asked` (the call's own claim, cut to 50) is what every refused row carries."""
    refused = not_the_admin_site(request)
    if refused is not None:
        return refused
    claims = request.interface_claims
    actor = interface.remote_actor(claims)
    who = {'actor_type': RemoteAccess.ADMIN, **_actor_values(actor, claims),
           **_source(request)}

    why = reason_asked[:ACCESS_REASON_MAX]

    def refuse(reason, code=contract_errors.FORBIDDEN):
        access_log.record_refused(resource=resource, object_id=object_id, reason=reason,
                                  access_reason=why, **who)
        logger.info('remote read refused: %s %s (%s) by %s', resource, object_id, reason,
                    who['actor_uuid'] or '?')
        return error(code)

    # The actor and this region first, before looking the record up.
    early = access.decide_list(resource, actor, settings.REGION)
    if not early.granted and early.reason != access.REASON_ASSIGNED:
        return refuse(early.reason)
    record = load(object_id)
    if record is None:
        return refuse(NOT_FOUND, NOT_FOUND)
    object_id = str(record.pk)
    decision = access.decide(resource, actor, settings.REGION,
                             assignee=assignee(record) if assignee else None,
                             home_region=home_region(record) if home_region else None)
    if not decision.granted:
        return refuse(decision.reason)
    if access_reason is not None:
        found = access_reason(record)
        if found is None:
            return refuse(CONTEXT_REASON, NOT_FOUND)
        why = found[:ACCESS_REASON_MAX]
    try:
        access_log.record_granted(resource=resource, object_id=object_id,
                                  fields=decision.fields, access_reason=why, **who)
    except access_log.AccessLogUnavailable:
        return error(contract_errors.ACCESS_LOG_UNAVAILABLE)
    # Exactly the fields logged (a KeyError if `build` lacks one: a bug, never less data
    # than the log says without an error).
    full = build(record, sorted(decision.fields)) if build_fields else build(record)
    data = {name: full[name] for name in decision.fields}
    logger.info('remote read: %s %s by %s', resource, object_id, actor.sub)
    return no_store(JsonResponse(remote_record(
        resource, settings.REGION, object_id, data,
        version=version(record) if version else None)))


# --- Remote lists (epic-ordering 9.18) --------------------------------------------------

LIST_REASON = 'list'  # the access reason of a listed record's granted row
QUERY_REASON = 'query'  # the refusal reason of a list whose filters are not valid


class Paged(NamedTuple):
    """What a paged list's `load_all` returns instead of a list of records: the page's
    `records`, the `total` of matching records, the `page` number and the number of `pages`
    (mytp_core 0.46.0, the patient list)."""
    records: list
    total: int
    page: int
    pages: int


def remote_list(request, resource, load_all, build, version=None, query=None, omit=(),
                body_query=False, assigned_list=False):
    """The answer to a remote list read of `resource` (mytp_core 0.34.0, `RemoteList`).
    As `remote_read`: only the admin site, the actor, this region and the role first
    (403 ``forbidden``, logged refused; a resource whose rule for the role is the
    ``assigned`` scope is refused too: a list has no per-record check). For the ``regions``
    scope (mytp_core 0.44.0) the list is granted on this portal too and `load_all` is told
    which client home regions to keep. `query(params)` (optional) parses the request's query
    string (``request.GET``) into the filters `load_all` takes: a ValueError (a pydantic
    ValidationError is one) is a 400 ``invalid_body``, logged refused (reason ``query``),
    never any data. `omit`: names of fields a single read sends but the list does not
    (sale orders' ``lines``): left out of the answer and of the access log's field names.
    Then `load_all(limit, home_regions, query)` (with ``home_regions`` a
    frozenset of region codes, or None for every record; and ``query`` as parsed, or None)
    gives at most `limit` records (its own order); one more than
    MAX_LIST_RECORDS is asked for, to know whether the answer is ``truncated``. Every
    listed record is logged granted (reason ``list``, the field names) and committed
    before any data is built (`access_log.record_granted_list`; an empty list logs one
    row without an object id); if that fails, 503 ``access_log_unavailable``, no data.
    Then `build(record)` gives each record's fields, the answer keeps only the role's,
    ``Cache-Control: no-store``. Epic-clinical-ops 11.6 (mytp_core 0.46.0): `body_query` reads
    the query from the signed POST body (`query(request.body)`), so a search term is never in a
    URL; `assigned_list` says `load_all(..., assignee=<the actor's UUID>)` keeps only the records
    assigned to the actor, which lets a role with the ``assigned`` scope list; a `load_all` that
    returns a `Paged` is a paged list (the answer carries ``page``, ``pages`` and ``total``)."""
    refused = not_the_admin_site(request)
    if refused is not None:
        return refused
    claims = request.interface_claims
    actor = interface.remote_actor(claims)
    who = {'actor_type': RemoteAccess.ADMIN, **_actor_values(actor, claims),
           **_source(request)}
    # An assigned list (`assigned_list`: the resource's `load_all` keeps only the records
    # assigned to the actor) tells the shared rules which assignee it is limited to.
    list_assignee = access.list_assignee_for(resource, actor) if assigned_list else None
    decision = access.decide_list(resource, actor, settings.REGION,
                                  list_assignee=list_assignee)
    if not decision.granted:
        access_log.record_refused(resource=resource, object_id=None,
                                  reason=decision.reason, **who)
        logger.info('remote list refused: %s (%s) by %s', resource, decision.reason,
                    who['actor_uuid'] or '?')
        return error(contract_errors.FORBIDDEN)
    fields = decision.fields - frozenset(omit)
    parsed = None
    if query is not None:
        try:
            parsed = query(request.body if body_query else request.GET)
        except ValueError:
            access_log.record_refused(resource=resource, object_id=None, reason=QUERY_REASON,
                                      **who)
            logger.info('remote list refused: %s (bad query) by %s', resource, actor.sub)
            return no_store(JsonResponse(
                error_body(contract_errors.INVALID_BODY,
                           'The query is not a valid filter of this list.'), status=400))
    extra = {'assignee': list_assignee} if assigned_list else {}
    loaded = load_all(MAX_LIST_RECORDS + 1,
                      home_regions=access.list_home_regions(resource, actor),
                      query=parsed, **extra)
    paging = {}
    if isinstance(loaded, Paged):
        paging = {'page': loaded.page, 'pages': loaded.pages, 'total': loaded.total}
        loaded = loaded.records
    records = list(loaded)
    truncated = len(records) > MAX_LIST_RECORDS
    records = records[:MAX_LIST_RECORDS]
    object_ids = [str(record.pk) for record in records] or ['']
    try:
        access_log.record_granted_list(resource=resource, object_ids=object_ids,
                                       fields=fields, access_reason=LIST_REASON,
                                       **who)
    except access_log.AccessLogUnavailable:
        return error(contract_errors.ACCESS_LOG_UNAVAILABLE)
    listed = []
    for record in records:
        full = build(record)
        listed.append((str(record.pk), {name: full[name] for name in fields},
                       version(record) if version else None))
    logger.info('remote list: %s, %d record(s) by %s', resource, len(listed), actor.sub)
    return no_store(JsonResponse(remote_list_body(
        resource, settings.REGION, fields, listed, truncated=truncated, **paging)))


# --- Remote writes (entry 6) ------------------------------------------------------------

# A write request is small: anything larger is not one.
MAX_WRITE_BODY_BYTES = 16 * 1024
STALE_VERSION = contract_errors.STALE_VERSION
INVALID_BODY = contract_errors.INVALID_BODY
KEY_REUSED = contract_errors.IDEMPOTENCY_KEY_REUSED
REFUSED = contract_errors.REFUSED
WRITE_REASON = 'write'  # the access reason of an applied write (granted row)
REPLAY = 'replay'  # the access reason of a write answered from its stored answer
MAX_ACCESS_REASON = RemoteAccess._meta.get_field('access_reason').max_length


def access_reason_for(kind, names):
    """``<kind>:<name>,<name>`` (``write:note``): the access reason of a granted write row,
    with the names the write changes (its ``fields`` are the names returned, as a read's).
    Names that do not fit the column are counted instead: ``write:a,b,+3``. The full list
    is the request's ``changes`` (the role's writable fields at most)."""
    text = f'{kind}:'
    for index, name in enumerate(names):
        rest = len(names) - index
        piece = name if index == 0 else f',{name}'
        tail = '' if rest == 1 else f',+{rest - 1}'
        if len(text) + len(piece) + len(tail) > MAX_ACCESS_REASON:
            return f'{text}{"," if index else ""}+{rest}'[:MAX_ACCESS_REASON]
        text += piece
    return text


class StaleVersion(Exception):
    """A service function's record is no longer at the expected version; nothing was
    changed. `current_version` is its version now."""

    def __init__(self, current_version):
        self.current_version = current_version
        super().__init__('the record was changed meanwhile')


class RecordGone(Exception):
    """A service function's record no longer exists."""


class InvalidChange(Exception):
    """A service function refuses the change for this record (a value the record cannot take:
    nothing was changed). The write is answered 400 ``invalid_body``, logged refused. The
    text is for the log of the caller, never the answer."""


class WriteRefused(Exception):
    """A write function refuses the write with one of the contract's write codes (13.4: for
    example ``case_approved``); nothing was changed. `code` goes to the answer and the log."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


class Refused(Exception):
    """A service function refuses the write because of the record's state (nothing was
    changed): answered 409 ``refused`` with `message` (mytp-core 0.48.0), logged refused.
    The message is shown to the staff member: a short fixed text, never patient data."""

    def __init__(self, message):
        self.message = message
        super().__init__(message)


def write_error(code):
    body, status = contract_errors.remote_write_error(code)
    return no_store(JsonResponse(body, status=status))


def _no_constant(name):
    raise ValueError('not JSON')


def _write_request(raw):
    """The RemoteWriteRequest of a body, or None (too long, not JSON, not the closed
    shape)."""
    if len(raw) > MAX_WRITE_BODY_BYTES:
        return None
    try:
        return RemoteWriteRequest.model_validate(json.loads(raw, parse_constant=_no_constant))
    except (ValueError, RecursionError, ValidationError):
        return None


def request_hash(resource, write):
    """SHA-256 hex of what a write asks (resource, object id or None, expected version,
    changes), in canonical JSON: the same request gives the same hash, whatever its key
    order."""
    return hashlib.sha256(canonical_json({
        'resource': resource,
        'object_id': str(write.object_id) if write.object_id else None,
        'expected_version': write.expected_version,
        'changes': write.changes})).hexdigest()


def _replay(stored, fields):
    """The stored answer of a write, with only `fields` (what the actor may read now)."""
    data = {name: value for name, value in stored['data'].items() if name in fields}
    return remote_record(stored['resource'], stored['region'], stored['object_id'], data,
                         version=stored.get('version'))


def remote_write(request, resource, load, update, build, assignee=None, version=None,
                 home_region=None, outside=None, outside_when=None):
    """The answer to a remote write of `resource` (POST, the body a
    `RemoteWriteRequest`). `load(object_id)` gives the record or None (the request's
    ``object_id``, or None for the resource's default record); `assignee(record)` its
    assignee UUID (``assigned`` scope); `update(object_id, expected_version, changes)`
    the resource's service function (locks, checks the version, applies, version + 1;
    raises StaleVersion, RecordGone, Refused (the record's state does not allow it: 409
    ``refused`` with the text) or InvalidChange (a change the record cannot take: 400
    ``invalid_body``); returns the updated record); `build(record)` all
    its fields, JSON-ready; `version(record)` its version; `home_region(record)` its client's
    home region (the ``regions`` scope, as `remote_read`). `outside(object_id,
    expected_version, changes)` (13.4, sale order refund) replaces `update` for a write that
    must not run inside a transaction (it calls a payment gateway): the key is claimed and
    committed, the access is already logged and committed, then `outside` runs with no
    transaction open and the answer is stored on the key afterwards (see `_apply_outside`).
    `outside_when(changes)` (13.2) limits `outside` to the changes it answers True for (the sale
    order's refund); any other change goes through `update`, which may raise `WriteRefused`
    too (a refusal with one of the contract's write codes, nothing written)."""
    refused = not_the_admin_site(request)
    if refused is not None:
        return refused
    claims = request.interface_claims
    actor = interface.remote_actor(claims)
    who = {'actor_type': RemoteAccess.ADMIN, **_actor_values(actor, claims),
           **_source(request), 'operation': RemoteAccess.WRITE}
    object_id = None
    names = ()

    def refuse(reason, code=contract_errors.FORBIDDEN, body=None):
        access_log.record_refused(resource=resource, object_id=object_id, reason=reason,
                                  fields=names, **who)
        logger.info('remote write refused: %s %s (%s) by %s', resource, object_id or '-',
                    reason, who['actor_uuid'] or '?')
        if body is not None:
            return no_store(JsonResponse(body, status=contract_errors.REMOTE_WRITE_STATUS[
                code]))
        return write_error(code)

    # The actor, this region and the role first, before reading the body.
    early = access.decide_list(resource, actor, settings.REGION)
    if not early.granted and early.reason != access.REASON_ASSIGNED:
        return refuse(early.reason)
    write = _write_request(request.body)
    if write is None:
        return refuse(INVALID_BODY, INVALID_BODY)
    names = tuple(sorted(write.changes))
    if not set(names) <= access.writable(resource, actor.role):
        return refuse(access.REASON_FIELD)
    try:
        changes = changes_for(resource, write.changes)
    except (KeyError, ValidationError):
        return refuse(INVALID_BODY, INVALID_BODY)
    requested = str(write.object_id) if write.object_id else None
    object_id = requested
    record = load(requested)
    if record is None or (requested is not None and str(record.pk) != requested):
        return refuse(NOT_FOUND, NOT_FOUND)
    object_id = str(record.pk)
    decision = access.decide_write(resource, actor, settings.REGION, names,
                                   assignee=assignee(record) if assignee else None,
                                   home_region=home_region(record) if home_region else None)
    if not decision.granted:
        return refuse(decision.reason)

    digest = request_hash(resource, write)
    key = {'actor_uuid': actor.sub, 'idempotency_key': write.idempotency_key}
    reused, stored = _stored(key, resource, digest)
    if reused:
        return refuse(KEY_REUSED, KEY_REUSED)
    if stored is not None and not stored.response:
        # The key's first request is still running (or died before it answered): nothing
        # to replay yet, and its refund is open.
        return refuse(contract_errors.REFUND_OPEN, contract_errors.REFUND_OPEN)
    if stored is not None:
        # A retry: logged (granted, reason `replay`) and committed before the stored
        # answer, which holds record data, leaves; no row, no answer.
        try:
            access_log.record_granted(resource=resource, object_id=stored.object_id,
                                      fields=decision.fields,
                                      access_reason=access_reason_for(REPLAY, names), **who)
        except access_log.AccessLogUnavailable:
            return write_error(contract_errors.ACCESS_LOG_UNAVAILABLE)
        return _replayed(stored, decision.fields, key)

    try:
        access_log.record_granted(resource=resource, object_id=object_id,
                                  fields=decision.fields,
                                  access_reason=access_reason_for(WRITE_REASON, names), **who)
    except access_log.AccessLogUnavailable:
        return write_error(contract_errors.ACCESS_LOG_UNAVAILABLE)

    if outside is not None and (outside_when is None or outside_when(changes)):
        return _apply_outside(refuse, key, resource, object_id, digest, write, changes,
                              outside, build, version, decision.fields, actor)

    try:
        body = _apply(key, resource, object_id, digest, write, changes, update, build,
                      version, decision.fields)
    except StaleVersion as stale:
        return refuse(STALE_VERSION, STALE_VERSION,
                      body=stale_version_body(stale.current_version))
    except RecordGone:
        return refuse(NOT_FOUND, NOT_FOUND)
    except InvalidChange:
        return refuse(INVALID_BODY, INVALID_BODY)
    except WriteRefused as refused:
        return refuse(refused.code, refused.code)
    except Refused as refusal:
        return refuse(REFUSED, REFUSED,
                      body=contract_errors.remote_write_error(REFUSED, refusal.message)[0])
    if body is None:
        # A concurrent request with the same key was applied first: answer as it did
        # (this request's granted row is already written).
        reused, stored = _stored(key, resource, digest)
        if reused:
            return refuse(KEY_REUSED, KEY_REUSED)
        if stored is None:
            raise RuntimeError('a remote write key was claimed but is not stored')
        return _replayed(stored, decision.fields, key)
    logger.info('remote write: %s %s by %s, now version %s', resource, object_id,
                actor.sub, body.get('version'))
    return no_store(JsonResponse(body))


def _apply_outside(refuse, key, resource, object_id, digest, write, changes, outside,
                   build, version, fields, actor):
    """The write step of a write that runs outside any transaction (13.4). The key is
    claimed in its own committed transaction (the answer still empty); `outside` then runs
    with no transaction open; its answer is stored on the key, so a replay returns it. A
    refusal (`StaleVersion`, `RecordGone`, `InvalidChange`, `WriteRefused`) or any other
    failure frees the key again (nothing was settled: the same key may be sent again) and
    is answered as a refusal or raised. A request that finds the key claimed with no answer
    yet gets 409 ``refund_open``."""
    if transaction.get_connection().in_atomic_block:
        raise RuntimeError('a write that runs outside transactions was called inside one')
    try:
        with transaction.atomic():
            claim = RemoteWrite.objects.create(
                resource=resource, object_id=object_id, request_hash=digest, status=200,
                response={}, **key)
    except IntegrityError:
        reused, stored = _stored(key, resource, digest)
        if reused:
            return refuse(KEY_REUSED, KEY_REUSED)
        if stored is None or not stored.response:
            return refuse(contract_errors.REFUND_OPEN, contract_errors.REFUND_OPEN)
        return _replayed(stored, fields, key)

    def free():
        RemoteWrite.objects.filter(pk=claim.pk).delete()

    try:
        record = outside(object_id, write.expected_version, changes)
    except StaleVersion as stale:
        free()
        return refuse(STALE_VERSION, STALE_VERSION,
                      body=stale_version_body(stale.current_version))
    except RecordGone:
        free()
        return refuse(NOT_FOUND, NOT_FOUND)
    except InvalidChange:
        free()
        return refuse(INVALID_BODY, INVALID_BODY)
    except WriteRefused as refused:
        free()
        return refuse(refused.code, refused.code)
    except BaseException:
        free()
        raise
    full = build(record)
    data = {name: full[name] for name in fields}
    body = remote_record(resource, settings.REGION, object_id, data,
                         version=version(record) if version else None)
    claim.response = body
    claim.save(update_fields=['response'])
    logger.info('remote write (outside): %s %s by %s, now version %s', resource, object_id,
                actor.sub, body.get('version'))
    return no_store(JsonResponse(body))


def _stored(key, resource, digest):
    """(reused, stored): (False, None) when the key is new; (True, None) when it was used
    for another request (another hash: body or object id); else (False, the
    RemoteWrite)."""
    stored = RemoteWrite.objects.filter(**key).first()
    if stored is None:
        return False, None
    if stored.request_hash != digest or stored.resource != resource:
        return True, None
    return False, stored


def _replayed(stored, fields, key):
    logger.info('remote write replayed: %s %s by %s', stored.resource, stored.object_id,
                key['actor_uuid'])
    return no_store(JsonResponse(_replay(stored.response, fields), status=stored.status))


def _apply(key, resource, object_id, digest, write, changes, update, build, version,
           fields):
    """Claim the key, apply through the service function and store the answer, in one
    transaction. The answer's body, or None when another request holds the key."""
    with transaction.atomic():
        try:
            with transaction.atomic():
                claim = RemoteWrite.objects.create(
                    resource=resource, object_id=object_id, request_hash=digest, status=200,
                    response={}, **key)
        except IntegrityError:
            return None
        record = update(object_id, write.expected_version, changes)
        full = build(record)
        data = {name: full[name] for name in fields}
        body = remote_record(resource, settings.REGION, object_id, data,
                             version=version(record) if version else None)
        claim.response = body
        claim.save(update_fields=['response'])
    return body


def purge_writes(now=None):
    """Delete the remote write keys older than REMOTE_WRITE_RETENTION_DAYS (decision
    2026-11-09: 7 days; run by `purge_outbox`). Returns the number deleted."""
    cutoff = (now or timezone.now()) - timedelta(days=REMOTE_WRITE_RETENTION_DAYS)
    deleted, _ = RemoteWrite.objects.filter(created_at__lt=cutoff).delete()
    return deleted
