"""The one function that prices an order (epic-catalogue entry 12, AD-7, AD-16; user
decisions 2026-11-13). Ordering, subscriptions and payments call it through
`catalogue.resolver` (which exposes every name here) and never compute a price, a VAT
amount or a voucher share of their own.

`price_order(billing_country, subscription, lines, *, vies, voucher=None, doctor=None,
day=None)` prices a service order; `price_subscription(billing_country, subscription,
period, *, vies, voucher=None, doctor=None, day=None)` prices the purchase of a
subscription (`monthly` or `upfront`). Both return a `PricedOrder` or raise
`OrderRefused` with a stable `reason` (the `REFUSALS` codes) and the object it names
(`subject`). They read the snapshot tables only: nothing is written or reserved.

Inputs:

- `billing_country`: the fiscal entity's country once it exists, the profile's country
  until then (an alpha-2 code). It decides the country group, so the billing rules, and
  the reverse charge. A country this region does not serve has no group: refused.
- `subscription`: the doctor's subscription (a `Subscription`, standard or manual).
- `lines`: `OrderLine`s (a product, its quantity, its add-ons and an optional ICE credit
  as `Money`).
- `vies`: the VIES status of the doctor's VAT number, one of `VIES_STATUSES`.
- `voucher`: a `Voucher` row, or None; `doctor`: the doctor's client UUID (a voucher
  that names a doctor is refused without it, or for another one); `day`: the date in
  Madrid time (today when None).

Each line, in this order (AD-16):

1. its list amount: net price × quantity with its add-ons (`resolver.price` without the
   discount), and its price after the subscription discount (`resolver.price`); the
   discount amount is the difference;
2. the ICE credit, on the lines the caller names (at most one per patient code:
   epic-ordering 9.7): a planning line only (`PLANNING_CATEGORIES`), in the order's
   currency; what exceeds the line is lost;
3. the voucher, spread over the lines in proportion to each line's amount after the
   discount and the ICE credit: each share rounded down to the cent, the remaining cents
   given one by one to the lines in order, never past a line's amount; what exceeds the
   order is lost;
4. the line's net amount (never below 0.00), and its VAT rate and text from its rule.

VAT (AD-7): the reverse charge applies when VIES is `valid`, the billing country is
another than the billing company's and the rule has a reverse-charge text: rate 0 with
that text. Otherwise the rule's rate is charged (with its exemption text at a rate of 0).
VAT is computed per order: one amount per (rate, text), on the sum of the lines at that
rate, rounded half up to the cent.

One order has one billing company and one currency (refused otherwise, never split). The
gateways are those every line's rule allows for the billing country (a rule may limit a
gateway to some countries of its group: `BillingRule.gateways_for`, mytp-core 0.29.0) and
the region profile has, in the first line's rule order; an order of 0.00 needs none; an order above 0 with no common gateway
is priced and flagged `no_payment_method`.

"Offered" is what `resolver.offers_under(subscription, day, country)` means; with no
billing rule typed at all there is no company, so every order is refused. `price_order`'s
optional `held=True` (epic-subscriptions entry 1) prices under a subscription the doctor
holds: a deactivated one offers as an active one (`price_subscription`, a purchase, has
no such argument: a deactivated subscription is not sold).
"""
import uuid
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings

from mytp_core.contracts import AddOnRefused, QuantityRefused, line_price
from mytp_core.money import CURRENCIES, Money

# catalogue.resolver reads this module's names lazily (its `__getattr__`), so importing it
# here is not circular.
from . import resolver
from .models import Product, Voucher

__all__ = ['OrderLine', 'OrderRefused', 'PLANNING_CATEGORIES', 'PricedLine', 'PricedOrder',
           'REFUSALS', 'SUBSCRIPTION_PERIODS', 'VatGroup', 'VIES_INVALID',
           'VIES_NOT_APPLICABLE', 'VIES_PENDING', 'VIES_STATUSES', 'VIES_VALID',
           'price_order', 'price_subscription', 'subscription_sold', 'MONTHLY', 'UPFRONT',
           # The refusal codes (`OrderRefused.reason`).
           'NO_LINES', 'COUNTRY_NOT_SERVED', 'NO_BILLING_RULES', 'PRODUCT_NOT_OFFERED',
           'QUANTITY_REFUSED', 'ADD_ON_REFUSED', 'TWO_COMPANIES', 'TWO_CURRENCIES',
           'ICE_TWICE', 'ICE_NOT_PLANNING', 'ICE_CURRENCY', 'VOUCHER_NOT_USABLE',
           'VOUCHER_TYPE', 'VOUCHER_CURRENCY', 'VOUCHER_DOCTOR', 'VOUCHER_USED',
           'VOUCHER_UNKNOWN', 'SUBSCRIPTION_NOT_OFFERED', 'PERIOD_NOT_OFFERED',
           'PATIENT_REFUSED', 'VOUCHER_NOTHING_TO_COVER', 'VOUCHER_PERIOD']

VIES_VALID, VIES_INVALID = 'valid', 'invalid'
VIES_PENDING, VIES_NOT_APPLICABLE = 'pending', 'not_applicable'
VIES_STATUSES = (VIES_VALID, VIES_INVALID, VIES_PENDING, VIES_NOT_APPLICABLE)

# The product categories that may take an ICE credit (user decision 2026-11-13).
PLANNING_CATEGORIES = (Product.TPS_BRANDED, Product.TPS_IN_HOUSE, 'virtuaortho_one',
                       'virtuaortho_digitaltwin')

MONTHLY, UPFRONT = 'monthly', 'upfront'
SUBSCRIPTION_PERIODS = (MONTHLY, UPFRONT)

# Why an order is refused: `OrderRefused.reason`.
NO_LINES = 'no_lines'
COUNTRY_NOT_SERVED = 'country_not_served'
NO_BILLING_RULES = 'no_billing_rules'
PRODUCT_NOT_OFFERED = 'product_not_offered'
QUANTITY_REFUSED = 'quantity_refused'
ADD_ON_REFUSED = 'add_on_refused'
TWO_COMPANIES = 'two_companies'
TWO_CURRENCIES = 'two_currencies'
ICE_TWICE = 'ice_twice'
ICE_NOT_PLANNING = 'ice_not_planning'
ICE_CURRENCY = 'ice_currency'
VOUCHER_NOT_USABLE = 'voucher_not_usable'
VOUCHER_TYPE = 'voucher_type'
VOUCHER_CURRENCY = 'voucher_currency'
VOUCHER_DOCTOR = 'voucher_doctor'
VOUCHER_USED = 'voucher_used'
VOUCHER_UNKNOWN = 'voucher_unknown'
VOUCHER_NOTHING_TO_COVER = 'voucher_nothing_to_cover'
SUBSCRIPTION_NOT_OFFERED = 'subscription_not_offered'
PERIOD_NOT_OFFERED = 'period_not_offered'
# A case line without one of the doctor's own patients that is free to order a case for
# (epic-ordering 9.1); raised by payments.service, never by the pricing itself.
PATIENT_REFUSED = 'patient_refused'
# A voucher posted with a monthly subscription purchase (epic-subscriptions 8.5: a voucher
# applies to the year upfront only); raised by subscriptions.service, never by the pricing.
VOUCHER_PERIOD = 'voucher_period'
REFUSALS = (NO_LINES, COUNTRY_NOT_SERVED, NO_BILLING_RULES, PRODUCT_NOT_OFFERED,
            QUANTITY_REFUSED, ADD_ON_REFUSED, TWO_COMPANIES, TWO_CURRENCIES, ICE_TWICE,
            ICE_NOT_PLANNING, ICE_CURRENCY, VOUCHER_NOT_USABLE, VOUCHER_TYPE,
            VOUCHER_CURRENCY, VOUCHER_DOCTOR, VOUCHER_USED, VOUCHER_UNKNOWN,
            SUBSCRIPTION_NOT_OFFERED, PERIOD_NOT_OFFERED, PATIENT_REFUSED,
            VOUCHER_NOTHING_TO_COVER, VOUCHER_PERIOD)


class OrderRefused(ValueError):
    """An order that cannot be priced: `reason` (one of `REFUSALS`), the object it names
    (`subject`: a product, a voucher, a subscription, a country code, or None) and,
    for `voucher_not_usable`, the voucher's state (`detail`)."""

    def __init__(self, reason, message, subject=None, detail=None):
        super().__init__(message)
        self.reason, self.subject, self.detail = reason, subject, detail


@dataclass(frozen=True)
class OrderLine:
    """One line asked for: a product (a `Product`), its quantity, its add-ons (`AddOn`
    rows) and the ICE credit it takes (`Money`, or None). `patient_code` (epic-ordering
    9.1) is the patient the line is a case for: the order keeps it, and the pricing allows one
    ICE credit per patient code (9.7)."""
    product: Product
    quantity: int = 1
    add_ons: tuple = ()
    ice: Money | None = None
    patient_code: str = ''
    # Epic-ordering 9.6: the maker chosen, its name for `other`, and a copy of the shipping
    # address (a dict) of a VirtuaOrtho line; the pricing ignores them, the order keeps them.
    maker: str = ''
    other_name: str = ''
    shipping: dict | None = None
    # Epic-ordering 9.9: the manual work order the line pays for (its UUID), None for any
    # other line; the pricing ignores it, the order line keeps it.
    work_order_id: object = None


@dataclass(frozen=True)
class PricedLine:
    """One priced line: `product` (None for a subscription's own price, then `period`
    says which), its quantity, its list amount (after add-ons and quantity, before the
    discount), the discount percent and amount, the ICE credit and voucher share taken,
    its net amount and its VAT percent and text ('' when none)."""
    product: Product | None
    quantity: int
    list_amount: Money
    discount_percent: Decimal
    discount: Money
    ice: Money
    voucher: Money
    net: Money
    vat_percent: Decimal
    vat_text: str
    period: str | None = None


@dataclass(frozen=True)
class VatGroup:
    """The VAT of the lines at one rate and text: their summed net `base` and `vat`."""
    percent: Decimal
    text: str
    base: Money
    vat: Money


@dataclass(frozen=True)
class PricedOrder:
    """A priced order: its billing `company` (a `BillingCompany`), `currency`, `lines`,
    `vat_groups`, the totals (`net_total` + `vat_total` = `total`; `discount_total`,
    `ice_total`, `voucher_taken`), the `gateways` (in order; empty when nothing is to
    pay), `needs_payment` (total above 0) and `no_payment_method` (it needs payment and
    no gateway is common to its lines and the region)."""
    company: object
    currency: str
    lines: tuple
    vat_groups: tuple
    net_total: Money
    discount_total: Money
    ice_total: Money
    voucher_taken: Money
    vat_total: Money
    total: Money
    gateways: tuple
    needs_payment: bool
    no_payment_method: bool


@dataclass
class _Line:
    """A line during pricing: what the shared arithmetic needs."""
    product: object
    quantity: int
    list_amount: Money
    discount_percent: Decimal
    discounted: Money
    rule: object
    ice: Money | None = None
    period: str | None = None
    patient_code: str = ''


def _group(billing_country):
    group = resolver.country_group(billing_country)
    if group is None:
        raise OrderRefused(COUNTRY_NOT_SERVED,
                           f'the country {billing_country!r} is not served by this region',
                           subject=billing_country)
    if not resolver.has_billing_rules():
        raise OrderRefused(NO_BILLING_RULES,
                           'the catalogue has no billing rules: no company bills')
    return group


def _check_vies(vies):
    if vies not in VIES_STATUSES:
        raise ValueError(f'vies is one of {", ".join(VIES_STATUSES)}, not {vies!r}')


def price_order(billing_country, subscription, lines, *, vies, voucher=None, doctor=None,
                day=None, held=False):
    """The `PricedOrder` of a service order, or `OrderRefused`: see the module
    docstring. A voucher must be of type `try_me`. `held`: the subscription is one the
    doctor holds, offered as an active one when deactivated (`resolver.offers_under`;
    epic-subscriptions entry 1, through `subscriptions.service.price_order_for`)."""
    _check_vies(vies)
    day = day or resolver.today()
    lines = list(lines)
    if not lines:
        raise OrderRefused(NO_LINES, 'the order has no lines')
    group = _group(billing_country)
    offered = {found.pk for found, _price in resolver.offers_under(
        subscription, day, country=billing_country, held=held)}
    priced = []
    for asked in lines:
        product = asked.product
        if product.pk not in offered:
            raise OrderRefused(PRODUCT_NOT_OFFERED,
                               f'the product {product.code or product.pk} is not offered '
                               'to this doctor', subject=product)
        add_ons = list(asked.add_ons)
        try:
            discounted = resolver.price(product, subscription, add_ons, asked.quantity)
        except QuantityRefused as refusal:
            raise OrderRefused(QUANTITY_REFUSED, f'the product {product.code or product.pk}:'
                               f' {refusal}', subject=product) from None
        except AddOnRefused as refusal:
            raise OrderRefused(ADD_ON_REFUSED, str(refusal), subject=product) from None
        list_amount = line_price(product.net_price, quantity=asked.quantity,
                                 **resolver.add_on_terms(add_ons))
        priced.append(_Line(product, asked.quantity, list_amount,
                            resolver.discount_percent(product, subscription), discounted,
                            resolver.billing_rule_for(group, product.category),
                            ice=asked.ice, patient_code=asked.patient_code or ''))
    return _price(billing_country, priced, vies, voucher, Voucher.TRY_ME, doctor, day)


def subscription_sold(subscription, rule):
    """Whether `subscription` can be bought under `rule` (its group's `subscription`
    category rule, or None): the row is active, the rule exists, is available and is in
    a known currency, and a priced row is in the rule's currency. `price_subscription`
    refuses anything else (`subscription_not_offered`); the upgrade screen lists only
    these (epic-subscriptions entry 2). Story 5.18: a row past its `sold_until` (Madrid
    today) is not sold, like a deactivated one; the held-fee branch of `price_subscription`
    never asks."""
    return bool(subscription.active and subscription.sold_on(resolver.today())
                and rule is not None and rule.available
                and rule.currency in CURRENCIES
                and (subscription.free or subscription.price_currency == rule.currency))


def price_subscription(billing_country, subscription, period, *, vies, voucher=None,
                       doctor=None, day=None, held=None, amount=None):
    """The `PricedOrder` of buying a subscription for a `period` (`monthly` or
    `upfront`: its monthly price, or a year upfront), or `OrderRefused`. Billed by the
    `subscription` category rule of the billing country's group (company, VAT, gateways
    and currency, as a product's); a voucher must be of type `subscription`. A free
    subscription is priced at 0.00 in the rule's currency.

    `held` (epic-subscriptions 8.7, user decision 2026-11-29): a month of a running monthly
    commitment, at the fee held for it (`Money`, the commitment's first month): the row is
    priced at that amount whatever its sale state or catalogue price today (no voucher);
    the rule must still exist, be available and be in that currency
    (`subscription_not_offered` otherwise).

    `amount` (epic-subscriptions 8.8, user decisions 2026-11-29): a mid-term upgrade of an
    annual record, the prorated difference (`Money`, net, computed by
    `subscriptions.service`) charged once for the bought row upfront (no voucher). The row
    must still be sold under the rule (as a purchase) and the amount be in the rule's
    currency (`subscription_not_offered` otherwise); VAT and gateways as any purchase."""
    _check_vies(vies)
    if period not in SUBSCRIPTION_PERIODS:
        raise ValueError(f'period is one of {", ".join(SUBSCRIPTION_PERIODS)}, '
                         f'not {period!r}')
    if held is not None and amount is not None:
        raise ValueError('a held fee and an upgrade amount are never given together')
    day = day or resolver.today()
    group = _group(billing_country)
    rule = resolver.billing_rule_for(group, resolver.SUBSCRIPTION_CATEGORY)
    name = subscription.code or subscription.pk
    if held is not None:
        if period != MONTHLY or voucher is not None:
            raise ValueError('a held fee prices a month of a commitment, without a voucher')
        if not (rule is not None and rule.available and rule.currency in CURRENCIES
                and held.currency == rule.currency):
            raise OrderRefused(SUBSCRIPTION_NOT_OFFERED,
                               f'the subscription {name} cannot be billed to this doctor',
                               subject=subscription)
        line = _Line(None, 1, held, Decimal('0.00'), held, rule, period=period)
        return _price(billing_country, [line], vies, None, Voucher.SUBSCRIPTION, doctor, day)
    if not subscription_sold(subscription, rule):
        raise OrderRefused(SUBSCRIPTION_NOT_OFFERED,
                           f'the subscription {name} is not offered to this doctor',
                           subject=subscription)
    if amount is not None:
        if period != UPFRONT or voucher is not None or subscription.free:
            raise ValueError('an upgrade amount prices a paid level upfront, without a '
                             'voucher')
        if amount.currency != rule.currency or amount.amount < 0:
            raise OrderRefused(SUBSCRIPTION_NOT_OFFERED,
                               f'the subscription {name} cannot be billed to this doctor',
                               subject=subscription)
        line = _Line(None, 1, amount, Decimal('0.00'), amount, rule, period=period)
        return _price(billing_country, [line], vies, None, Voucher.SUBSCRIPTION, doctor, day)
    if subscription.free:
        amount = Money.zero(rule.currency)
    else:
        amount = (subscription.monthly_price if period == MONTHLY
                  else subscription.upfront_price)
        if amount is None:
            raise OrderRefused(PERIOD_NOT_OFFERED,
                               f'the subscription {name} is not sold {period}',
                               subject=subscription)
    line = _Line(None, 1, amount, Decimal('0.00'), amount, rule, period=period)
    return _price(billing_country, [line], vies, voucher, Voucher.SUBSCRIPTION, doctor, day)


def _price(billing_country, lines, vies, voucher, voucher_type, doctor, day):
    """The shared arithmetic: one company and currency, the ICE credit, the voucher, VAT
    and the gateways."""
    companies = {line.rule.company_id for line in lines}
    if len(companies) > 1:
        raise OrderRefused(TWO_COMPANIES, 'the lines are billed by two companies')
    currencies = {line.list_amount.currency for line in lines}
    if len(currencies) > 1:
        raise OrderRefused(TWO_CURRENCIES, 'the lines are in two currencies')
    currency = currencies.pop()
    company = lines[0].rule.company
    zero = Money.zero(currency)

    # The ICE credit, on the lines the caller names: one per patient code (epic-ordering
    # 9.7; lines without a patient code count as one patient).
    credited = [line.patient_code for line in lines if line.ice is not None]
    if len(credited) != len(set(credited)):
        raise OrderRefused(ICE_TWICE, 'only one line per patient may take the ICE credit')
    bases = []
    for line in lines:
        taken = zero
        if line.ice is not None:
            if line.product is None or line.product.category not in PLANNING_CATEGORIES:
                raise OrderRefused(ICE_NOT_PLANNING, 'only a planning line takes the ICE '
                                   'credit', subject=line.product)
            if line.ice.currency != currency:
                raise OrderRefused(ICE_CURRENCY, f'the ICE credit is in {line.ice.currency}'
                                   f', the order in {currency}', subject=line.product)
            if line.ice.amount < 0:
                raise ValueError('an ICE credit is never negative')
            taken = min(line.ice, line.discounted)
        line.ice = taken
        bases.append(line.discounted - taken)

    shares = [zero] * len(lines)
    if voucher is not None:
        _check_voucher(voucher, voucher_type, currency, doctor, day)
        if not any(base.amount > 0 for base in bases):
            # Epic-ordering 9.6: a voucher is not spent on an order that costs nothing.
            raise OrderRefused(VOUCHER_NOTHING_TO_COVER,
                               f'the order is already 0.00: the voucher {voucher.display_code}'
                               ' would cover nothing', subject=voucher)
        shares = _spread(min(voucher.money, sum(bases, zero)), bases)

    country = resolver.normal_country(billing_country)
    priced, groups = [], {}
    for line, base, share in zip(lines, bases, shares):
        rule = line.rule
        if (vies == VIES_VALID and country != (rule.company.country or '').upper()
                and rule.reverse_charge_text):
            percent, text = Decimal('0.00'), rule.reverse_charge_text
        else:
            percent = rule.vat_percent
            text = rule.exemption_text if rule.exempt else ''
        net = base - share
        priced.append(PricedLine(
            product=line.product, quantity=line.quantity, list_amount=line.list_amount,
            discount_percent=line.discount_percent,
            discount=line.list_amount - line.discounted, ice=line.ice, voucher=share,
            net=net, vat_percent=percent, vat_text=text, period=line.period))
        groups[(percent, text)] = groups.get((percent, text), zero) + net
    vat_groups = tuple(VatGroup(percent, text, base, base * (percent / Decimal(100)))
                       for (percent, text), base in groups.items())

    net_total = sum((line.net for line in priced), zero)
    vat_total = sum((group.vat for group in vat_groups), zero)
    total = net_total + vat_total
    needs_payment = total > zero
    gateways = ()
    if needs_payment:
        common = set(settings.REGION_PROFILE.gateways)
        for line in lines:
            common &= set(line.rule.gateways_for(country))
        gateways = tuple(gateway for gateway in lines[0].rule.gateways_for(country)
                         if gateway in common)
    return PricedOrder(
        company=company, currency=currency, lines=tuple(priced), vat_groups=vat_groups,
        net_total=net_total,
        discount_total=sum((line.discount for line in priced), zero),
        ice_total=sum((line.ice for line in priced), zero),
        voucher_taken=sum(shares, zero), vat_total=vat_total, total=total,
        gateways=gateways, needs_payment=needs_payment,
        no_payment_method=needs_payment and not gateways)


def _check_voucher(voucher, voucher_type, currency, doctor, day):
    state = resolver.voucher_state(voucher, day)
    code = voucher.display_code
    if state != resolver.USABLE:
        raise OrderRefused(VOUCHER_NOT_USABLE, f'the voucher {code} is not usable: {state}',
                           subject=voucher, detail=state)
    if voucher.type != voucher_type:
        raise OrderRefused(VOUCHER_TYPE, f'the voucher {code} is a {voucher.type} voucher, '
                           f'not a {voucher_type} one', subject=voucher)
    if voucher.money.currency != currency:
        raise OrderRefused(VOUCHER_CURRENCY, f'the voucher {code} is in '
                           f'{voucher.money.currency}, the order in {currency}',
                           subject=voucher)
    if voucher.client is not None and _uuid(doctor) != voucher.client:
        raise OrderRefused(VOUCHER_DOCTOR, f'the voucher {code} is for another doctor',
                           subject=voucher)


def _uuid(value):
    """`value` (a UUID or its string) as a UUID, or None."""
    try:
        return None if value is None else uuid.UUID(str(value))
    except ValueError:
        return None


def _spread(taken, bases):
    """`taken` (at most the sum of `bases`) in shares proportional to `bases`: each
    rounded down to the cent, the remaining cents one by one to the lines in order, never
    past a line's base."""
    currency = taken.currency
    cents = [int(base.amount * 100) for base in bases]
    whole, total = int(taken.amount * 100), sum(cents)
    if total == 0 or whole <= 0:
        return [Money.zero(currency)] * len(bases)
    shares = [whole * part // total for part in cents]
    left = whole - sum(shares)
    while left > 0:
        for index, part in enumerate(cents):
            if left and shares[index] < part:
                shares[index] += 1
                left -= 1
    return [Money(Decimal(share).scaleb(-2), currency) for share in shares]
