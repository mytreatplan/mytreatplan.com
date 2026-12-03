"""Included cases (epic-subscriptions 13; user decisions 2026-11-27): the per-doctor ledger
of the free cases a paid subscription includes. Mirrors `subscriptions.vouchers`, per order
line instead of per order. The only module, with `subscriptions.models`, that names
`CaseGrant` and `CaseUse`: `subscriptions.service`, the hooks, the home's tag and the
backfill command go through it.

- `grant_term(...)`: a grant for one subscription term, with explicit values (the caller,
  `service.activate`, reads the catalogue once). Idempotent per source: a second call for
  the same order creates nothing and changes nothing.
  `grant_upgrade(...)` (8.8): the top-up of a mid-term upgrade to Premium, ending with the
  term; it counts with the term's grant (`service.counting_upgrades`). A monthly top-up
  earns by the months paid after the upgrade day only.
- `available(user, day=None)` and `left(user, day=None)`: what the doctor may still use on
  `day` (Madrid date; today when None). Only the grant of the record's current purchase
  counts (`service.counting_purchase`: its latest `purchase` or `renewal` order whose term
  has started (8.6), while the record
  counts as a standard paid tier), and only on the days of its term. Earned: `count` (upfront) or `count × months paid // 12`
  (monthly; the months paid are the confirmed payments of the purchase order,
  `payments.service.months_paid`, plus the months of the term paid since, 8.7's
  `service.paid_months`). Available: earned − reserved − consumed.
- `reserve(order)`, `consume(order)`, `release(order)` and `refund(order)`: the receivers
  of the order hooks `created`, `paid`, `cancelled` / `expired` and `refunded` (registered
  in `SubscriptionsConfig.ready`). Each acts on the order's lines with `included_case` set
  (one use per line), locks the doctor's grants (`select_for_update`) and is idempotent per
  line. A use is taken from the soonest-ending grant (of the line's product category) with
  something available; when none has, `reserve` raises `NotEnough` and the order is not
  created (`payments.service.HookFailed`). `consume` reserves a missing use first and,
  when nothing is available any more, logs it and lets the payment go through (a hook must
  not undo money that arrived). A consumed use is released only by `refund`, and only while
  its grant's term still runs.

Epic-subscriptions 8.10: a manual subscription's cases are granted per rolling 12 months
from its start (`grant_manual`, source `manual_term`: the catalogue row's own number, all at
once; `service.grant_manual_term` makes each window's grant). They count while the record is a
manual one that counts (`service.manual_term_sources`). Every change of a doctor's included
cases (a use reserved, consumed, released or given back) sends the doctor's `client.updated`
again, inside the same transaction, so the admin site shows the cases used and left
(`summary`, `accounts.client_sync`).

`retake_block(order)` and `retake(order)` (epic-sales-finance 13.2, a late bank transfer): a
cancelled or expired order is reopened and paid, so each included line's `released` use is
taken back (`reserved` again, from the soonest-ending grant with a case available today: not
necessarily the grant it first came from) and the `paid` receiver consumes it. When the
allowance is spent, or no grant counts any more (the term is over, the subscription dropped),
`retake_block` says `included_taken` and `retake` raises `IncludedTaken`, both changing
nothing (`retake` takes every line's case or none: the caller's transaction rolls back).

No sales-finance outbox events of the uses themselves (user decision 2026-11-27):
sales-finance reads the usage later.
"""
import logging

from django.db import IntegrityError, transaction
from django.utils import timezone

from catalogue import resolver
from catalogue.models import Product

from .models import CaseGrant, CaseUse

logger = logging.getLogger(__name__)

RESERVED, CONSUMED, RELEASED = CaseUse.RESERVED, CaseUse.CONSUMED, CaseUse.RELEASED
UPFRONT, MONTHLY = CaseGrant.UPFRONT, CaseGrant.MONTHLY
SUBSCRIPTION_TERM = CaseGrant.SUBSCRIPTION_TERM
SUBSCRIPTION_UPGRADE = CaseGrant.SUBSCRIPTION_UPGRADE
MANUAL_TERM = CaseGrant.MANUAL_TERM
DEFAULT_CATEGORY = Product.TPS_BRANDED
TERM_MONTHS = 12


class NotEnough(Exception):
    """An order line asks for an included case and the doctor has none available: the
    `created` hook raises it, and the order is not created."""


class IncludedTaken(Exception):
    """An included case of a cancelled or expired order cannot be taken back (`retake`): the
    allowance is spent or no grant counts any more."""


# --- Grants ---------------------------------------------------------------------------------

def grant_term(*, doctor_uid, order_id, count, accrual, starts_on, ends_on,
               category=DEFAULT_CATEGORY):
    """The grant of one subscription term, bought by the order `order_id`: created with
    these values, or the existing one of that order (unchanged). Returns (grant, created).
    Run it inside the caller's transaction."""
    return _grant(SUBSCRIPTION_TERM, doctor_uid=doctor_uid, source_id=order_id, count=count,
                  accrual=accrual, starts_on=starts_on, ends_on=ends_on, category=category)


def grant_upgrade(*, doctor_uid, source_id, count, accrual, starts_on, ends_on,
                  category=DEFAULT_CATEGORY):
    """The top-up grant of a mid-term upgrade (epic-subscriptions 8.8): `source_id` is the
    upgrade order of an annual record (`upfront`: `count` all at once) or the upgrade of a
    monthly one (`monthly`: `count` × the months paid after `starts_on` // 12). Created, or
    the existing one of that source (unchanged). Returns (grant, created). Run it inside the
    caller's transaction."""
    return _grant(SUBSCRIPTION_UPGRADE, doctor_uid=doctor_uid, source_id=source_id,
                  count=count, accrual=accrual, starts_on=starts_on, ends_on=ends_on,
                  category=category)


def grant_manual(*, doctor_uid, source_id, count, starts_on, ends_on,
                 category=DEFAULT_CATEGORY):
    """The grant of one 12-month window of a manual subscription (epic-subscriptions 8.10):
    `source_id` names the window (`service.manual_term_sources`), `count` is the catalogue
    row's number of cases, all granted at once. Created, or the existing one of that source
    (unchanged). Returns (grant, created). Run it inside the caller's transaction."""
    # No `client.updated` here: the callers send it with the record's change or their own.
    return _grant(MANUAL_TERM, doctor_uid=doctor_uid, source_id=source_id, count=count,
                  accrual=UPFRONT, starts_on=starts_on, ends_on=ends_on, category=category,
                  announce=False)


def _grant(source, *, doctor_uid, source_id, count, accrual, starts_on, ends_on, category,
           announce=True):
    if accrual not in (UPFRONT, MONTHLY):
        raise ValueError(f'accrual is upfront or monthly, not {accrual!r}')
    existing = CaseGrant.objects.filter(source=source, source_id=source_id).first()
    if existing is not None:
        return existing, False
    try:
        with transaction.atomic():  # a savepoint: a race leaves the caller's intact
            grant = CaseGrant.objects.create(
                doctor_uid=doctor_uid, source=source, source_id=source_id,
                category=resolver.normal_category(category), count=max(int(count), 0),
                accrual=accrual, starts_on=starts_on, ends_on=ends_on)
    except IntegrityError:
        existing = CaseGrant.objects.filter(source=source, source_id=source_id).first()
        if existing is None:
            raise
        return existing, False
    if announce:
        announce_cases(doctor_uid)  # 8.10: the admin site's block carries the cases granted
    return grant, True


def term_count(order_id, category=DEFAULT_CATEGORY):
    """The number of cases of `category` granted for the term bought by the order
    `order_id` (frozen), or None when it has no grant. Reads only."""
    return (CaseGrant.objects.filter(source=SUBSCRIPTION_TERM, source_id=order_id,
                                     category=resolver.normal_category(category))
            .values_list('count', flat=True).first())


def has_term_grant(order_id):
    """Whether the purchase order `order_id` has its grant. Reads only."""
    return CaseGrant.objects.filter(source=SUBSCRIPTION_TERM, source_id=order_id).exists()


def earned(grant):
    """How many cases the grant has given so far: `count` (upfront) or `count × months
    paid // 12` (monthly: a case is earned only when fully paid for). A monthly term's months
    paid (8.7): the confirmed payments of the order that started it (its first month) plus
    the months of the term paid since (`service.paid_months`), at most 12."""
    if grant.accrual == UPFRONT:
        return grant.count
    from payments import service as payments

    from . import service
    months = service.paid_months(grant.doctor_uid, grant.starts_on, grant.ends_on)
    if grant.source == SUBSCRIPTION_TERM:
        # 8.8: an upgrade's top-up earns by the months paid after the upgrade day only.
        months += payments.months_paid(grant.source_id)
    months = min(months, TERM_MONTHS)
    return grant.count * months // TERM_MONTHS


def _live(grant):
    return grant.uses.filter(state__in=CaseUse.LIVE_STATES).count()


def _term_sources(user, day):
    """The source ids whose grants may count on `day`: the record's current purchase
    order and the top-ups of its upgrades (8.8: `service.counting_upgrades`), or (8.10) the
    window of a manual record that counts; none when the record counts as neither."""
    from . import service
    if user is None:
        return []
    manual = service.manual_term_sources(user, day)
    if manual:
        return manual  # 8.10: a manual subscription's window (never a purchase's grant)
    order_id = service.counting_purchase(user, day)
    if order_id is None:
        return []
    return [order_id, *service.counting_upgrades(user, day)]


def _eligible(user, day, category=None, lock=False):
    """The doctor's grants that count on `day` (soonest-ending first): the current
    purchase's (`_term_sources`), within their term. Locked when `lock`."""
    sources = _term_sources(user, day)
    if not sources:
        return []
    grants = CaseGrant.objects.filter(doctor_uid=user.uid,
                                      source__in=(SUBSCRIPTION_TERM, SUBSCRIPTION_UPGRADE,
                                                  MANUAL_TERM),
                                      source_id__in=sources, starts_on__lte=day,
                                      ends_on__gte=day)
    if category is not None:
        grants = grants.filter(category=category)
    if lock:
        grants = grants.select_for_update()
    return list(grants.order_by('ends_on', 'starts_on', 'id'))


def left(user, day=None, category=DEFAULT_CATEGORY):
    """(available, earned) of the doctor's counting grants of `category` on `day`, or None
    when no grant counts (Basic, expired, dropped, a term over). Reads only."""
    day = day or resolver.today()
    grants = _eligible(user, day, category)
    if not grants:
        return None
    total = sum(earned(grant) for grant in grants)
    used = sum(_live(grant) for grant in grants)
    return max(total - used, 0), total


def summary(user, day=None, category=DEFAULT_CATEGORY):
    """`(granted, used, remaining)` of the doctor's counting grants of `category` on `day`
    (today when None): the cases earned so far, the ones reserved or consumed, and what is
    left; (0, 0, 0) when no grant counts. The `client.updated` block's numbers (8.10).
    Reads only."""
    day = day or resolver.today()
    grants = _eligible(user, day, category)
    granted = sum(earned(grant) for grant in grants)
    used = sum(_live(grant) for grant in grants)
    return granted, used, max(granted - used, 0)


def available(user, day=None, category=DEFAULT_CATEGORY):
    """How many included cases of `category` the doctor may use on `day` (0 for none)."""
    found = left(user, day, category)
    return 0 if found is None else found[0]


def announce_cases(doctor_uid):
    """Send the doctor's `client.updated` again after the caller's transaction commits
    (epic-subscriptions 8.10: the cases granted, used or left changed; once per doctor per
    transaction, in its own: `accounts.client_sync.emit_on_commit`)."""
    from accounts import client_sync
    client_sync.emit_on_commit(doctor_uid)


_announce = announce_cases


# --- The order hooks ------------------------------------------------------------------------

def _included_lines(order):
    return list(order.lines.filter(included_case=True).order_by('position'))


def _category(line):
    product = resolver.product(line.product_id) if line.product_id else None
    if product is None:
        raise NotEnough(f'order {line.order_id}: the line {line.pk} has no catalogue product')
    return resolver.normal_category(product.category)


def _lock_grants(doctor_uid):
    """Lock every grant of the doctor (in id order: one lock order for every hook), so
    two orders of the same doctor take and give back cases one at a time."""
    list(CaseGrant.objects.select_for_update().filter(doctor_uid=doctor_uid)
         .order_by('id').values_list('id', flat=True))


def _locked_uses(order):
    return {use.line_id: use for use in
            CaseUse.objects.select_for_update().filter(order_id=order.pk)
            .select_related('grant')}


def _lock_for(order):
    """Lock the grants of the doctors of the order's uses, then its uses."""
    for doctor_uid in set(CaseUse.objects.filter(order_id=order.pk)
                          .values_list('doctor_uid', flat=True)):
        _lock_grants(doctor_uid)
    return _locked_uses(order)


def _user(order):
    from django.contrib.auth import get_user_model
    return get_user_model().objects.filter(pk=order.user_id).first() if order.user_id else None


def _reserve_line(order, line, user, day):
    """Take one case for `line` from the soonest-ending grant with one available (the
    doctor's grants locked); NotEnough when none has."""
    grants = _eligible(user, day, _category(line), lock=True)
    for grant in grants:
        if earned(grant) - _live(grant) > 0:
            now = timezone.now()
            return CaseUse.objects.create(
                grant=grant, doctor_uid=user.uid, order_id=order.pk, line_id=line.pk,
                state=RESERVED, version=1, created_at=now, updated_at=now)
    raise NotEnough(f'order {order.pk}: no included case available for line {line.pk}')


def reserve(order):
    """The order was created: one `reserved` use per included line. Idempotent per line;
    an order without included lines is left alone. NotEnough when the doctor has no case
    available (the order is not created)."""
    lines = _included_lines(order)
    if not lines:
        return []
    user = _user(order)
    if user is None:
        raise NotEnough(f'order {order.pk}: an included case is used by an account')
    _lock_grants(user.uid)
    uses = _locked_uses(order)
    day = resolver.today()
    from . import service
    service.grant_manual_term(service.record_of(user), day)  # 8.10: a window not yet granted
    taken = False
    for line in lines:
        if line.pk not in uses:
            uses[line.pk] = _reserve_line(order, line, user, day)
            taken = True
    if taken:
        _announce(user.uid)
    return [uses[line.pk] for line in lines]


def _set(use, state, now=None):
    now = now or timezone.now()
    use.state, use.version, use.updated_at = state, use.version + 1, now
    use.save(update_fields=['state', 'version', 'updated_at'])
    return use


def consume(order):
    """The order was paid: each included line's use is `consumed`. Idempotent. A line
    without a use (an order made before this release) is reserved first; when nothing is
    available any more the payment still goes through and the case is logged."""
    lines = _included_lines(order)
    if not lines:
        return []
    user = _user(order)
    if user is not None:
        _lock_grants(user.uid)
    uses = _lock_for(order)
    day = resolver.today(order.paid_at) if order.paid_at else resolver.today()
    result = []
    changed = False
    for line in lines:
        use = uses.get(line.pk)
        if use is None:
            try:
                with transaction.atomic():
                    if user is None:
                        raise NotEnough('no account')
                    use = _reserve_line(order, line, user, day)
            except (IntegrityError, NotEnough):
                logger.error('order %s: line %s was paid without an included case available',
                             order.pk, line.pk, exc_info=True)
                continue
        if use.state == RESERVED:
            _set(use, CONSUMED)
            changed = True
        elif use.state == RELEASED:
            logger.error('order %s: paid, but the included case of line %s was released',
                         order.pk, line.pk)
        result.append(use)
    if changed and user is not None:
        _announce(user.uid)
    return result


def release(order):
    """The order was cancelled or expired: its `reserved` uses are `released` (the cases
    are available again). A consumed use stays; a released one stays. Idempotent."""
    released = []
    for use in _lock_for(order).values():
        if use.state == RESERVED:
            released.append(_set(use, RELEASED))
    for doctor_uid in {use.doctor_uid for use in released}:
        _announce(doctor_uid)
    return released


def refund(order):
    """The paid order was refunded: its `consumed` uses are `released` while their grant's
    term still runs (today, Madrid, on or before `ends_on`); after it nothing comes back.
    Idempotent."""
    uses = _lock_for(order)
    if not uses:
        return []
    today = resolver.today()
    released = []
    for use in uses.values():
        if use.state == CONSUMED and today <= use.grant.ends_on:
            released.append(_set(use, RELEASED))
    for doctor_uid in {use.doctor_uid for use in released}:
        _announce(doctor_uid)
    return released



def _needs_retake(order):
    """The included lines of the cancelled or expired `order` whose case is to be taken back
    (no use, or a released one), and the uses by line id."""
    uses = {use.line_id: use for use in CaseUse.objects.filter(order_id=order.pk)}
    lines = [line for line in _included_lines(order)
             if uses.get(line.pk) is None or uses[line.pk].state == RELEASED]
    return lines, uses


def retake_block(order):
    """None when every included case of the cancelled or expired `order` can be taken back
    today (or it has none to take), else ``included_taken``. Reads only (no lock)."""
    lines, _uses = _needs_retake(order)
    if not lines:
        return None
    user = _user(order)
    if user is None:
        return 'included_taken'
    wanted = {}
    for line in lines:
        try:
            category = _category(line)
        except NotEnough:
            return 'included_taken'
        wanted[category] = wanted.get(category, 0) + 1
    day = resolver.today()
    from . import service
    # Answer exactly as `retake`, which first makes the current manual window's grant (8.10: the
    # daily job may not have yet). Rolled back, so the read writes nothing.
    with transaction.atomic():
        service.grant_manual_term(service.record_of(user), day)
        short = any(available(user, day, category) < count for category, count in wanted.items())
        transaction.set_rollback(True)
    return 'included_taken' if short else None


def retake(order):
    """The cancelled or expired `order` is reopened and paid: each included line's `released`
    use is `reserved` again (a line with no use gets one) from the soonest-ending grant with a
    case available today, the doctor's grants locked. Idempotent: a live use stays. Raises
    `IncludedTaken` when a line finds no case (the caller rolls back the ones already
    taken). Call it inside the transaction that reopens the order, the order locked."""
    lines, _uses = _needs_retake(order)
    if not lines:
        return []
    user = _user(order)
    if user is None:
        raise IncludedTaken(f'order {order.pk}: an included case is used by an account')
    _lock_grants(user.uid)
    uses = _locked_uses(order)
    day = resolver.today()
    from . import service
    service.grant_manual_term(service.record_of(user), day)  # 8.10: a window not yet granted
    taken = []
    for line in lines:
        use = uses.get(line.pk)
        if use is not None and use.state != RELEASED:
            continue
        try:
            grants = _eligible(user, day, _category(line), lock=True)
        except NotEnough:
            raise IncludedTaken(f'order {order.pk}: line {line.pk} has no product') from None
        grant = next((found for found in grants if earned(found) - _live(found) > 0), None)
        if grant is None:
            raise IncludedTaken(f'order {order.pk}: no included case available for line '
                                f'{line.pk}')
        now = timezone.now()
        if use is None:
            use = CaseUse.objects.create(
                grant=grant, doctor_uid=user.uid, order_id=order.pk, line_id=line.pk,
                state=RESERVED, version=1, created_at=now, updated_at=now)
        else:
            use.grant, use.state, use.version, use.updated_at = (
                grant, RESERVED, use.version + 1, now)
            use.save(update_fields=['grant', 'state', 'version', 'updated_at'])
        taken.append(use)
    if taken:
        _announce(user.uid)
    return taken
