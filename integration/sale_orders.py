"""Sale orders on the admin site (epic-sales-finance 13.1; mytp_core 0.44.0, resource
`sale_order`, area `sales_orders`; since 13.4 / 0.50.0 writable for the full refund and since 13.2 / 0.52.0 for the late
bank transfer, see the end): the admin site lists the orders of every region
in one place and opens one with its lines. Nothing of an order is stored there (AD-2).

`GET /api/v1/remote/sale-orders` (integration.remote.remote_list): every order ever placed in
this region (`pending_at` or `paid_at` set: open carts and expired carts never placed are not
sale orders), newest first by the placed date (`pending_at`, else `paid_at`), each logged in the
access log, filtered by the closed query model `mytp_core.contracts.SaleOrderQuery` (state,
payment method, company, placed from / before, exact reference; an unknown name or a bad value
is a 400). A Commercial Regional Manager gets the orders of clients whose HOME region is one of
theirs (`home_regions`), whichever portal the order is on; the other roles every order. The list
carries no lines. `GET ?id=<uuid>` (integration.remote.remote_read): one order with its lines
(position, code, name, quantity, net, VAT percent, patient code, work order, included case);
the record's client home region is checked against the actor's regions for that role.

The client is named by the account's `uid` only (the admin site has the client record) and its
home region; the lines carry patient codes, never patient names.
"""
import logging
import uuid

from django.db.models import Prefetch, Q
from django.db.models.functions import Coalesce

from mytp_core import access, stages
from mytp_core.contracts import errors as contract_errors
from mytp_core.contracts import sale_order_query, utc_text
from accounts.models import instance_region
from invoices import service as invoices
from mytp_core.money import Money
from patients.models import WorkOrder
from payments import gateways, refunds, service
from payments.models import Order, OrderLine, Payment, Refund

from .remote import Refused, RecordGone, StaleVersion, WriteRefused

logger = logging.getLogger(__name__)

RESOURCE = access.SALE_ORDER

#: The fields only a single read sends (the list leaves them out, and its access log too).
SINGLE_READ_ONLY = frozenset({'lines'})


def parse_query(params):
    """The `SaleOrderQuery` of a request's query string; ValueError when it is not valid
    (`integration.remote.remote_list` answers 400)."""
    return sale_order_query(params)


def placed():
    """The orders ever placed (`pending_at` or `paid_at` set), annotated with `placed_at`
    (`pending_at`, else `paid_at`), newest first."""
    return (Order.objects.annotate(placed_at=Coalesce('pending_at', 'paid_at'))
            .filter(placed_at__isnull=False).select_related('user')
            .order_by('-placed_at', '-created_at', 'pk'))


def _filtered(orders, query):
    if query.state is not None:
        orders = orders.filter(state=query.state)
    if query.gateway is not None:
        orders = orders.filter(gateway=query.gateway)
    if query.company is not None:
        orders = orders.filter(company_code=query.company)
    if query.placed_from is not None:
        orders = orders.filter(placed_at__gte=query.placed_from)
    if query.placed_before is not None:
        orders = orders.filter(placed_at__lt=query.placed_before)
    if query.reference is not None:
        orders = orders.filter(reference=query.reference)
    return orders


def in_home_regions(orders, home_regions):
    """`orders` (a queryset over `Order`) limited to clients whose home region is one of
    `home_regions` (a collection of region codes; an order with no client never is). An
    account whose home region is still '' (created by the release before the fill) counts as
    this instance's region, as the client record the admin site holds (`accounts.client_sync`)."""
    wanted = Q(user__home_region__in=sorted(home_regions))
    if instance_region() in home_regions:
        wanted |= Q(user__isnull=False, user__home_region='')
    return orders.filter(wanted)


def load_all(limit, home_regions=None, query=None):
    """At most `limit` placed orders (the list read) that match `query` (a `SaleOrderQuery`,
    or None for no filter). `home_regions` (the ``regions`` scope): a collection of region
    codes, keeping only the orders of clients whose home region is one of them (an order with
    no client never is), or None for every order."""
    orders = placed()
    if home_regions is not None:
        orders = in_home_regions(orders, home_regions)
    if query is not None:
        orders = _filtered(orders, query)
    return list(orders[:limit])


def load(object_id):
    """The placed order `object_id` with its lines, or None (not a UUID, unknown, or never
    placed)."""
    try:
        pk = uuid.UUID(str(object_id))
    except ValueError:
        return None
    lines = Prefetch('lines', queryset=OrderLine.objects.order_by('position'))
    return placed().filter(pk=pk).prefetch_related(lines).first()


def version(order):
    return order.version


def home_region(order):
    """The home region of the order's client (``regions`` scope; '' counts as this instance's
    region, as `in_home_regions`), or None when the order has no client."""
    return (order.user.home_region or instance_region()) if order.user_id else None


def _time(value):
    return utc_text(value) if value is not None else None


def build(order):
    """Every field of the resource but the lines, JSON-ready (the contract's
    `SaleOrderData`), for the list. The cancel and reopen fields (`refund_state`, `cancel_block`,
    `reopen_block`, `refund_by_hand`) cost queries per order and the list never shows them: they are None
    here (the keys stay for the role's field filter) and filled by `build_one`."""
    currency = order.currency
    return {
        'reference': order.reference,
        'client_uid': str(order.user.uid) if order.user_id else None,
        'home_region': home_region(order),
        'kind': order.kind,
        'state': order.state,
        'gateway': order.gateway,
        'company_code': order.company_code,
        'net_total': Money(order.net_total, currency).to_contract(),
        'vat_total': Money(order.vat_total, currency).to_contract(),
        'total': Money(order.total, currency).to_contract(),
        'created_at': _time(order.created_at),
        'pending_at': _time(order.pending_at),
        'paid_at': _time(order.paid_at),
        'cancelled_at': _time(order.cancelled_at),
        'expired_at': _time(order.expired_at),
        'refunded_at': _time(order.refunded_at),
        'refund_state': None,
        'cancel_block': None,
        'reopen_block': None,
        'refund_by_hand': None,
        # The names of the refund change, never data (the contract's access rules only).
        'refund_reason': None,
        'refund_note': None,
    }


def build_line(line, currency):
    return {
        'position': line.position,
        'code': line.code,
        'name': line.name,
        'quantity': line.quantity,
        'net': Money(line.net, currency).to_contract(),
        'vat_percent': f'{line.vat_percent:.2f}',
        'patient_code': line.patient_code,
        'work_order_id': str(line.work_order_id) if line.work_order_id else None,
        'included_case': line.included_case,
    }


def build_one(order):
    """`build`, the cancel fields and the lines (the single read)."""
    return {**build(order),
            'refund_state': refund_state(order),
            'cancel_block': cancel_block(order),
            'reopen_block': reopen_block(order),
            'refund_by_hand': refund_by_hand(order),
            'lines': [build_line(line, order.currency) for line in order.lines.all()]}


# --- Cancel with a full refund (epic-sales-finance 13.4, mytp_core 0.50.0) ----------------

def refund_state(order):
    """The state of the order's latest refund, or None when it has none."""
    return (order.refunds.order_by('-created_at', '-id').values_list('state', flat=True)
            .first())


def refund_by_hand(order):
    """True when a paid order has no confirmed gateway payment that can refund (a bank
    transfer, a 0.00 order): staff refund it by hand, with a note (`payments.refunds`)."""
    if order.state != Order.PAID:
        return False
    payment = order.payments.filter(state=Payment.CONFIRMED).order_by('-confirmed_at').first()
    found = gateways.adapter(payment.gateway) if payment is not None else None
    return found is None or not found.supports('refund')


def has_approved_work_order(order):
    """Is any work order of `order` approved? Found by the order's id and by its lines' ids,
    as the `refunded` receiver finds them (`patients.service.cancel_work_orders_for_refund`);
    a retainers work order is approved once requested from the maker (11.13)."""
    return WorkOrder.objects.filter(
        Q(order_id=order.pk) | Q(order_line_id__in=list(order.lines.values_list('pk', flat=True))),
        stage=stages.APPROVED).exists()


def cancel_block(order):
    """None when `order` can be cancelled with a full refund, else why not: ``not_paid``,
    ``subscription`` (a subscription order: deferred), ``refund_open`` (a refund of it is
    pending or needs attention: resolve it first) or ``case_approved`` (a work order of it is
    approved). The one rule of the single read (`build_one`) and of the write's pre-check before
    the gateway is called, which is the only guard: the `refunded` receiver never refuses (an
    approved work order approved after this check is left as it is, with a Sentry alert)."""
    if order.state != Order.PAID:
        return 'not_paid'
    if order.kind != Order.SERVICE:
        return 'subscription'
    if order.refunds.filter(state__in=(Refund.PENDING, Refund.NEEDS_ATTENTION)).exists():
        return 'refund_open'
    if has_approved_work_order(order):
        return 'case_approved'
    return None


_BLOCK_CODES = {'subscription': contract_errors.SUBSCRIPTION_ORDER,
                'refund_open': contract_errors.REFUND_OPEN,
                'case_approved': contract_errors.CASE_APPROVED}


def cancel_with_refund(object_id, expected_version, changes, *, actor):
    """Apply a remote write's `changes` (``state`` ``refunded``, ``refund_reason``, optional
    ``refund_note``: already checked by the contract and the role's writable fields) to the
    order `object_id` as `actor` (`payments.service.admin_actor`): the order's full refund,
    `payments.refunds.refund`. Called by `integration.remote.remote_write` OUTSIDE any
    transaction (the gateway is called in between) with the key already committed.

    Refused before anything is written or sent: not the expected version, or no longer paid
    (`StaleVersion`), a subscription order, a refund already open, an approved work order
    (`WriteRefused`: ``subscription_order``, ``refund_open``, ``case_approved``), a refund by
    hand without a note (``note_required``), numbering on hold (``numbering_on_hold``).
    The gateway refusing is ``refund_refused`` (the refund is `failed`, the order stays
    paid). A gateway with no usable answer, or a settlement that failed after the gateway
    refunded, leaves the refund `needs_attention`: that is a success answer, the record then
    shows it. The `refunded` receiver never refuses: a work order approved after the
    pre-check is left as it is (Sentry alert by order UUID) and the refund settles.
    Returns the order, read again."""
    order = Order.objects.filter(pk=object_id).first()
    if order is None:
        raise RecordGone(object_id)
    if order.version != expected_version:
        raise StaleVersion(order.version)
    block = cancel_block(order)
    if block == 'not_paid':
        raise StaleVersion(order.version)
    if block is not None:
        raise WriteRefused(_BLOCK_CODES[block])
    by_hand = refund_by_hand(order)
    note = (changes.get('refund_note') or '').strip()
    if by_hand and not note:
        raise WriteRefused(contract_errors.NOTE_REQUIRED)
    try:
        refunds.refund(order, expected_version=expected_version, actor=actor,
                       reason=changes['refund_reason'], manual=by_hand, note=note)
    except service.StaleVersion as stale:
        raise StaleVersion(stale.current) from None
    except service.InvalidTransition:
        raise StaleVersion(Order.objects.values_list('version', flat=True).get(pk=order.pk)
                           ) from None
    except refunds.RefundPending:
        raise WriteRefused(contract_errors.REFUND_OPEN) from None
    except invoices.NumberingOnHold:
        raise WriteRefused(contract_errors.NUMBERING_ON_HOLD) from None
    except refunds.RefundFailed:
        raise WriteRefused(contract_errors.REFUND_REFUSED) from None
    except refunds.BadRefund as bad:
        # The pre-checks above make this a bug or a race (no invoice, no payment): nothing
        # moved. The text never carries the note.
        logger.warning('order %s: the refund was refused (%s)', order.pk, type(bad).__name__)
        raise WriteRefused(contract_errors.REFUND_REFUSED) from None
    except Exception:
        # The settlement rolled back for another reason. After a gateway refund the refund is
        # `needs_attention` (Sentry was told): answered as a success, the record says so.
        # Anything else is raised (the key is freed).
        if refund_state(order) == Refund.NEEDS_ATTENTION:
            return Order.objects.select_related('user').get(pk=order.pk)
        raise
    return Order.objects.select_related('user').get(pk=order.pk)


# --- Record a late bank transfer (epic-sales-finance 13.2, mytp_core 0.52.0) --------------

def reopen_block(order):
    """None when the cancelled or expired `order` can be reopened and paid by a late bank
    transfer, else why not (one of `mytp_core.contracts.SALE_ORDER_REOPEN_BLOCKS`). The one
    rule (`payments.service.reopen_block`) of the single read, of the write's pre-check and of
    the service, which asks it again under the order's lock."""
    return service.reopen_block(order)


_REOPEN_CODES = {'not_reopenable': contract_errors.NOT_REOPENABLE,
                 'voucher_taken': contract_errors.VOUCHER_TAKEN,
                 'included_taken': contract_errors.INCLUDED_TAKEN,
                 'ice_taken': contract_errors.ICE_TAKEN,
                 'patient_busy': contract_errors.PATIENT_BUSY,
                 'patient_gone': contract_errors.PATIENT_GONE}


def reopen_and_pay(object_id, expected_version, changes, *, actor):
    """Apply a remote write's `changes` (``{"state": "paid"}``: already checked by the contract
    and the role's writable fields) to the cancelled or expired order `object_id` as `actor`
    (`payments.service.admin_actor`): `payments.service.reopen_and_pay`, an ordinary atomic
    write (no gateway: `remote_write` with `update`, inside the key's transaction), so a refusal
    anywhere rolls back the key and everything else.

    Refused, nothing written: the version moved (`StaleVersion`), the order cannot be reopened
    or what its cancellation released cannot be taken back (`WriteRefused`: ``not_reopenable``,
    ``voucher_taken``, ``included_taken``, ``ice_taken``, ``patient_busy``, ``patient_gone``:
    `reopen_block`, asked before and again under the lock), numbering on hold
    (``numbering_on_hold``). Returns the order, read again."""
    order = Order.objects.filter(pk=object_id).first()
    if order is None:
        raise RecordGone(object_id)
    if order.version != expected_version:
        raise StaleVersion(order.version)
    block = reopen_block(order)
    if block is not None:
        raise WriteRefused(_REOPEN_CODES[block])
    try:
        service.reopen_and_pay(order, expected_version=expected_version, actor=actor)
    except service.StaleVersion as stale:
        raise StaleVersion(stale.current) from None
    except service.ReopenRefused as refused:
        raise WriteRefused(_REOPEN_CODES[refused.reason]) from None
    except invoices.NumberingOnHold:
        raise WriteRefused(contract_errors.NUMBERING_ON_HOLD) from None
    except service.HookFailed as failed:
        # A receiver refused after every check passed: a race or a bug. Nothing was written;
        # the log names the order and the event only.
        logger.warning('order %s: the reopen was refused by a %s hook', order.pk, failed.event)
        raise Refused('The order could not be reopened: nothing was changed.') from None
    return placed().select_related('user').get(pk=order.pk)
