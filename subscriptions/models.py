"""The subscription a doctor holds (epic-subscriptions entry 1, AD-15, AD-22; user
decisions 2026-11-14): one current record per doctor (`DoctorSubscription`) and one row per
change of it (`SubscriptionChange`).

Written only by `subscriptions.service` (and the backfill migration 0002): every change
checks the record's version, raises it by one, stores who made it and adds a change row.
Read the effective tier through `subscriptions.service.effective`, never from these fields
alone (a cancelled record past its end date, an expired one, a doctor without a record
all count as Basic).

The record names the catalogue subscription by its UUID only (`subscription_id`), with no
database link: every snapshot apply deletes and re-creates the catalogue rows
(catalogue.applier), and it never deletes, blocks on or changes a doctor's record. A Basic
record that is not manual holds the level only (`subscription_id` None): the doctor's
subscription is whichever active standard Basic their country group has today.

Neither model is fed by the snapshot nor listed in the Django admin. Both go with the
user (CASCADE: the purge of erased accounts deletes users through a queryset).
"""
import copy
import uuid
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from catalogue.models import Subscription as CatalogueSubscription
from catalogue.models import SubscriptionTerms


class AppendOnly(RuntimeError):
    """A change row was to be updated or deleted one by one: the change rows are
    append-only (they go only with their record, by CASCADE)."""


# Who made a change (AD-22): a doctor (their `uid`), an admin user (the admin site's
# UUID) or the system (no UUID).
DOCTOR = 'doctor'
ADMIN = 'admin'
SYSTEM = 'system'
ACTOR_TYPES = [(DOCTOR, 'Doctor'), (ADMIN, 'Admin user'), (SYSTEM, 'System')]


class DoctorSubscription(models.Model):
    """A doctor's current subscription record (one per doctor; staff and superusers have
    none).

    `tier`: one of the catalogue's tiers (`catalogue.models.Subscription.TIERS`).
    `subscription_id`: the catalogue subscription held (a standard paid one, or a manual
    one), None for a standard Basic. `started_on` / `ends_on`: dates in Madrid time
    (`catalogue.resolver.today`); `ends_on` None for none. `billing_period`: '' (nothing
    billed), `monthly` or `upfront`. `status`: see STATUSES. `manual`: assigned by an
    administrator; a doctor cannot change it. `renews_as` (epic-subscriptions 8.9): the
    lower level the doctor chose for the next term ('' for the same level; only `advanced`,
    on a standard Premium record), the current term untouched. `version`: raised by one on
    every change (the remote write's version check). `actor_type` / `actor_uuid`: who made
    the last change."""

    # AD-5: crosses sites (the admin site's assignment, entry 10); its UUID primary key
    # is its global id.
    CROSSES_SITES = True

    BASIC = 'basic'
    TIERS = CatalogueSubscription.TIERS
    ACTIVE = 'active'
    CANCELLED = 'cancelled'
    PAST_DUE = 'past_due'
    EXPIRED = 'expired'
    STATUSES = [(ACTIVE, 'Active'), (CANCELLED, 'Cancelled (until its end date)'),
                (PAST_DUE, 'Past due (grace)'), (EXPIRED, 'Expired')]
    MONTHLY = 'monthly'
    UPFRONT = 'upfront'
    BILLING_PERIODS = [('', 'None'), (MONTHLY, 'Monthly'), (UPFRONT, 'A year upfront')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    doctor = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                  related_name='subscription_record')
    tier = models.CharField(max_length=32, choices=[(tier, tier) for tier in TIERS])
    # The catalogue subscription's id: no database link (the apply re-creates the rows).
    subscription_id = models.UUIDField(null=True, blank=True)
    started_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)
    billing_period = models.CharField(max_length=10, choices=BILLING_PERIODS, blank=True,
                                      default='')
    auto_renew = models.BooleanField(default=False)
    # Epic-subscriptions 8.9: the downgrade chosen for the next term ('' none).
    renews_as = models.CharField(max_length=32, blank=True, default='',
                                 choices=[('', 'The same level'), ('advanced', 'Advanced')])
    status = models.CharField(max_length=10, choices=STATUSES, default=ACTIVE)
    manual = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1, db_default=1)
    actor_type = models.CharField(max_length=10, choices=ACTOR_TYPES)
    # The actor's global id (a doctor's `uid`, an admin user's UUID); None for the system.
    actor_uuid = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    # The fields a change row copies (`before` / `after`): the record's business fields.
    BUSINESS_FIELDS = ('tier', 'subscription_id', 'started_on', 'ends_on', 'billing_period',
                       'auto_renew', 'status', 'manual', 'renews_as')

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.tier} ({self.status}) of user {self.doctor_id}'

    def business_values(self):
        """The business fields, JSON-ready (UUID and dates as text): a change row's
        `before` or `after`."""
        values = {}
        for name in self.BUSINESS_FIELDS:
            value = getattr(self, name)
            if isinstance(value, uuid.UUID):
                value = str(value)
            elif hasattr(value, 'isoformat'):
                value = value.isoformat()
            values[name] = value
        return values


class SubscriptionChangeQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise AppendOnly('the subscription changes are append-only')


class SubscriptionChange(models.Model):
    """One change of a doctor's record (user decision 2026-11-14): when, who (actor type
    and UUID), why (`reason`, a short code: `signup`, `backfill`, `manual_assigned`,
    `purchase`, ...), the order that made it (`order_id`: a purchase's, else None), the
    business fields before (`{}` on creation) and after, and the record's version after
    it. Append-only, as far as the ORM guards it: an instance `save()` of an
    existing row, an instance `delete()` and the default manager's queryset `update()`
    raise. Not guarded: the deletion collector's cascade (the rows go with their record,
    and so with the user, by CASCADE), `_base_manager`, a queryset `delete()`, raw SQL
    and the migrations' historical models."""

    CROSSES_SITES = True  # AD-5, as its record

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(DoctorSubscription, on_delete=models.CASCADE,
                               related_name='changes')
    at = models.DateTimeField(default=timezone.now)
    actor_type = models.CharField(max_length=10, choices=ACTOR_TYPES)
    actor_uuid = models.UUIDField(null=True, blank=True)
    reason = models.CharField(max_length=40)
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict)
    version = models.PositiveIntegerField()
    # The order that made the change (epic-subscriptions entry 5: a `purchase`; 8.6: a
    # `renewal`), else None. A plain UUID, no database link (orders are another app's); at
    # most one change per order, so a repeated `paid` hook changes nothing.
    order_id = models.UUIDField(null=True, blank=True)

    objects = SubscriptionChangeQuerySet.as_manager()

    class Meta:
        ordering = ['at', 'version', 'id']
        constraints = [models.UniqueConstraint(
            fields=['order_id'], condition=models.Q(order_id__isnull=False),
            name='subscription_change_one_per_order')]

    def __str__(self):
        return f'{self.reason} (version {self.version})'

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise AppendOnly('the subscription changes are append-only')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AppendOnly('the subscription changes are append-only')


class Renewal(models.Model):
    """The renewal of one annual term of a record (epic-subscriptions 8.6; user decisions
    2026-11-27): one row per record and term (`term_ends_on`: the `ends_on` of the term
    being renewed), so a rerun of the daily job never makes a second order or charge.
    `order_id` is the renewal order (a plain UUID, no database link: orders are another
    app's), None when none could be made (the held subscription is no longer sold); an
    abandoned order made by hand ("Renew now") is replaced by the next one. `outcome`: see
    OUTCOMES. Written only by `subscriptions.service`."""

    CROSSES_SITES = True  # AD-5: its UUID is its global id

    PENDING, PAID, DECLINED, NO_CARD, UNKNOWN, NOT_SOLD = (
        'pending', 'paid', 'declined', 'no_card', 'unknown', 'not_sold')
    OUTCOMES = [(PENDING, 'Order made, not charged or paid yet'), (PAID, 'Paid'),
                (DECLINED, 'Card declined: payment link sent'),
                (NO_CARD, 'No saved card: payment link sent'),
                (UNKNOWN, 'Charge outcome unknown: staff decide'),
                (NOT_SOLD, 'Subscription no longer sold: no order')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(DoctorSubscription, on_delete=models.CASCADE,
                               related_name='renewals')
    term_ends_on = models.DateField()
    order_id = models.UUIDField(null=True, blank=True, unique=True)
    outcome = models.CharField(max_length=10, choices=OUTCOMES, default=PENDING)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['term_ends_on', 'id']
        constraints = [models.UniqueConstraint(fields=['record', 'term_ends_on'],
                                               name='renewal_one_per_term')]

    def __str__(self):
        return f'Renewal {self.pk} ({self.outcome})'


class MonthlyCharge(models.Model):
    """The charge of one month of a monthly record (epic-subscriptions 8.7; user decisions
    2026-11-28): one row per record and due date (`due_on`: month n of a term is due
    `started_on + n months`, the first month after the term `ends_on + 1 day`, which renews
    the commitment), so a rerun of the daily job never makes a second order or charge for a
    month. `order_id` is the month's current order (a plain UUID, no database link: orders
    are another app's), replaced by a fresh one when the previous is no longer payable; None
    when none could be made. `outcome`: see OUTCOMES. `attempts`: the failed charges so far;
    `next_try_on`: the next retry (days 1, 3 and 7 after `due_on`), None when none is due.
    Written only by `subscriptions.service`."""

    CROSSES_SITES = True  # AD-5: its UUID is its global id

    PENDING, PAID, DECLINED, UNKNOWN = 'pending', 'paid', 'declined', 'unknown'
    OUTCOMES = [(PENDING, 'Order made, not charged or paid yet'), (PAID, 'Paid'),
                (DECLINED, 'Declined or no card: payment link sent, retried'),
                (UNKNOWN, 'Charge outcome unknown: staff decide')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(DoctorSubscription, on_delete=models.CASCADE,
                               related_name='monthly_charges')
    due_on = models.DateField()
    order_id = models.UUIDField(null=True, blank=True, unique=True)
    outcome = models.CharField(max_length=10, choices=OUTCOMES, default=PENDING)
    attempts = models.PositiveIntegerField(default=0)
    next_try_on = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['due_on', 'id']
        constraints = [models.UniqueConstraint(fields=['record', 'due_on'],
                                               name='monthly_charge_one_per_month')]

    def __str__(self):
        return f'Monthly charge {self.pk} ({self.outcome})'


class Upgrade(models.Model):
    """A mid-term upgrade of a record from Advanced to Premium (epic-subscriptions 8.8; user
    decisions 2026-11-29), in the same commitment: `started_on`, `ends_on`, the period and
    auto-renew kept. An annual (upfront) record pays one order (`order_id`, a plain UUID, no
    database link) for the prorated difference (`amount`, net, before VAT); the record
    becomes Premium when it is paid. A monthly record switches at once (`order_id` None) and
    is charged `amount`, Premium's catalogue monthly price of the upgrade day, for every later
    month of the commitment. `from_subscription_id` / `to_subscription_id`: the Advanced and
    Premium catalogue rows (plain UUIDs). `remaining_months`: the months of the term left
    when it was made (whole months from that day to `ends_on`, rounded down). `term_ends_on`: the record's
    `ends_on` then (a payment after the term changed does not apply). `outcome`: see
    OUTCOMES. Written only by `subscriptions.service`."""

    CROSSES_SITES = True  # AD-5: its UUID is its global id

    PENDING, APPLIED, STALE, EXPIRED = 'pending', 'applied', 'stale', 'expired'
    OUTCOMES = [(PENDING, 'Order made, not paid yet'),
                (APPLIED, 'Applied: the record is Premium'),
                (STALE, 'Paid after the record changed: not applied, staff refund'),
                (EXPIRED, 'Order no longer payable: replaced or abandoned')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(DoctorSubscription, on_delete=models.CASCADE,
                               related_name='upgrades')
    order_id = models.UUIDField(null=True, blank=True, unique=True)
    from_subscription_id = models.UUIDField()
    to_subscription_id = models.UUIDField()
    billing_period = models.CharField(max_length=10,
                                      choices=DoctorSubscription.BILLING_PERIODS[1:])
    amount = models.DecimalField(max_digits=17, decimal_places=2)
    currency = models.CharField(max_length=3)
    remaining_months = models.PositiveIntegerField()
    term_ends_on = models.DateField()
    outcome = models.CharField(max_length=10, choices=OUTCOMES, default=PENDING)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'Upgrade {self.pk} ({self.outcome})'


@dataclass(frozen=True, eq=False)
class HeldSubscription(SubscriptionTerms):
    """The terms of a catalogue subscription as a doctor's running commitment holds them
    (epic-subscriptions 8.14; user decision 2026-11-29): a frozen, row-like copy of
    `catalogue.models.Subscription` with every attribute the resolver and pricing read
    (`linked`, `discount_percent`, `calls`, `included_cases`, `price`, `offers_under` with
    `held=True`, `price_subscription` with `held=`), so it is passed to them as the row
    is. Built by `HeldTerms.subscription`; never stored, never written.

    `active` is always False: a held copy is never sold or renewed (`offers_under` reads it
    through `held=True`; `subscription_sold` refuses it). `held_copy` tells it from a row."""

    id: uuid.UUID
    tier: str
    manual: bool
    code: str | None
    texts: dict
    country_group_id: uuid.UUID | None
    products: list | None
    discounts: dict | None
    tps_discount_percent: Decimal
    tps_in_house_discount_percent: Decimal
    price_currency: str
    monthly_amount: Decimal | None
    upfront_amount: Decimal | None
    call_extras: dict
    included_cases: dict | None
    active: bool = False
    held_copy: bool = True

    @property
    def pk(self):
        return self.id

    def __str__(self):
        return f'{self.code or self.tier} ({self.country_group_id}, held terms)'

    def __eq__(self, other):
        return isinstance(other, HeldSubscription) and self.terms() == other.terms()

    def __hash__(self):
        return hash(self.id)

    def terms(self):
        return terms_of(self)


def _text(value):
    return None if value is None else str(value)


def _decimal(value):
    return None if value is None else Decimal(str(value))


def _uuid(value):
    return None if value is None else uuid.UUID(str(value))


def terms_of(row):
    """The terms of a catalogue subscription row (or a `HeldSubscription`), JSON-ready: what
    `HeldTerms.terms` stores (money and percentages as Decimal text, AD-6; UUIDs as text)."""
    return {
        'id': str(row.pk), 'tier': row.tier, 'manual': bool(row.manual), 'code': row.code,
        'texts': copy.deepcopy(row.texts or {}),
        'country_group_id': _text(row.country_group_id),
        'products': (None if row.products is None
                     else [str(product) for product in row.products]),
        'discounts': (None if row.discounts is None
                      else {category: str(percent)
                            for category, percent in row.discounts.items()}),
        'tps_discount_percent': _text(row.tps_discount_percent),
        'tps_in_house_discount_percent': _text(row.tps_in_house_discount_percent),
        'price_currency': row.price_currency or '',
        'monthly_amount': _text(row.monthly_amount),
        'upfront_amount': _text(row.upfront_amount),
        'call_extras': copy.deepcopy(row.call_extras or {}),
        'included_cases': copy.deepcopy(row.included_cases),
        'active': bool(row.active),
    }


def held_subscription(terms):
    """The `HeldSubscription` of stored `terms` (`terms_of`)."""
    return HeldSubscription(
        id=_uuid(terms['id']), tier=terms['tier'], manual=bool(terms.get('manual')),
        code=terms.get('code'), texts=copy.deepcopy(terms.get('texts') or {}),
        country_group_id=_uuid(terms.get('country_group_id')),
        products=copy.deepcopy(terms.get('products')),
        discounts=copy.deepcopy(terms.get('discounts')),
        tps_discount_percent=_decimal(terms.get('tps_discount_percent')) or Decimal('0.00'),
        tps_in_house_discount_percent=(_decimal(terms.get('tps_in_house_discount_percent'))
                                       or Decimal('0.00')),
        price_currency=terms.get('price_currency') or '',
        monthly_amount=_decimal(terms.get('monthly_amount')),
        upfront_amount=_decimal(terms.get('upfront_amount')),
        call_extras=copy.deepcopy(terms.get('call_extras') or {}),
        included_cases=copy.deepcopy(terms.get('included_cases')))


class HeldTerms(models.Model):
    """The catalogue terms a record's commitment holds (epic-subscriptions 8.14; user
    decisions 2026-11-29 and 2026-11-30): a copy of the bought row (`terms`, see `terms_of`),
    taken when the term starts (a purchase, an annual renewal, a monthly renewal month, a
    mid-term upgrade: the upgrade replaces the term's copy) and by the backfill migration
    0011. One per record and term (`started_on`). It is valid only while the record still
    names the same `subscription_id`, `started_on` and `ends_on` (a staff change of level
    or dates ends it); `subscriptions.service` uses it in place of the live row only while
    that row is gone from the catalogue or no longer of the record's tier and kind. There is
    no catalogue history: this is the doctor's term, not the row's. Written only by
    `subscriptions.service` (and 0011)."""

    CROSSES_SITES = True  # AD-5: its UUID is its global id

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(DoctorSubscription, on_delete=models.CASCADE,
                               related_name='held_terms')
    subscription_id = models.UUIDField()
    started_on = models.DateField()
    ends_on = models.DateField()
    terms = models.JSONField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['started_on', 'id']
        constraints = [models.UniqueConstraint(fields=['record', 'started_on'],
                                               name='held_terms_one_per_term')]

    def __str__(self):
        return f'Held terms {self.pk} ({self.started_on} to {self.ends_on})'

    @property
    def subscription(self):
        """The `HeldSubscription` these terms hold."""
        return held_subscription(self.terms)


class VoucherRedemption(models.Model):
    """One use of a voucher by one order (epic-subscriptions entry 4, AD-20, S5; user
    decisions 2026-11-20). It follows the order through the `payments.hooks` receivers of
    `subscriptions.vouchers`: `reserved` when the order is created, `consumed` when it is
    paid, `released` when it is cancelled or expires before payment. A released row stays
    as history and never counts as a use; a consumed one is never released (a refund is
    epic-payments' 7.7).

    The limits are database constraints on the live states (reserved, consumed): a
    subscription voucher has one live redemption in total, a try-me voucher one per
    doctor, and an order has one redemption. `voucher_id` and `doctor_uid` are plain
    UUIDs, with no database link: the catalogue's rows are re-created on every snapshot
    apply (catalogue.applier), and the doctor's account may go. `version` is the version
    of the `voucher.redeemed` / `voucher.released` event last recorded for it (reserved 1,
    consumed or released 2); `amount` is what the voucher took off the order.
    """

    CROSSES_SITES = True  # AD-5: its UUID is the events' aggregate id

    RESERVED, CONSUMED, RELEASED = 'reserved', 'consumed', 'released'
    STATES = [(RESERVED, 'Reserved'), (CONSUMED, 'Consumed'), (RELEASED, 'Released')]
    LIVE_STATES = (RESERVED, CONSUMED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    voucher_id = models.UUIDField()
    voucher_type = models.CharField(max_length=32)
    doctor_uid = models.UUIDField()
    order_id = models.UUIDField()
    state = models.CharField(max_length=10, choices=STATES)
    amount = models.DecimalField(max_digits=17, decimal_places=2)
    currency = models.CharField(max_length=3)
    version = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['created_at', 'id']
        indexes = [models.Index(fields=['voucher_id', 'state'],
                                name='voucher_red_voucher_state')]
        constraints = [
            models.UniqueConstraint(fields=['order_id'], name='voucher_red_one_per_order'),
            models.UniqueConstraint(
                fields=['voucher_id', 'doctor_uid'],
                condition=models.Q(voucher_type='try_me', state__in=['reserved', 'consumed']),
                name='voucher_red_try_me_live_per_doctor'),
            models.UniqueConstraint(
                fields=['voucher_id'],
                condition=models.Q(voucher_type='subscription',
                                   state__in=['reserved', 'consumed']),
                name='voucher_red_subscription_live_once'),
            models.CheckConstraint(
                condition=models.Q(state__in=['reserved', 'consumed', 'released']),
                name='voucher_red_state'),
        ]

    def __str__(self):
        return f'Voucher redemption {self.pk} ({self.state})'


class CaseGrant(models.Model):
    """Included cases given to a doctor by one source (epic-subscriptions 13; user decisions
    2026-11-27). The source is a subscription term (`subscription_term`, `source_id` the
    purchase order's UUID) or, since 8.8, a mid-term upgrade (`subscription_upgrade`: the
    prorated difference, see `Upgrade`). For a term, `count` is the catalogue's included cases of
    `category` (`tps_branded`) for the bought subscription, frozen when it was activated (a
    later catalogue edit never touches it). `accrual`: `upfront` (all of `count` earned at
    once) or `monthly` (`count × months paid ÷ 12`, rounded down). `starts_on` / `ends_on`:
    the term (Madrid dates, both included). One grant per source (a repeated `paid` creates
    nothing). `doctor_uid` and `source_id` are plain UUIDs, with no database link (as
    `VoucherRedemption`). Written and read only through `subscriptions.included`."""

    CROSSES_SITES = True  # AD-5: its UUID is its global id

    SUBSCRIPTION_TERM = 'subscription_term'
    # Epic-subscriptions 8.8: the prorated difference of a mid-term upgrade to Premium
    # (`source_id`: the upgrade order of an annual record, the `Upgrade` row of a monthly
    # one), ending with the term.
    SUBSCRIPTION_UPGRADE = 'subscription_upgrade'
    # Epic-subscriptions 8.10: one 12-month window of a manual subscription (`source_id`: a
    # UUID made from the record, its row, its start date and the window's start), the
    # catalogue row's own number of cases, all at once.
    MANUAL_TERM = 'manual_term'
    SOURCES = [(SUBSCRIPTION_TERM, 'Subscription term'),
               (SUBSCRIPTION_UPGRADE, 'Upgrade to a higher level mid-term'),
               (MANUAL_TERM, 'Manual subscription, 12 months')]
    UPFRONT = DoctorSubscription.UPFRONT
    MONTHLY = DoctorSubscription.MONTHLY
    ACCRUALS = [(UPFRONT, 'All at once'), (MONTHLY, 'Earned month by month')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    doctor_uid = models.UUIDField()
    source = models.CharField(max_length=20, choices=SOURCES)
    source_id = models.UUIDField()
    category = models.CharField(max_length=40)
    count = models.PositiveIntegerField()
    accrual = models.CharField(max_length=10, choices=ACCRUALS)
    starts_on = models.DateField()
    ends_on = models.DateField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['ends_on', 'starts_on', 'id']
        indexes = [models.Index(fields=['doctor_uid', 'ends_on'],
                                name='case_grant_doctor_ends')]
        constraints = [
            models.UniqueConstraint(fields=['source', 'source_id'],
                                    name='case_grant_one_per_source'),
            models.CheckConstraint(condition=models.Q(accrual__in=['upfront', 'monthly']),
                                   name='case_grant_accrual'),
            models.CheckConstraint(condition=models.Q(ends_on__gte=models.F('starts_on')),
                                   name='case_grant_term'),
        ]

    def __str__(self):
        return f'Case grant {self.pk} ({self.count} {self.category})'


class CaseUse(models.Model):
    """One included case used by one order line (epic-subscriptions 13), taken from one
    grant. It follows its order through the `payments.hooks` receivers of
    `subscriptions.included`: `reserved` when the order is created, `consumed` when it is
    paid, `released` when it is cancelled or expires before payment, or when a paid order is
    refunded while its grant's term still runs. A released row stays as history and never
    counts. One use per order line (`line_id` unique: two hooks racing cannot take two).
    `doctor_uid`, `order_id` and `line_id` are plain UUIDs, with no database link. `version`
    is raised by one on every change of state."""

    CROSSES_SITES = True  # AD-5

    RESERVED, CONSUMED, RELEASED = 'reserved', 'consumed', 'released'
    STATES = [(RESERVED, 'Reserved'), (CONSUMED, 'Consumed'), (RELEASED, 'Released')]
    LIVE_STATES = (RESERVED, CONSUMED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    grant = models.ForeignKey(CaseGrant, on_delete=models.PROTECT, related_name='uses')
    doctor_uid = models.UUIDField()
    order_id = models.UUIDField()
    line_id = models.UUIDField(unique=True)
    state = models.CharField(max_length=10, choices=STATES)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['created_at', 'id']
        indexes = [models.Index(fields=['order_id'], name='case_use_order'),
                   models.Index(fields=['grant', 'state'], name='case_use_grant_state')]
        constraints = [models.CheckConstraint(
            condition=models.Q(state__in=['reserved', 'consumed', 'released']),
            name='case_use_state')]

    def __str__(self):
        return f'Case use {self.pk} ({self.state})'
