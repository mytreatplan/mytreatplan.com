"""The one write path of orders (epic-payments entry 1, AD-15, AD-16; user decisions
2026-11-18). Everything that creates or moves an order goes through here.

Creating (`create_order`, `create_subscription_order`): the order is priced by
`subscriptions.service.price_order_for` (a service order) or
`catalogue.pricing.price_subscription` (a subscription purchase) with the buyer's VIES
status, and copied: totals, VAT groups, company, gateways, and per line the priced values and
the provider cost. Nothing here does price arithmetic. It is born in `checkout` with the
buyer's default usable fiscal entity (or the one given); the `created` hook fires there. A
voucher is read again from the catalogue (`voucher_unknown` when it is gone) and checked for
use (`subscriptions.vouchers.check_use`, `voucher_used`) before anything is written; the
redemption itself is reserved, consumed and released by the hooks of `subscriptions.vouchers`. An
order with nothing to pay (0.00) and an entity is paid at creation (no gateway; its `paid`
hook fires too). Without a payment method for a total above 0 no order is started.

Moving: `choose_entity` (checkout only: copies the entity again and re-prices from the
stored line inputs), `start_payment` (freezes the order as `pending_payment` and marks the
entity used, in the same transaction), `mark_paid`, `cancel`, `expire` and `expire_stale`.
Each locks the order (`select_for_update`), checks `expected_version`, raises the version by
one, stores the actor and adds an `OrderChange`; each state change fires its hook inside the
transaction, exactly once (a replay on an order already in the target state does nothing and
fires nothing; a hook that raises rolls the transition back: `HookFailed`).

Payments (entry 2): `start_payment` also opens a `Payment` (one attempt at the gateway; one
open attempt per order: a retry first closes the previous one at the gateway, or is refused
while its session may still be live: `AttemptOpen`). While an attempt is open the order is
frozen: `cancel` is refused and `expire` / `expire_stale` skip it until the attempt's
session timed out. A bank transfer attempt has no session end (epic-ordering 9.17): choosing
it fires `transfer_approved`, `cancel` closes it locally, and `expire_stale` never expires an
order that ever had one. `confirm_payment` is the one way a gateway's payment pays an order (the
webhook task and the return page): the payment was re-read from the gateway, its amount and
currency equal the order's, and it is the order's open attempt; anything else is a payment
that needs staff attention.

A late bank transfer (epic-sales-finance 13.2): `reopen_and_pay` reopens a `cancelled` or
`expired` case order paid by bank transfer and pays it in one transaction, taking back what the
cancellation released (voucher, included cases, ICE, work orders) or refusing with a typed
reason (`ReopenRefused`, `reopen_block`) and moving nothing.
"""
import logging
import uuid
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from accounts import fiscal
from catalogue import pricing, resolver
from catalogue.models import AddOn, Product, Voucher
from invoices import feed
from mytp_core.money import Money
from subscriptions import service as subscriptions_service
from subscriptions import vouchers as voucher_redemptions

from . import gateways, hooks, reference
from .models import Order, OrderChange, OrderLine, Payment

logger = logging.getLogger(__name__)

Actor = subscriptions_service.Actor
DOCTOR, ADMIN, SYSTEM = 'doctor', 'admin', 'system'
SYSTEM_ACTOR = subscriptions_service.SYSTEM_ACTOR
doctor_actor = subscriptions_service.doctor_actor
admin_actor = subscriptions_service.admin_actor

CREATED, ENTITY_CHOSEN, PAYMENT_STARTED = 'created', 'entity_chosen', 'payment_started'
REOPENED = 'reopened'
BANK_TRANSFER = 'bank_transfer'
PAID, CANCELLED, EXPIRED = 'paid', 'cancelled', 'expired'
# How long an order may stay unpaid in `checkout` or `pending_payment` before the
# `expire_orders` job expires it (an order that ever had a bank transfer attempt is never
# expired by the job: epic-ordering 9.17).
EXPIRY_HOURS = 24
_REFERENCE_TRIES = 5


class OrderError(Exception):
    """Base of the refusals below: nothing was changed."""


class StaleVersion(OrderError):
    """The order changed since the caller read it; `current` is its version now."""

    def __init__(self, current):
        super().__init__(f'the order is at version {current}')
        self.current = current


class InvalidTransition(OrderError):
    """The order's state does not allow this move (a paid order cannot be cancelled)."""


class InvalidActor(OrderError):
    """Not an actor: a doctor or an admin user has a UUID, the system has none."""


class EntityRefused(OrderError):
    """The fiscal entity is not one of the buyer's usable entities."""


class NoEntity(OrderError):
    """The order has no usable fiscal entity yet."""


class EntityChanged(OrderError):
    """The order's copy of its fiscal entity is not the entity's current state: choose it
    again (`choose_entity`) before paying."""


class NoPaymentMethod(OrderError):
    """The order needs payment and no gateway is offered."""


class GatewayRefused(OrderError):
    """The gateway is not one of the order's offered gateways."""


class AttemptOpen(OrderError):
    """A payment attempt of the order is open: its gateway session may still be live, so
    the order cannot be cancelled or expired and another attempt cannot be started yet."""


class AmountMismatch(OrderError):
    """The amount received is not the order's total (no partial payments)."""


class ReopenRefused(OrderError):
    """A cancelled or expired order cannot be reopened and paid (`reopen_and_pay`, 13.2):
    `reason` is one of mytp-core's `SALE_ORDER_REOPEN_BLOCKS`. Nothing was changed."""

    def __init__(self, reason):
        super().__init__(f'the order cannot be reopened: {reason}')
        self.reason = reason


class HookFailed(OrderError):
    """A hook receiver raised; the transition was rolled back."""

    def __init__(self, event):
        super().__init__(f'a {event} hook failed')
        self.event = event


def _check_actor(actor):
    if not isinstance(actor, Actor) or actor.type not in (DOCTOR, ADMIN, SYSTEM):
        raise InvalidActor(f'not an actor: {actor!r}')
    if (actor.type == SYSTEM) != (actor.uuid is None):
        raise InvalidActor('the system has no UUID; a doctor or an admin user has one')


# --- Copying the pricing ----------------------------------------------------------------------

_BILL = {name: ('bill_billing_email' if name == 'billing_email' else f'bill_{name}')
         for name in fiscal.FIELDS}


def _country(user):
    return user.country.code if user.country else ''


def _text(amount):
    return str(amount)


def _snapshot_entity(order, entity):
    """Copy the fiscal entity into the order (or empty the copy for None)."""
    for name, target in _BILL.items():
        value = '' if entity is None else getattr(entity, name)
        setattr(order, target, value.code if name == 'country' and value else value)
    order.fiscal_entity = entity
    order.bill_entity_id = entity.pk if entity is not None else None
    order.bill_entity_version = entity.version if entity is not None else None
    order.bill_vies_status = fiscal.vies_status(entity) if entity is not None else ''


def _copy_totals(order, priced):
    order.currency = priced.currency
    order.company_code = priced.company.code
    order.company_legal_name = priced.company.legal_name
    order.gateways = list(priced.gateways)
    order.net_total = priced.net_total.amount
    order.discount_total = priced.discount_total.amount
    order.ice_total = priced.ice_total.amount
    order.voucher_taken = priced.voucher_taken.amount
    order.vat_total = priced.vat_total.amount
    order.total = priced.total.amount
    order.vat_groups = [{'percent': _text(group.percent), 'text': group.text,
                         'base': _text(group.base.amount), 'vat': _text(group.vat.amount)}
                        for group in priced.vat_groups]


def _line_rows(order, priced, asked):
    """The `OrderLine`s (unsaved) of `priced`; `asked` is each line's input: a
    `pricing.OrderLine` for a service order, (subscription, period) for a purchase."""
    rows = []
    for position, (line, wanted) in enumerate(zip(priced.lines, asked), start=1):
        row = OrderLine(
            order=order, position=position, quantity=line.quantity,
            list_amount=line.list_amount.amount, discount_percent=line.discount_percent,
            discount_amount=line.discount.amount, ice=line.ice.amount,
            voucher_share=line.voucher.amount, net=line.net.amount,
            vat_percent=line.vat_percent, vat_text=line.vat_text)
        if line.product is not None:
            product = line.product
            row.product_id, row.code, row.name = product.pk, product.code or '', product.name
            row.add_ons = [{'id': str(add_on.pk), 'code': add_on.code,
                            'name': add_on.name_in('en'),
                            'percent': None if add_on.percent is None else _text(add_on.percent),
                            'amount': None if add_on.amount is None else _text(add_on.amount)}
                           for add_on in wanted.add_ons]
            row.ice_asked = None if wanted.ice is None else wanted.ice.amount
            row.patient_code = wanted.patient_code
            row.maker, row.other_name = wanted.maker, wanted.other_name
            row.shipping = wanted.shipping
            row.work_order_id = wanted.work_order_id
            cost = resolver.cost(product)
            row.provider_cost = (cost.total * line.quantity).amount
            row.cost_complete = bool(cost.complete)
        else:
            subscription, period = wanted[0], wanted[1]
            row.subscription_id, row.period = subscription.pk, period
            row.code = subscription.code or ''
            row.name = subscription.name_in('en') or subscription.code or subscription.tier
            row.provider_cost, row.cost_complete = Decimal('0.00'), True
        rows.append(row)
    return rows


def _inputs(order):
    """The line inputs of a stored order, as pricing takes them."""
    rows = list(order.lines.order_by('position'))
    if order.kind == Order.SUBSCRIPTION:
        row = rows[0]
        subscription = resolver.subscription_by_id(row.subscription_id)
        # Epic-subscriptions 8.7: a month of a running commitment (never its renewal month)
        # keeps its held fee when priced again; since 8.14, of the terms its commitment holds
        # when the row is gone from the catalogue or changed under the same id.
        held_month = (row.period == pricing.MONTHLY
                      and subscriptions_service.is_held_month(order.pk))
        if held_month:
            subscription = subscriptions_service.held_month_row(order.pk) or subscription
        if subscription is None:
            raise pricing.OrderRefused(
                pricing.SUBSCRIPTION_NOT_OFFERED,
                'the subscription is no longer in the catalogue', subject=None)
        if held_month:
            return [(subscription, row.period, Money(row.list_amount, order.currency))]
        # Epic-subscriptions 8.8: a mid-term upgrade order keeps its prorated amount.
        if (row.period == pricing.UPFRONT
                and subscriptions_service.is_upgrade(order.pk)):
            return [(subscription, row.period, None, Money(row.list_amount, order.currency))]
        return [(subscription, row.period)]
    asked = []
    for row in rows:
        product = resolver.product(row.product_id)
        if product is None:
            raise pricing.OrderRefused(pricing.PRODUCT_NOT_OFFERED,
                                       'the product is no longer in the catalogue')
        add_ons = tuple(AddOn.objects.filter(
            pk__in=[item['id'] for item in row.add_ons]).order_by('code', 'id'))
        if len(add_ons) != len(row.add_ons):
            raise pricing.OrderRefused(pricing.ADD_ON_REFUSED,
                                       'an add-on is no longer in the catalogue',
                                       subject=product)
        ice = None if row.ice_asked is None else Money(row.ice_asked, order.currency)
        asked.append(pricing.OrderLine(product, row.quantity, add_ons, ice,
                                       row.patient_code, row.maker, row.other_name,
                                       row.shipping, row.work_order_id))
    return asked


def _price(user, kind, asked, entity, voucher):
    vies = fiscal.vies_status(entity)
    if kind == Order.SUBSCRIPTION:
        (subscription, period, *more), = asked
        held = more[0] if more else None
        amount = more[1] if len(more) > 1 else None
        return pricing.price_subscription(_country(user), subscription, period, vies=vies,
                                          voucher=voucher, doctor=user.uid, held=held,
                                          amount=amount)
    return subscriptions_service.price_order_for(user, asked, vies=vies, voucher=voucher)


def _unknown_voucher():
    raise pricing.OrderRefused(pricing.VOUCHER_UNKNOWN,
                               'the voucher is not in this region\'s catalogue')


def _voucher_of(order):
    if not order.voucher_id:
        return None
    voucher = Voucher.objects.filter(pk=order.voucher_id).first()
    if voucher is None:
        raise pricing.OrderRefused(pricing.VOUCHER_NOT_USABLE,
                                   'the voucher is no longer in the catalogue')
    return voucher


# --- Writing ---------------------------------------------------------------------------------

def _stamp(order, actor, now):
    order.version += 1
    order.actor_type, order.actor_uuid = actor.type, actor.uuid
    order.updated_at = now


def _change(order, actor, event, from_state, now, **detail):
    OrderChange.objects.create(
        order=order, at=now, actor_type=actor.type, actor_uuid=actor.uuid, event=event,
        from_state=from_state, to_state=order.state, version=order.version, detail=detail)


def _fire(event, order):
    try:
        hooks.fire(event, order)
    except Exception as failure:
        logger.error('order %s: a %s hook failed: %s', order.pk, event,
                     type(failure).__name__, exc_info=True)
        raise HookFailed(event) from failure


def lock_order(order_id):
    pk = order_id.pk if isinstance(order_id, Order) else order_id
    order = Order.objects.select_for_update().filter(pk=pk).first()
    if order is None:
        raise OrderError(f'no order {pk}')
    return order


def _check_version(order, expected_version):
    if order.version != expected_version:
        raise StaleVersion(order.version)


def _usable(user, entity):
    """`entity` (a FiscalEntity or its id) when it is one of the user's usable entities."""
    try:
        pk = uuid.UUID(str(getattr(entity, 'pk', entity)))
    except ValueError:
        raise EntityRefused('not a fiscal entity') from None
    found = fiscal.usable_entities(user).filter(pk=pk).first()
    if found is None:
        raise EntityRefused('not one of the buyer\'s usable fiscal entities')
    return found


def _check_patients(user, asked):
    """Every line that names a patient (a case: epic-ordering 9.1, 9.6) must name one of the
    user's own active patients, once per order, in any quantity, and the patient must have
    no blocking work order (`patients.service.blocking_work_order`: a live one, or one
    waiting for another order's bank transfer, 9.8); a live ICE is the one exception, for a
    line that is not an ICE (a TPS or a VirtuaOrtho service follows it). An ICE line must
    name a patient. A line without a patient code is any other product (the test order).
    Raises `OrderRefused` `patient_refused`."""
    from patients import service as patients

    seen = set()
    for wanted in asked:
        code = wanted.patient_code
        is_ice = wanted.product.category == Product.ICE
        if not code:
            if is_ice:
                raise pricing.OrderRefused(
                    pricing.PATIENT_REFUSED, 'a case needs one of your patients',
                    subject=wanted.product)
            continue
        patient = patients.patient_of(user, code)
        if patient is None or code in seen or not _patient_free(patients, patient, is_ice):
            raise pricing.OrderRefused(
                pricing.PATIENT_REFUSED,
                'a service needs one of your patients with no case in progress',
                subject=wanted.product)
        seen.add(code)


def _patient_free(patients, patient, is_ice, exclude_order=None):
    """No blocking work order, or a live ICE followed by a line that is not an ICE. A
    pending bank-transfer work order of another order always blocks; `exclude_order`'s
    own never do (9.8)."""
    blocking = patients.blocking_work_order(patient, exclude_order=exclude_order)
    return patients.may_take_line(blocking, is_ice)


class PatientBusy(OrderError):
    """A patient of the order got a blocking work order (a live one, or another order's
    pending bank-transfer work order) after the order was made: the order was cancelled
    (epic-ordering 9.6, 9.8). Carries no patient name or code."""


def _patients_still_free(order):
    """Whether no patient of the locked service `order` has got a blocking work order since
    the order was made (a live ICE still lets a TPS or a VirtuaOrtho service through; the
    order's own pending bank-transfer work orders never block it, 9.8). The patient must
    still be one of the buyer's active patients."""
    from patients import service as patients
    from patients.models import Patient

    if order.kind != Order.SERVICE or order.user_id is None:
        return True
    for line in order.lines.exclude(patient_code=''):
        patient = Patient.objects.filter(code=line.patient_code, doctor_id=order.user_id,
                                         status=Patient.ACTIVE).first()
        if patient is None:
            return False
        product = resolver.product(line.product_id) if line.product_id else None
        is_ice = product is not None and product.category == Product.ICE
        if not _patient_free(patients, patient, is_ice, exclude_order=order):
            return False
    return True


def _create(user, kind, asked, *, actor, voucher, entity, source='', save_card=False):
    _check_actor(actor)
    if kind == Order.SERVICE:
        _check_patients(user, asked)  # OrderRefused: no order
    if entity is None:
        entity = fiscal.default_entity(user)
    else:
        entity = _usable(user, entity)
    if voucher is not None:
        # The snapshot row as it is now: a code that is gone (unknown, or another region's)
        # is refused with its own reason, and the checks below read the current row.
        voucher = Voucher.objects.filter(pk=voucher.pk).first() or _unknown_voucher()
    priced = _price(user, kind, asked, entity, voucher)  # OrderRefused: no order
    if voucher is not None:
        # One use at a time (epic-subscriptions entry 4): a clear refusal here; two orders
        # racing past this are stopped by the constraints at the `created` hook.
        voucher_redemptions.check_use(voucher, user.uid)
    now = timezone.now()
    for attempt in range(_REFERENCE_TRIES):
        try:
            with transaction.atomic():
                order = Order(
                    user=user, kind=kind, voucher_id=voucher.pk if voucher else None,
                    reference=reference.unused(
                        lambda ref: Order.objects.filter(reference=ref).exists()),
                    actor_type=actor.type, actor_uuid=actor.uuid, created_at=now,
                    updated_at=now, save_card=bool(save_card))
                _copy_totals(order, priced)
                if priced.needs_payment and not gateways.offered(order):
                    raise NoPaymentMethod('no payment method is available for this order')
                _snapshot_entity(order, entity)
                order.save()
                OrderLine.objects.bulk_create(_line_rows(order, priced, asked))
                _change(order, actor, CREATED, '', now,
                        **({'source': source} if source else {}))
                _fire('created', order)
                if not priced.needs_payment and entity is not None:
                    _pay_free(order, actor, now)
                return order
        except IntegrityError:
            # Two orders drew the same reference at once: draw again.
            if attempt == _REFERENCE_TRIES - 1:
                raise


def create_order(user, lines, *, actor, voucher=None, entity=None, source=''):
    """Create the service order of `user` for `lines` (`catalogue.pricing.OrderLine`s),
    optionally with a voucher (`catalogue.models.Voucher`) and a fiscal entity (the
    default usable one when None); see the module docstring. A line's `patient_code` is the
    patient of a case (an ICE needs one of the user's own; any other service may name one,
    and then the same rules hold). `source` (a short word, `cart`) is kept in the `created`
    change's detail. Raises `pricing.OrderRefused`, `EntityRefused` or `NoPaymentMethod`,
    creating nothing."""
    return _create(user, Order.SERVICE, list(lines), actor=actor, voucher=voucher,
                   entity=entity, source=source)


def create_subscription_order(user, subscription, period, *, actor, voucher=None,
                              entity=None, save_card=False, held=None, amount=None):
    """Create the order of buying `subscription` (a `catalogue.models.Subscription`) for a
    `period` (`monthly` or `upfront`): one line with its period, billed by the
    `subscription` rule's company and VAT (for epic-subscriptions entry 5). `save_card`
    (entry 11): its card payment saves the doctor's card for repeat charges
    (`payments.repeat`), and only gateways that save cards are offered (`NoPaymentMethod`
    when none is). `held` (epic-subscriptions 8.7): a month of a running commitment at its
    held fee (`Money`; `pricing.price_subscription`'s `held`), whatever the row's sale
    state; made by the system. `amount` (epic-subscriptions 8.8): a mid-term upgrade's
    prorated difference (`Money`, net; `pricing.price_subscription`'s `amount`), upfront."""
    if amount is not None:
        asked = [(subscription, period, held, amount)]
    else:
        asked = [(subscription, period) if held is None else (subscription, period, held)]
    return _create(user, Order.SUBSCRIPTION, asked, actor=actor,
                   voucher=voucher, entity=entity, save_card=save_card)


def _pay_free(order, actor, now):
    """A 0.00 order is frozen and paid in one move (its entity used, its hook fired)."""
    fiscal.mark_used(order.fiscal_entity)
    before = order.state
    order.state, order.paid_at = Order.PAID, now
    order.pending_at = now
    _stamp(order, actor, now)
    order.save()
    _change(order, actor, PAID, before, now, free=True)
    _fire('paid', order)


def choose_entity(order, entity, *, expected_version, actor):
    """Use `entity` (one of the buyer's usable entities) for the order in `checkout`:
    copy it again and re-price the order from its stored line inputs (its VIES status
    changes the VAT). Also re-copies the same entity after it changed. Returns the
    order."""
    _check_actor(actor)
    with transaction.atomic():
        locked = lock_order(order)
        _check_version(locked, expected_version)
        if locked.state != Order.CHECKOUT:
            raise InvalidTransition('the fiscal entity changes only in checkout')
        if locked.user is None:
            raise InvalidTransition('the buyer\'s account is gone')
        entity = _usable(locked.user, entity)
        asked = _inputs(locked)
        priced = _price(locked.user, locked.kind, asked, entity,
                        _voucher_of(locked))  # OrderRefused: nothing changed
        _copy_totals(locked, priced)
        _snapshot_entity(locked, entity)
        locked.lines.all().delete()
        OrderLine.objects.bulk_create(_line_rows(locked, priced, asked))
        now = timezone.now()
        _stamp(locked, actor, now)
        locked.save()
        _change(locked, actor, ENTITY_CHOSEN, locked.state, now)
        return locked


def start_payment(order, gateway, *, expected_version, actor):
    """Freeze the order as `pending_payment` with `gateway` (one of `gateways.offered`)
    and mark its fiscal entity used, in one transaction; from `pending_payment` (a retry
    after a failure) only the gateway may change. A 0.00 order needs no gateway
    (`gateway` ''): it is paid here. Choosing the bank transfer opens an attempt with no
    session end and fires `transfer_approved` (each time it is chosen). Every patient of a
    service order is checked again first (epic-ordering 9.6): one that got a blocking work
    order since (a live one, or another order's pending bank-transfer work order, 9.8)
    cancels the order (when it can be cancelled) and raises `PatientBusy`. Returns the
    order."""
    try:
        return _start_payment(order, gateway, expected_version=expected_version, actor=actor)
    except PatientBusy:
        pk = getattr(order, 'pk', order)
        try:
            cancel(pk, expected_version=Order.objects.get(pk=pk).version, actor=actor)
        except OrderError:
            logger.warning('order %s: busy patient, and the order could not be cancelled', pk)
        raise


def _start_payment(order, gateway, *, expected_version, actor):
    _check_actor(actor)
    # Gateway calls, outside the lock. A bank transfer attempt is closed later, under the
    # lock, once every check has passed (a refused request must not lose it).
    _cancel_live_attempts(getattr(order, 'pk', order), exclude=BANK_TRANSFER)
    with transaction.atomic():
        locked = lock_order(order)
        _check_version(locked, expected_version)
        if locked.state not in Order.OPEN_STATES:
            raise InvalidTransition(f'an order that is {locked.state} cannot be paid')
        if not _patients_still_free(locked):
            raise PatientBusy('a patient of the order has a case in progress')
        entity = locked.fiscal_entity
        now = timezone.now()
        if locked.state == Order.CHECKOUT:
            if entity is None or not fiscal.is_usable(entity):
                raise NoEntity('the order has no usable fiscal entity')
        elif locked.bill_entity_id is None:
            raise NoEntity('the order has no fiscal entity')
        if locked.state == Order.CHECKOUT and (
                entity.version != locked.bill_entity_version
                or fiscal.vies_status(entity) != locked.bill_vies_status):
            raise EntityChanged('the fiscal entity changed since it was chosen')
        if locked.total <= 0:
            if gateway:
                raise GatewayRefused('an order of 0.00 has no gateway')
            _pay_free(locked, actor, now)
            return locked
        if gateway not in gateways.offered(locked):
            raise GatewayRefused(f'the gateway {gateway!r} is not offered for this order')
        live = _live_attempts(locked, now)
        if [payment for payment in live if payment.gateway != BANK_TRANSFER]:
            raise AttemptOpen('a payment attempt of the order is open')  # one opened since
        # A bank transfer has no session end (epic-ordering 9.17): the order waits for the
        # money until staff record it or someone cancels it.
        session_ends = (None if gateway == BANK_TRANSFER
                        else now + gateways.adapter(gateway).session_lifetime)
        for payment in live:  # the open transfer attempt: closed locally, nothing to cancel
            _set_payment_state(payment, Payment.CLOSED, now)
        before = locked.state
        if before == Order.CHECKOUT:
            fiscal.mark_used(entity)
            locked.pending_at = now
        locked.state, locked.gateway = Order.PENDING_PAYMENT, gateway
        _stamp(locked, actor, now)
        locked.save()
        _change(locked, actor, PAYMENT_STARTED, before, now, gateway=gateway)
        Payment.objects.create(
            order=locked, gateway=gateway, amount=locked.total, currency=locked.currency,
            session_expires_at=session_ends,
            created_at=now, updated_at=now)
        if gateway == BANK_TRANSFER:
            _fire('transfer_approved', locked)
        return locked


def _move(order, to, event, allowed, stamp_field, *, expected_version, actor, now=None):
    """Move the order to `to` once, with its hook: a replay on an order already there
    returns it untouched."""
    _check_actor(actor)
    with transaction.atomic():
        locked = lock_order(order)
        if locked.state == to:
            return locked
        _check_version(locked, expected_version)
        if locked.state not in allowed:
            raise InvalidTransition(f'an order that is {locked.state} cannot be {to}')
        now = now or timezone.now()
        if to in (Order.CANCELLED, Order.EXPIRED) and _live_attempts(locked, now):
            raise AttemptOpen('a payment attempt of the order is open')
        before = locked.state
        locked.state = to
        setattr(locked, stamp_field, now)
        _stamp(locked, actor, now)
        locked.save()
        _change(locked, actor, event, before, now)
        _fire(event, locked)
        return locked


def mark_paid(order, *, expected_version, actor):
    """The payment arrived: `pending_payment` -> `paid`, firing `paid` once. Already paid:
    nothing happens."""
    return _move(order, Order.PAID, PAID, (Order.PENDING_PAYMENT,), 'paid_at',
                 expected_version=expected_version, actor=actor)


def cancel(order, *, expected_version, actor):
    """The buyer gives up: an unpaid order -> `cancelled`, firing `cancelled`. A paid or
    expired order is refused. An open bank transfer attempt is closed here (nothing to
    cancel at a bank), in the same transaction; an open attempt of another gateway still
    refuses (`AttemptOpen`)."""
    with transaction.atomic():
        locked = lock_order(order)  # the order first, then its attempts (as `mark_transfer_paid`)
        if locked.state in Order.OPEN_STATES and locked.version == expected_version:
            _cancel_live_attempts(locked.pk, only=BANK_TRANSFER)
        return _move(locked, Order.CANCELLED, CANCELLED, Order.OPEN_STATES, 'cancelled_at',
                     expected_version=expected_version, actor=actor)


def expire(order, *, expected_version, actor=SYSTEM_ACTOR, now=None):
    """An unpaid order ran out of time -> `expired`, firing `expired`. Refused
    (`AttemptOpen`) while a payment attempt of the order has a live gateway session."""
    return _move(order, Order.EXPIRED, EXPIRED, Order.OPEN_STATES, 'expired_at',
                 expected_version=expected_version, actor=actor, now=now)


def expire_stale(now=None):
    """Expire every `checkout` order created, and every `pending_payment` order frozen,
    more than EXPIRY_HOURS ago (the `expire_orders` job, every 15 minutes), except a
    `pending_payment` order that ever had a bank transfer attempt; each in its own
    transaction, a failing one logged by its UUID and skipped. Returns how many were
    expired. Running it again expires none more. Expires nothing while invoice numbering is
    on hold after a restore: a payment made meanwhile is confirmed once the hold lifts."""
    from invoices.service import numbering_on_hold
    if numbering_on_hold():
        return 0
    now = now or timezone.now()
    cutoff = now - timedelta(hours=EXPIRY_HOURS)
    expired = 0
    # An order that ever had a bank transfer attempt is never expired here (epic-ordering
    # 9.17): staff cancel it by hand.
    transfer = Order.objects.filter(payments__gateway=BANK_TRANSFER).values('pk')
    stale = (Q(state=Order.CHECKOUT, created_at__lt=cutoff)
             | (Q(state=Order.PENDING_PAYMENT, pending_at__lt=cutoff) & ~Q(pk__in=transfer)))
    for pk, version in list(Order.objects.filter(stale).values_list('pk', 'version')):
        try:
            expire(pk, expected_version=version, now=now)
        except (StaleVersion, AttemptOpen):
            continue  # moved meanwhile, or paying now; the next run looks again
        except OrderError as failure:
            logger.error('order %s: not expired: %s', pk, type(failure).__name__)
            continue
        expired += 1
    return expired


def order_of(user, order_id):
    """The order `order_id` when it is `user`'s, else None."""
    if not isinstance(order_id, UUID):
        try:
            order_id = uuid.UUID(str(order_id))
        except ValueError:
            return None
    return Order.objects.filter(pk=order_id, user_id=user.pk).first()


def open_subscription_order(user):
    """`user`'s open subscription order (in checkout or waiting for its payment), newest
    first, or None."""
    return (Order.objects.filter(user_id=user.pk, kind=Order.SUBSCRIPTION,
                                 state__in=Order.OPEN_STATES)
            .order_by('-created_at').first())


def months_paid(order_id):
    """How many payments of the order `order_id` are confirmed: its first payment plus each
    confirmed repeat charge of a period (`Payment.period`, entry 11). For a monthly
    subscription, the months paid (epic-subscriptions 13 earns its included cases by them).
    0 for an unknown order. Reads only."""
    return Payment.objects.filter(order_id=order_id, state=Payment.CONFIRMED).count()


# --- Payment attempts and confirmation (entry 2) ---------------------------------------------

CONFIRMED, STILL_PENDING, FAILED_AT_GATEWAY = 'confirmed', 'pending', 'failed'
AMOUNT_MISMATCH, NOT_PAYABLE = 'amount_mismatch', 'not_payable'


def _live_attempts(order, now):
    """The order's open attempts whose gateway session may still be live; those whose
    session timed out are closed here (the caller holds the order's lock)."""
    live = []
    for payment in order.payments.select_for_update().filter(state=Payment.OPEN):
        if payment.session_expires_at is not None and payment.session_expires_at <= now:
            _set_payment_state(payment, Payment.CLOSED, now)
        else:
            live.append(payment)
    return live


def _set_payment_state(payment, state, now, **fields):
    payment.state, payment.updated_at = state, now
    for name, value in fields.items():
        setattr(payment, name, value)
    payment.save()


def _cancel_live_attempts(order_id, only=None, exclude=None):
    """Before a new attempt: close every live open attempt at its gateway (`cancel_attempt`,
    an HTTP call: no transaction or lock is held) and mark each closed in its own short
    transaction once the gateway confirmed. A gateway that cannot cancel (or is not
    available), or fails to: `AttemptOpen` until the session times out. `only`: just the
    attempts of that gateway; `exclude`: all but that gateway's."""
    now = timezone.now()
    attempts = Payment.objects.filter(order_id=order_id, state=Payment.OPEN)
    if only is not None:
        attempts = attempts.filter(gateway=only)
    if exclude is not None:
        attempts = attempts.exclude(gateway=exclude)
    for payment in attempts:
        if payment.session_expires_at is not None and payment.session_expires_at <= now:
            continue  # timed out: closed under the lock by `_live_attempts`
        found = gateways.adapter(payment.gateway)
        if found is None or not found.supports('cancel_attempt'):
            raise AttemptOpen('the previous attempt is open until its session times out')
        try:
            found.call('cancel_attempt', payment)
        except Exception as failure:  # noqa: BLE001 - any gateway fault: keep it open
            logger.warning('order %s: an attempt was not closed at %s (%s)', order_id,
                           payment.gateway, type(failure).__name__)
            raise AttemptOpen('the previous attempt could not be closed') from failure
        with transaction.atomic():
            locked = Payment.objects.select_for_update().get(pk=payment.pk)
            if locked.state == Payment.OPEN:
                _set_payment_state(locked, Payment.CLOSED, timezone.now())


def open_payment(order):
    """The order's open attempt, or None."""
    return Payment.objects.filter(order_id=getattr(order, 'pk', order),
                                  state=Payment.OPEN).first()


def extend_session(payment, lifetime, now=None):
    """The doctor is sent to the gateway's page now: an open attempt's session may be
    paid until `now + lifetime` (moved forward only; no gateway call). Returns the
    attempt."""
    now = now or timezone.now()
    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        until = now + lifetime
        if locked.state == Payment.OPEN and (locked.session_expires_at is None
                                             or locked.session_expires_at < until):
            _set_payment_state(locked, Payment.OPEN, now, session_expires_at=until)
        return locked


def set_gateway_payment_id(payment, gateway_payment_id):
    """Record the gateway's id of the attempt (an adapter's `start` calls this)."""
    payment.gateway_payment_id = gateway_payment_id
    payment.updated_at = timezone.now()
    payment.save(update_fields=['gateway_payment_id', 'updated_at'])


def fail_payment(payment):
    """The gateway says the attempt failed (the doctor may retry or cancel): an open
    attempt becomes `failed`; any other is left as it is."""
    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        if locked.state == Payment.OPEN:
            _set_payment_state(locked, Payment.FAILED, timezone.now())
        return locked


def report_attention(order_id, what):
    """An error to Sentry (and the log) naming the order by its UUID only (AD-23)."""
    import sentry_sdk
    message = f'payment {what}: order {order_id}'
    logger.warning(message)  # not error: the one explicit capture below reaches Sentry
    with sentry_sdk.new_scope() as scope:
        scope.set_tag('payments.attention', what)
        sentry_sdk.capture_message(message, level='error')


def confirm_payment(payment, gateway_payment):
    """Apply what the gateway reports of `payment` (re-read from the gateway, never from a
    webhook's body): the one path that pays an order, for the webhook task and the return
    page. Idempotent. Returns CONFIRMED, STILL_PENDING, FAILED_AT_GATEWAY, AMOUNT_MISMATCH
    or NOT_PAYABLE.

    Paid at the gateway: the order is paid (`mark_paid`, its `paid` hook once) only when the
    payment is the order's open attempt, the order is `pending_payment` and the gateway's
    amount and currency equal the order's total and currency. A different amount or
    currency, or an order that is not payable (paid already, cancelled, expired, or the
    attempt was closed or replaced since: a retry may switch gateways), leaves the order as
    it is and marks the payment `needs_attention`, with an error to Sentry by order UUID.
    A hook that raises (`HookFailed`) rolls everything back."""
    with transaction.atomic():
        order = lock_order(payment.order_id)
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        now = timezone.now()
        if locked.state == Payment.CONFIRMED:
            return CONFIRMED
        if gateway_payment.status == gateways.FAILED:
            if locked.state == Payment.OPEN:
                _set_payment_state(locked, Payment.FAILED, now)
            return FAILED_AT_GATEWAY
        if gateway_payment.status != gateways.PAID:
            return STILL_PENDING
        if locked.state == Payment.NEEDS_ATTENTION:
            return NOT_PAYABLE
        if (gateway_payment.amount != order.total or gateway_payment.amount != locked.amount
                or gateway_payment.currency != order.currency
                or gateway_payment.currency != locked.currency):
            _set_payment_state(locked, Payment.NEEDS_ATTENTION, now)
            report_attention(order.pk, 'amount or currency differs')
            return AMOUNT_MISMATCH
        if locked.state != Payment.OPEN or order.state != Order.PENDING_PAYMENT:
            _set_payment_state(locked, Payment.NEEDS_ATTENTION, now)
            report_attention(order.pk, 'confirmed for an order that is not payable')
            return NOT_PAYABLE
        mark_paid(order, expected_version=order.version, actor=SYSTEM_ACTOR)
        _set_payment_state(locked, Payment.CONFIRMED, now, confirmed_at=now)
        feed.send_payment(locked)
        return CONFIRMED


def mark_transfer_paid(order, amount, *, expected_version, actor):
    """Staff (or the system) recorded that a bank transfer of `amount` arrived (epic-payments
    entry 5): the order's open `bank_transfer` attempt is `confirmed` and the order is
    paid (`mark_paid`, its `paid` hook once), in one transaction. Refused, changing
    nothing: `InvalidTransition` unless the order is `pending_payment` (an expired or
    cancelled order is re-sold or refunded by hand), `NoPaymentMethod` without an open
    transfer attempt, `AmountMismatch` unless `amount` equals the total, `StaleVersion`.
    An order already paid by this service is returned unchanged."""
    _check_actor(actor)
    if actor.type == DOCTOR:
        raise InvalidActor('a transfer is recorded by staff or the system')
    currency = getattr(amount, 'currency', None)
    if currency is not None and str(currency) != order.currency:
        raise AmountMismatch('the currency is not the order\'s')
    amount = getattr(amount, 'amount', amount)
    try:
        amount = Decimal(str(amount))
    except ArithmeticError:
        raise AmountMismatch('not an amount') from None
    with transaction.atomic():
        locked = lock_order(order)
        if locked.state == Order.PAID and locked.payments.filter(
                gateway=BANK_TRANSFER, state=Payment.CONFIRMED).exists():
            return locked
        _check_version(locked, expected_version)
        if locked.state != Order.PENDING_PAYMENT:
            raise InvalidTransition(f'an order that is {locked.state} cannot be paid')
        attempt = locked.payments.select_for_update().filter(
            state=Payment.OPEN, gateway=BANK_TRANSFER).first()
        if attempt is None:
            raise NoPaymentMethod('the order has no open bank transfer')
        if amount != locked.total:
            raise AmountMismatch('the amount is not the order\'s total')
        now = timezone.now()
        paid = mark_paid(locked, expected_version=locked.version, actor=actor)
        _set_payment_state(attempt, Payment.CONFIRMED, now, confirmed_at=now)
        feed.send_payment(attempt)
        return paid


# --- A late bank transfer (epic-sales-finance 13.2) -------------------------------------------

REOPENABLE_STATES = (Order.CANCELLED, Order.EXPIRED)


def _late_attempt(order):
    """The bank transfer attempt a late transfer confirms: the order's latest `closed` one
    (`cancel` closes it) or, for an order expired before 9.17, an `open` one. None when there
    is none, or its amount is not the order's total. The reopen confirms that attempt itself
    (`closed` -> `confirmed`) rather than opening a new one: the money is already in the bank,
    and there is no gateway session to open (and `payments_payment_one_open` is not touched)."""
    attempt = (order.payments.filter(gateway=BANK_TRANSFER,
                                     state__in=(Payment.CLOSED, Payment.OPEN))
               .order_by('-created_at', '-id').first())
    if attempt is None or attempt.amount != order.total or attempt.currency != order.currency:
        return None
    return attempt


def reopen_block(order):
    """None when the cancelled or expired `order` can be reopened and paid by a late bank
    transfer, else why not, one of mytp-core's `SALE_ORDER_REOPEN_BLOCKS`: ``not_reopenable``
    (not a cancelled or expired case order paid by bank transfer, with a transfer attempt),
    then ``voucher_taken``, ``included_taken``, ``ice_taken``, ``patient_gone`` or
    ``patient_busy`` (what the cancellation released cannot be taken back). The one rule of
    the single read, the write's pre-check and `reopen_and_pay` (which asks it again under the
    order's lock). Reads only."""
    from patients import ice as ice_credits
    from patients import service as patients
    from subscriptions import included

    if (order.state not in REOPENABLE_STATES or order.kind != Order.SERVICE
            or order.gateway != BANK_TRANSFER or order.user_id is None
            or _late_attempt(order) is None):
        return 'not_reopenable'
    return (voucher_redemptions.retake_block(order) or included.retake_block(order)
            or ice_credits.retake_block(order) or patients.retake_block(order))


def reopen_and_pay(order, *, expected_version, actor):
    """A bank transfer arrived after staff cancelled the order (or, before 9.17, after it
    expired): in one transaction, take back what the cancellation released (the voucher
    redemption, the included-case uses, the ICE deductions and the work orders, as
    `pending_payment` rows), reopen the order (`cancelled` or `expired` -> `pending_payment`,
    the `reopened` change) and pay it (`mark_paid`: its `paid` hooks, the invoice dated today
    among them) with the bank transfer attempt confirmed for the order's own total. Nothing is
    recomputed: the prices and the invoice come from the order's lines.

    Refused, changing nothing (the whole transaction rolls back): `InvalidActor` (a doctor),
    `StaleVersion`, `ReopenRefused` (`reason`: see `reopen_block`, checked again under the
    order's lock; the re-take refusing is the same reasons) and `invoices.NumberingOnHold`
    (a restore hold). A hook that raises is `HookFailed`. Returns the paid order."""
    from invoices import service as invoices
    from patients import ice as ice_credits
    from patients import service as patients
    from subscriptions import included

    _check_actor(actor)
    if actor.type == DOCTOR:
        raise InvalidActor('a late transfer is recorded by staff or the system')
    with transaction.atomic():
        locked = lock_order(order)
        _check_version(locked, expected_version)
        block = reopen_block(locked)
        if block is not None:
            raise ReopenRefused(block)
        if invoices.numbering_on_hold():
            raise invoices.NumberingOnHold('numbering is on hold after a restore')
        try:
            voucher_redemptions.retake(locked)
            included.retake(locked)
            ice_credits.retake(locked)
            patients.restore_work_orders_for_reopen(locked)
        except voucher_redemptions.VoucherTaken:
            raise ReopenRefused('voucher_taken') from None
        except included.IncludedTaken:
            raise ReopenRefused('included_taken') from None
        except ice_credits.IceTaken:
            raise ReopenRefused('ice_taken') from None
        except patients.RetakeRefused as refused:
            raise ReopenRefused(refused.reason) from None
        attempt = locked.payments.select_for_update().get(pk=_late_attempt(locked).pk)
        now = timezone.now()
        before = locked.state
        locked.state = Order.PENDING_PAYMENT
        _stamp(locked, actor, now)
        locked.save()
        _change(locked, actor, REOPENED, before, now)
        paid = mark_paid(locked, expected_version=locked.version, actor=actor)
        _set_payment_state(attempt, Payment.CONFIRMED, now, confirmed_at=now)
        feed.send_payment(attempt)
        return paid


def needs_attention(order):
    """Whether a confirmed payment of the order could not pay it (the doctor sees an error
    message, staff check it)."""
    return order.payments.filter(state=Payment.NEEDS_ATTENTION).exists()
