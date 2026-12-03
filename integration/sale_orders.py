"""Sale orders on the admin site (epic-sales-finance 13.1; mytp_core 0.44.0, resource
`sale_order`, area `sales_orders`, read only): the admin site lists the orders of every region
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
import uuid

from django.db.models import Prefetch, Q
from django.db.models.functions import Coalesce

from mytp_core import access
from mytp_core.contracts import sale_order_query, utc_text
from accounts.models import instance_region
from mytp_core.money import Money
from payments.models import Order, OrderLine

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
    `SaleOrderData`)."""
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
        # mytp-core 0.50.0 (13.4) added the refund fields to the record; this portal does not
        # serve them yet (13.4's portal work does), so they are null: no refund state, nothing
        # that blocks a cancel, no refund change's fields.
        'refund_state': None, 'cancel_block': None, 'refund_by_hand': None,
        'refund_reason': None, 'refund_note': None,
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
    """`build` and the lines (the single read)."""
    return {**build(order),
            'lines': [build_line(line, order.currency) for line in order.lines.all()]}
