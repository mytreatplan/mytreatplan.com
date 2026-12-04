"""The one service of a doctor's subscription (epic-subscriptions entry 1, AD-15, AD-16,
AD-22; user decisions 2026-11-14). Every caller (signup, the Django admin, the commands,
the later screens, purchases, renewals and the admin site's assignment) goes through it;
it is the only writer of the record and its change rows (with the backfill migration 0002).
The included cases' grant and use models are named only by `subscriptions.models` and
`subscriptions.included`: the service goes through `included`.

- `ensure_basic(user, actor)`: Basic for a doctor without a record (signup, the Django
  admin's add, `assign_basic`), with its change row; nothing for staff, superusers or a
  doctor who has one. Reads no catalogue table: signup never fails because of the
  catalogue.
- `effective(user, day=None)`: the one rule of what the doctor holds today (`Effective`):

  - no record: Basic;
  - `active` and `past_due` (grace): the record's tier (a manual record only up to and
    including its `ends_on`, 8.10);
  - `cancelled`: the record's tier up to and including `ends_on`, Basic after it;
  - `expired`: Basic.

  An active or past due standard record whose end date has passed still counts as its tier
  (moving the status belongs to the renewals and expiry entries). Basic is the active standard
  Basic of the doctor's country group today (`catalogue.resolver.subscription`, from the
  profile's country until fiscal entities exist): None when the country has no group or
  the group no Basic (another region's country, a blank one, no snapshot yet); the doctor
  is then on Basic and offered nothing. Another tier is the record's own catalogue row
  (`held`), whatever its state: a deactivated row is no longer sold, its holder keeps it
  until its end date (user decision 2026-11-14). A row the snapshot does not have is
  logged as an error and the doctor is priced with the group's Basic; so is a row whose
  tier or kind (standard or manual) the admin site changed under the same id. Since
  epic-subscriptions 8.14 a standard paid record with an end date is priced, in those two
  cases, with the copy of the row its term holds (`HeldTerms`, see below) until `ends_on`
  (or through a failed month's grace), logged as "held terms used"; Basic only without one.
  `can_self_switch` is False for a manual record while it counts as its own tier (an
  expired one, or a cancelled one past its end date, is Basic and the doctor may
  switch). A user who is not a client (staff, a superuser) has no record here: one kept
  from before the account was made staff is ignored, never deleted.
- `offers_for(user, day=None)` and `price_order_for(user, lines, *, vies, voucher=None,
  day=None)`: the doctor's offers and an order's price, through
  `catalogue.resolver.offers_under` and `price_order` with the profile's country, the
  effective subscription, `held` and the doctor's uid. No arithmetic here (AD-16).
- `change(user, *, expected_version, actor, reason, **fields)` and `assign_manual(user,
  subscription, *, expected_version, actor, ends_on=None)`: the versioned writes. Each
  locks the record, refuses a different version (`StaleVersion` with the current one,
  nothing written; `RecordGone` for a doctor without a record, or a staff account),
  refuses a doctor's change of a manual record that still counts (`ManualLocked`),
  checks the values (`ChangeRefused`), applies, raises the version by one, stores the
  actor and adds a change row. A doctor may never make a record manual; a doctor's
  change of the tier or subscription of a manual record that no longer counts makes it
  standard.
- `record_of(user)` (the record, or None) and `doctors_without_a_record()` (for
  `assign_basic`): reads.
- `upgrade_options(user, day=None)` (epic-subscriptions entry 2, user decisions
  2026-11-14): what the upgrade screen shows (`UpgradeOptions`): the doctor's current
  level and the levels of their country group in tier order, each the group's active
  standard row (`catalogue.resolver.subscription`) listed only when it can be bought
  (`resolver.subscription_sold` under the group's `subscription` billing rule: active,
  available, in the row's currency) and, for a paid level, has a price; with its net
  monthly and upfront prices as typed on the row (Basic is free); a button on a higher level only
  while the doctor may switch on their own (never on a manual subscription that counts).
  Nothing is on offer (`on_offer` False: the screen is skipped) for a staff account, a
  doctor without a country group, or a group that sells neither Advanced nor Premium.
- `reminder(user, day=None)` (epic-subscriptions entry 3, user decisions 2026-11-15): the
  upgrade reminder of the doctor header and home (`Reminder`: the current tier and its
  catalogue row), or None. Built on `upgrade_options` (one rule for the screen and the
  reminder): only while something is on offer, the doctor may switch on their own and
  some listed level is one they can upgrade to. A Premium, manual or staff account, or a
  group with nothing higher to sell, gets None. It does not log a drifted held row
  (`log_drift=False` down to `effective`): the other callers do.

- `monthly_possible(user)` and `activate(order)` (epic-subscriptions entry 5, user
  decisions 2026-11-26): buying Advanced or Premium. Monthly billing (a 12-month
  commitment) is possible only when the doctor's `subscription` billing rule (their
  country's group, the gateways it allows for their country) lists a gateway of the
  region that can save cards (`payments.gateways.can_save_cards`); the fake gateway never
  counts. `activate` is the `paid` receiver (`subscriptions_activate`): a paid
  SUBSCRIPTION order moves the doctor's record to the bought tier (the line's catalogue
  row and period, started the payment day in Madrid time, ending 12 months later minus
  one day, auto-renew on, active), through `change` with the doctor as the actor and the
  reason `purchase`, the change row naming the order (one per order: a repeated `paid`
  changes nothing). A record that cannot take it (a manual one that counts, a paid tier
  that counts, gone, refused) is left as it is, with a Sentry error by order UUID; the
  payment is kept (staff decide). After commit it queues the confirmation email
  (`subscriptions.tasks.send_purchase_email`).

- `counting_purchase(user, day)`, `included_left(user, day=None)`, `grant_missing_term(pk)` and
  `records_missing_a_grant()` (epic-subscriptions 13, user decisions 2026-11-27): the
  included cases. `activate` also gives the doctor the term's grant
  (`subscriptions.included.grant_term`: the catalogue's `tps_branded` included cases of the
  bought row, frozen; upfront or monthly from the line's period; the term's dates), in the
  same transaction. Only the grant of the record's current purchase counts, and only while
  the record counts as a standard paid tier (`counting_purchase`). `included_left` gives `(left, earned)` for the home, or None.
  `records_missing_a_grant` / `grant_missing_term` are the backfill command's
  (`grant_included_cases`): a counting paid record whose purchase order has no grant gets
  one from today's catalogue row.

- `due_reminders(day)`, `renew_due(day)`, `drop_unrenewed(day)`, `renewal_info(user,
  day=None)`, `set_auto_renew(user, on, *, expected_version)`, `renew_now(user,
  voucher_code='')` and `renewal_notice(record_id, term_ends_on)` (epic-subscriptions 8.6,
  user decisions 2026-11-27): annual renewals. Only a standard (not manual), upfront, active
  paid-tier record takes part (`_annual`); monthly ones are 8.7's. The daily job
  (`renew_subscriptions`) queues one reminder 30 days before `ends_on` while auto-renew is on
  (`run_once` per record and term); on `ends_on` it makes the renewal order (the system as
  the actor, the held row's catalogue price that day, a year upfront, never a voucher) with
  its `Renewal` row (one per record and term: a rerun makes no second order or charge) and,
  outside any transaction, charges the saved card (`payments.repeat.charge_saved_card`); no
  card or a decline emails the order's checkout as a payment link; an unknown outcome
  emails nothing and keeps the doctor on the level while the order needs staff attention.
  The day after `ends_on`, a term not renewed (auto-renew off, unpaid, not sold) drops the
  record to Basic (reason `renewal_unpaid`). `activate` tells a renewal order by its
  `Renewal` row (`_renew`): the term `ends_on + 1 day` to 12 months later minus one day,
  auto-renew and status kept (a record dropped meanwhile is restored, with the auto-renew
  it had), reason `renewal` with the order on the change row, the new term's included
  cases, and the renewal receipt after commit. Within the last 30 days of the term the
  doctor may renew by hand (`renew_now`: a voucher allowed); paid, it is a renewal as
  above and the job charges nothing for that term.

- `charge_months_due(day)`, `paid_months(doctor_uid, starts_on, ends_on)` and
  `month_notice(charge_id, attempt)` / `month_receipt(order_id)` (epic-subscriptions 8.7, user
  decisions 2026-11-28): monthly charges. Only a standard (not manual), monthly, active or
  past due paid-tier record takes part (`_monthly`). Month n of a term is due `started_on + n
  months` (relativedelta clamps the 29th-31st) while within the term; the first month after
  it (`ends_on + 1 day`) renews the commitment for another 12 months, only with auto-renew
  on and the level still sold. The daily job makes the month's order (the system as the
  actor, the card saved; user decision 2026-11-29: a month of the commitment at the fee held
  for it, the first month's list amount, whatever the row's sale state or price today; the
  renewal month at the catalogue's monthly price that day) with its `MonthlyCharge(record, due_on)` row (one per
  month: a rerun never charges twice) and, outside any transaction, charges the saved card.
  A decline (or no card, or no order could be made) sets the record `past_due` (the level
  and the included cases kept), emails the order's checkout as a payment link and the next
  retry date, and retries on days 1, 3 and 7 after `due_on` (a fresh order when the previous
  one is no longer payable); the day-7 retry declined drops the record to Basic that day
  (reason `renewal_unpaid`). An unknown outcome keeps everything while staff decide.
  `activate` tells a month order by its `MonthlyCharge` row (`_month_paid`): the row paid, a
  `past_due` record `active` again (reason `month_paid`), or, for the first month after the
  term, the next term (reason `renewal`, a new monthly grant of included cases); the monthly
  receipt after commit. A monthly term with auto-renew off, or whose level is no longer
  sold (not renewed: a "subscription has ended" email), ends: Basic the day after `ends_on`
  (`drop_unrenewed`). The reminder 30 days before the renewal, the upgrade screen's
  next charge date and the auto-renew button work for monthly records as for annual ones (no
  "Renew now").

- `upgrade_quote(user, day=None)`, `upgrade(user, subscription, voucher_code='')`,
  `is_upgrade(order_id)`, `counting_upgrades(user, day=None)` and `upgrade_notice(...)`
  (epic-subscriptions 8.8, user decisions 2026-11-29): the mid-term upgrade from Advanced to
  Premium, in the same commitment (`started_on`, `ends_on`, the period and auto-renew kept).
  Only a standard, `active` Advanced record with a paid term running today, whose group sells
  Premium; refused while past due, while an annual renewal or a month of the term is unpaid,
  and when no months remain (`UpgradeRefused`). Remaining months = the whole months from the
  upgrade day to `ends_on`, rounded down (term 1 Jan–31 Dec: 6 on 1 Jul, 5 on 15 Jul). An annual
  record pays one order (an `Upgrade` row binds it; a rerun returns the open one) of
  (Premium's upfront price today − the Advanced upfront list price the term was bought at) ×
  remaining ÷ 12, net, no voucher; `activate` makes the record Premium when it is paid (reason
  `upgrade`, the change row naming the order), tops up the included cases ((Premium −
  Advanced count granted) × remaining ÷ 12, rounded down) and sends the receipt; paid after
  the record changed (renewed, dropped, already Premium) it does not apply and Sentry hears
  of it as an error (staff refund). A monthly record is Premium at once (no order now; reason
  `upgrade` without an order): every later month of the commitment is charged Premium's
  monthly price of the upgrade day (`_held_fee`), and the top-up (Premium − Advanced count)
  earns per Premium month paid. `upgrade_options` shows the Premium button to an Advanced
  doctor only while they may upgrade; `purchase` of a paid holder is an upgrade.

- `downgrade_refusal(user, day=None)`, `set_downgrade(user, on, *, expected_version)` and
  `switch_renewed_terms(day)` (epic-subscriptions 8.9, user decisions 2026-11-30): a Premium
  doctor may choose Advanced for the next term (`renews_as`, reason `downgrade`), and undo it
  until the renewal is made. Only a standard, `active` Premium record with a running paid term
  (annual or monthly; an upgrade of 8.8 included), not past due, whose group sells Advanced
  for its billing period (`DowngradeRefused` otherwise). The current term is untouched; the
  renewal (the annual job's order, "Renew now", the monthly renewal month) buys the Advanced
  row at its catalogue price that day for the same period (`_renewal_row`, also the sale
  check, the reminder and the screen's price), and the new term holds Advanced with its
  included cases. An annual renewal is paid before its term starts: the record keeps Premium
  to the end of the term and `switch_renewed_terms` (the daily job) moves it to Advanced on
  the new term's first day. Auto-renew off wins: the term ends, Basic. Cancelling is turning
  auto-renew off; every drop to Basic after it (annual or monthly) emails the doctor that the
  subscription has ended (`ended_notice`, once per record and term), except a monthly level
  no longer sold, which keeps its own email (`month_ended_notice`).

- Held terms (epic-subscriptions 8.14, user decisions 2026-11-29 and 2026-11-30): a 12-month
  commitment binds both parts, so each term of a standard paid record holds a copy of its
  catalogue row's terms (`HeldTerms`, taken by `activate` for a purchase, `_renew`, the
  monthly renewal month of `_month_paid`, and a mid-term upgrade, which replaces the term's
  copy; a downgrade renewal copies the Advanced row it is bought at). The copy is valid only
  for the record's current `subscription_id`, `started_on` and `ends_on` (a staff change of
  level or dates ends it), never for a manual or Basic record. While the live row matches the
  record's tier and kind it is used as before (staff edits apply at once); while it is gone or
  changed, `effective`, the monthly charge (`_prepare_month`, `_month_paid`, the order's
  re-pricing through `held_month_row`), the record's own writes (`_check`) and the names of
  the screens and emails (`subscription_named`) use the copy (a frozen
  `models.HeldSubscription`). A held copy is never sold or renewed (`_sold_row` reads only the
  live row): the term ends and the doctor drops to Basic.

- Manual subscriptions on the admin site (epic-subscriptions 8.10, user decisions 2026-11-30):
  staff (the Sysadmin and the Commercial Manager) assign a manual catalogue subscription
  (`assign_manual`: at once, in the remote write's transaction; manual, auto-renew off,
  nothing billed, started today, ending `ends_on` or never) or end it (`end_manual`: Basic at
  once, a manual record only, no email). Assigning over a paid record ends it at once: its
  open renewal, month and upgrade orders are cancelled, no more monthly charges (the
  commitment ends) and the remaining paid time is lost unless staff refund it (epic-sales-
  finance). Both need the doctor's consent (checked and audited by the admin site, required
  by the contract). The doctor is emailed on an assignment (`manual_assigned_notice`, EN and
  ES, queued after commit). A manual subscription's included cases are the catalogue row's
  own number per rolling 12 months from `started_on` (to `ends_on` when set): one
  `manual_term` grant per window (`grant_manual_term`, `manual_term_sources`; the daily job's
  `grant_manual_terms` grants each window as it starts). A manual record whose `ends_on` has
  passed no longer counts (`_counts`); the daily job drops it to Basic the day after
  (`drop_unrenewed`, reason `manual_expired`) with the "subscription ended" email, once per
  record and term. Every change of the record (`_write`) sends the doctor's `client.updated`
  again, with the `client_block` (mytp-core 0.41.0), right after the change commits, in its own
  transaction (`client_sync.emit_on_commit`).

Actors (AD-22): `doctor_actor(user)` (the user's uid), `admin_actor(uuid)` (an admin
user of the admin site), `SYSTEM_ACTOR` (no UUID).
"""
import contextvars
import logging
from uuid import UUID, uuid5
from dataclasses import dataclass
from types import SimpleNamespace
from datetime import date, datetime, timedelta

from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.client_sync import is_client
from catalogue import pricing, resolver
from integration.remote import RecordGone, StaleVersion
from mytp_core.tasks import effect_done, enqueue_on_commit
from payments import gateways

from . import included
from .models import (ADMIN, DOCTOR, SYSTEM, DoctorSubscription, HeldTerms, MonthlyCharge,
                     Renewal, SubscriptionChange, Upgrade, terms_of)

logger = logging.getLogger(__name__)

__all__ = ['Actor', 'ChangeRefused', 'Effective', 'Level', 'ManualLocked', 'RecordGone',
           'Reminder', 'StaleVersion', 'SYSTEM_ACTOR', 'TIERS', 'UpgradeOptions',
           'RenewalInfo', 'RenewalNotice',
           'activate', 'admin_actor', 'assign_manual', 'change', 'charge_months_due',
           'counting_purchase', 'month_notice', 'month_receipt', 'paid_months',
           'doctor_actor', 'doctors_without_a_record', 'drop_unrenewed', 'due_reminders',
           'effective', 'ensure_basic',
           'grant_missing_term', 'included_left', 'monthly_possible',
           'records_missing_a_grant', 'renew_due', 'renew_now', 'renewal_info',
           'renewal_notice',
           'offers_for', 'price_order_for', 'purchase_values', 'record_of', 'reminder',
           'reset_to_basic', 'set_auto_renew', 'term_of',
           'upgrade_options',
           'UpgradeQuote', 'UpgradeRefused', 'counting_upgrades', 'is_upgrade', 'upgrade',
           'upgrade_notice', 'upgrade_quote',
           'DowngradeRefused', 'downgrade_refusal', 'ended_notice', 'set_downgrade',
           'switch_renewed_terms',
           'held_month_row', 'subscription_named',
           'ManualNotice', 'client_block', 'end_manual', 'grant_manual_term',
           'grant_manual_terms', 'manual_assigned_notice', 'manual_term_sources']

BASIC = DoctorSubscription.BASIC
# The levels in order, lowest first (the catalogue's tiers).
TIERS = DoctorSubscription.TIERS
# The levels a doctor can buy: the upgrade screen is shown only when the group sells one.
PAID_TIERS = TIERS[1:]
ADVANCED, PREMIUM = TIERS[1], TIERS[2]

# The reasons of a change row (`reason`), each named by the entry that added it.
SIGNUP = 'signup'
BACKFILL = 'backfill'
MANUAL_ASSIGNED = 'manual_assigned'
# Epic-subscriptions entry 5: a paid subscription order (the change row names the order).
PURCHASE = 'purchase'
# A staging site's test doctor put back on Basic by `reset_to_basic` (never production).
TEST_RESET = 'test_reset'
# Epic-subscriptions 8.6: a paid renewal order (the change row names the order), a term not
# renewed by its end (the record dropped to Basic) and the doctor turning auto-renew off/on.
RENEWAL = 'renewal'
RENEWAL_UNPAID = 'renewal_unpaid'
AUTO_RENEW = 'auto_renew'
# Epic-subscriptions 8.7: a monthly charge failed (the record `past_due`) and a month paid
# after a failure (the record `active` again; the change row names the order).
MONTH_UNPAID = 'month_unpaid'
MONTH_PAID = 'month_paid'
# Epic-subscriptions 8.8: a mid-term upgrade from Advanced to Premium (the change row names
# the upgrade order of an annual record; none for a monthly one, which switches at once).
# Never a `purchase`: `_purchase_of` still finds the term's purchase or renewal.
UPGRADE = 'upgrade'
# Epic-subscriptions 8.9: a Premium doctor choosing Advanced for the next term, or undoing it
# (`renews_as`), and the system starting an annual term renewed at Advanced on its first day.
DOWNGRADE = 'downgrade'
# Epic-subscriptions 8.10: staff ending a manual subscription at once, and the daily job
# dropping a manual one whose end date has passed.
MANUAL_ENDED = 'manual_ended'
MANUAL_EXPIRED = 'manual_expired'
# How long a drifted held row's log line is held back (the day, with a margin).
DRIFT_LOG_TIMEOUT = 2 * 24 * 3600
# The billing periods of a bought subscription.
MONTHLY, UPFRONT = DoctorSubscription.MONTHLY, DoctorSubscription.UPFRONT
# How long a bought subscription runs (a monthly one is a 12-month commitment).
TERM = relativedelta(months=12)


class ManualLocked(Exception):
    """A doctor asked to change a manual record: only an admin user or the system may.
    Nothing was changed."""


class ChangeRefused(ValueError):
    """A change the record cannot take (an unknown field or value, a subscription that is
    not in the catalogue or not of the tier, an end date before the start, a doctor
    assigning a manual subscription). Nothing was changed."""


class ServiceError(Exception):
    """`ensure_basic` was called outside a transaction."""


@dataclass(frozen=True)
class Actor:
    """Who makes a change (AD-22): `type` (doctor, admin or system) and `uuid` (None for
    the system)."""
    type: str
    uuid: UUID | None = None


SYSTEM_ACTOR = Actor(SYSTEM)


def doctor_actor(user):
    """The doctor `user` as the actor."""
    return Actor(DOCTOR, user.uid)


def admin_actor(admin_uuid):
    """An admin user of the admin site (their UUID, or its text) as the actor."""
    return Actor(ADMIN, UUID(str(admin_uuid)))


def _check_actor(actor):
    if not isinstance(actor, Actor) or actor.type not in (DOCTOR, ADMIN, SYSTEM):
        raise ChangeRefused(f'not an actor: {actor!r}')
    if (actor.type == SYSTEM) != (actor.uuid is None):
        raise ChangeRefused('the system has no UUID; a doctor or an admin user has one')


@dataclass(frozen=True)
class Effective:
    """What a doctor holds on a day: the `tier`, the catalogue `subscription` it is priced
    with (a `catalogue.models.Subscription`, or None: offered nothing), whether that is
    the record's own row (`held`) rather than the group's Basic, whether the record is
    `manual`, whether the doctor may switch on their own (`can_self_switch`) and the
    `record` (None for a doctor without one)."""
    tier: str
    subscription: object
    held: bool
    manual: bool
    can_self_switch: bool
    record: object


def _country(user):
    """The doctor's billing country: the profile's (fiscal entities do not exist yet)."""
    return user.country.code if user.country else ''


def record_of(user):
    """The doctor's current record, or None. None too for a user who is not a client
    (staff or a superuser): a record kept from before the account was made staff is
    ignored, never deleted. Reads only."""
    if not is_client(user):
        return None
    return DoctorSubscription.objects.filter(doctor_id=user.pk).first()


def doctors_without_a_record():
    """The pks of the doctors (neither staff nor superusers) without a record, in order:
    those the previous release created during a deploy (`assign_basic`). Reads only."""
    return list(get_user_model().objects.filter(
        is_staff=False, is_superuser=False, subscription_record__isnull=True)
        .order_by('pk').values_list('pk', flat=True))


def _counts(record, day):
    """Whether the record counts as its own tier on `day` (the module docstring's rule);
    when not, the doctor is on Basic."""
    if record is None or record.status == DoctorSubscription.EXPIRED:
        return False
    if record.status == DoctorSubscription.CANCELLED:
        return record.ends_on is not None and day <= record.ends_on
    if record.manual and record.ends_on is not None and day > record.ends_on:
        return False  # 8.10: a manual subscription stops counting after its end date
    return True  # active, past due


def counting_purchase(user, day=None):
    """The order id of the purchase that started the doctor's current term (the record's
    latest `purchase` change) while the record counts on `day` (today when None) as a
    standard paid tier (Advanced or Premium, not manual); else None. Only that order's
    included-case grant counts (epic-subscriptions 13). Reads only."""
    day = day or resolver.today()
    record = record_of(user)
    if not (_counts(record, day) and record.tier in PAID_TIERS and not record.manual):
        return None
    return _purchase_of(record, day)


# --- Held terms (epic-subscriptions 8.14) ------------------------------------------------------

def _matches(row, record):
    """Whether the live catalogue `row` (or None) is still of the record's tier and kind."""
    return row is not None and row.tier == record.tier and row.manual == record.manual


def _hold_terms(record, row, started_on=None, ends_on=None):
    """Copy the terms of `row` (a standard paid catalogue row) for the record's term starting
    `started_on` and ending `ends_on` (the record's own when None), replacing the term's
    earlier copy (a mid-term upgrade). Nothing for a manual record, a row that is not a
    standard paid one, or a term without an end. Inside the caller's transaction (the record
    written just before). Returns the `HeldTerms`, or None."""
    if record is None or record.manual or row is None or row.manual:
        return None
    started_on = started_on or record.started_on
    ends_on = ends_on or record.ends_on
    if row.tier not in PAID_TIERS or ends_on is None:
        return None
    try:
        with transaction.atomic():  # a fault here never undoes the term (a payment kept)
            found, _created = HeldTerms.objects.update_or_create(
                record=record, started_on=started_on,
                defaults={'subscription_id': row.pk, 'ends_on': ends_on,
                          'terms': terms_of(row), 'created_at': timezone.now()})
    except Exception as failure:  # noqa: BLE001
        logger.error('subscription record %s: the terms of its term could not be held: %s',
                     record.pk, type(failure).__name__, exc_info=True)
        return None
    return found


def _terms_for(record, subscription_id=None, started_on=None, ends_on=None, *, day=None,
               renews_as=None):
    """The `HeldSubscription` of the record's term naming `subscription_id` from `started_on`
    to `ends_on` (the record's current values when None), or None: a copy is valid only for
    exactly those three. One exception (8.9): an annual record renewed at Advanced before its
    new term starts keeps naming Premium with the new term's dates until
    `switch_renewed_terms`; until then (`day` before `started_on`, or any day for a write)
    the Premium copy of the term just before it still holds (`renews_as`: the record's
    pending choice, its own when None)."""
    subscription_id = subscription_id or record.subscription_id
    started_on = started_on or record.started_on
    ends_on = ends_on or record.ends_on
    if subscription_id is None or ends_on is None:
        return None
    copies = HeldTerms.objects.filter(record=record, subscription_id=subscription_id)
    found = copies.filter(started_on=started_on, ends_on=ends_on).first()
    renews_as = record.renews_as if renews_as is None else renews_as
    if (found is None and renews_as and record.billing_period == UPFRONT
            and (day is None or day < started_on)):
        found = copies.filter(ends_on=started_on - timedelta(days=1)).first()
    return found.subscription if found is not None else None


def _held_copy(record, day):
    """The copy the record's term holds on `day`, used in place of a live row that is gone or
    no longer of the record's tier and kind: only for a standard (not manual) Advanced or
    Premium record that counts on `day`, up to its `ends_on` (later only through a failed
    month's grace: `past_due`), for its current `subscription_id` and dates. Else None."""
    if not (record is not None and not record.manual and record.tier in PAID_TIERS
            and record.subscription_id is not None and record.ends_on is not None
            and _counts(record, day)
            and (day <= record.ends_on or record.status == DoctorSubscription.PAST_DUE)):
        return None
    copy = _terms_for(record, day=day)
    if copy is None or copy.tier != record.tier or copy.manual:
        return None
    return copy


def _current_row(record):
    """The row the record's term is named and charged by: the live catalogue row while it
    matches the record, else the term's copy, else the live row as it is (None when gone)."""
    row = resolver.subscription_by_id(record.subscription_id)
    if record.subscription_id is None or _matches(row, record):
        return row
    return _terms_for(record) or row


def subscription_named(subscription_id, record=None):
    """A subscription to name `subscription_id` by (screens, emails): its live catalogue row
    while it is still of the tier and kind it was held at, else the latest copy a term holds
    of it (the record's when given; the row gone from the snapshot or changed under the same
    id), else the live row as it is, else None. Reads only."""
    if not subscription_id:
        return None
    row = resolver.subscription_by_id(subscription_id)
    try:
        subscription_id = UUID(str(subscription_id))
    except ValueError:
        return row
    copies = HeldTerms.objects.filter(subscription_id=subscription_id).order_by(
        '-created_at', '-started_on')
    found = ((copies.filter(record=record).first() if record is not None else None)
             or copies.first())
    copy = found.subscription if found is not None else None
    if copy is None or (row is not None and row.tier == copy.tier and not row.manual):
        return row
    return copy


def _month_copy(record, subscription_id, due_on):
    """The copy of `subscription_id` held by the record's term in which the month `due_on` is
    due (not its renewal month), or None."""
    if record is None or subscription_id is None:
        return None
    found = (HeldTerms.objects.filter(record=record, subscription_id=subscription_id,
                                      started_on__lt=due_on, ends_on__gte=due_on)
             .order_by('-started_on').first())
    return found.subscription if found is not None else None


def held_month_row(order_id):
    """The subscription the month order `order_id` of a running commitment (`is_held_month`)
    is priced again with (`payments.service`): its live catalogue row while it is still of
    the term's tier and kind, else the copy the term holds; None when it is not such a month
    or neither exists. Reads only."""
    if not is_held_month(order_id):
        return None
    charge = MonthlyCharge.objects.select_related('record').filter(order_id=order_id).first()
    order = _order(order_id)
    line = order.lines.order_by('position').first() if order is not None else None
    if charge is None or line is None:
        return None
    row = resolver.subscription_by_id(line.subscription_id)
    copy = _month_copy(charge.record, line.subscription_id, charge.due_on)
    if copy is None or (row is not None and row.tier == copy.tier and not row.manual):
        return row
    return copy


def _drift_unlogged(record, day):
    """True once per record and day (the shared cache, so all processes agree), False after:
    a drifted held row is logged once, not on every page view. True too when the cache
    cannot say."""
    try:
        return bool(cache.add(f'subscriptions:drift:{record.pk}:{day.isoformat()}', 1,
                              DRIFT_LOG_TIMEOUT))
    except Exception:  # noqa: BLE001 - the cache is down: log as before
        return True


def effective(user, day=None, *, log_drift=True):
    """The doctor's `Effective` on `day` (a date in Madrid time; today when None): see
    the module docstring. A held row missing from the catalogue or changed under the same
    id is logged as an error unless `log_drift` is False (the reminder, which runs on
    every doctor page, leaves the logging to the screen, offers and pricing); once per record
    and day, not on every page view. Reads only, apart from the drift log's once-a-day key in
    the cache."""
    day = day or resolver.today()
    record = record_of(user)
    counts = _counts(record, day)
    tier = record.tier if counts else BASIC
    manual = bool(record and record.manual)
    held_row = None
    if counts and record.subscription_id is not None:
        held_row = resolver.subscription_by_id(record.subscription_id)
        if not _matches(held_row, record):
            # Gone from the snapshot, or edited on the admin site under the same id: never
            # priced as the new row. Epic-subscriptions 8.14: the term's copy, while it holds.
            copy = _held_copy(record, day)
            outcome = ('held terms used until ' + record.ends_on.isoformat()
                       if copy is not None else 'priced with the Basic of its country group')
            log_drift = log_drift and _drift_unlogged(record, day)
            if log_drift and held_row is None:
                logger.error('subscription record %s: its subscription %s is not in the '
                             'catalogue; %s', record.pk, record.subscription_id, outcome)
            elif log_drift:
                logger.error('subscription record %s: its subscription %s is now %s %s, '
                             'the record %s %s; %s', record.pk, record.subscription_id,
                             'manual' if held_row.manual else 'standard', held_row.tier,
                             'manual' if record.manual else 'standard', record.tier, outcome)
            held_row = copy
    subscription = held_row or resolver.subscription(_country(user), BASIC)
    return Effective(tier=tier, subscription=subscription, held=held_row is not None,
                     manual=manual, can_self_switch=not (manual and counts), record=record)


def tier_at(user, at):
    """``(tier, subscription)`` the doctor was on at `at` (an aware datetime), rebuilt from the
    record's change log (`SubscriptionChange`, the last change at or before `at`) with the same
    counting rule as `effective`; the catalogue row is today's (best effort). Without any
    change row it falls back to `effective(user, <day of at>)`. A log that starts after `at`
    reads as Basic. Used to backfill the call allowance (epic-appointments 12.3). Reads only."""
    day = timezone.localtime(at).date()
    record = record_of(user)
    changes = list(record.changes.order_by('at', 'version', 'id')) if record else []
    if not changes:
        found = effective(user, day, log_drift=False)
        return found.tier, found.subscription
    before = [change for change in changes if change.at <= at]
    basic = resolver.subscription(_country(user), BASIC)
    if not before:
        return BASIC, basic
    after = before[-1].after or {}
    state = SimpleNamespace(
        status=after.get('status', DoctorSubscription.ACTIVE),
        manual=bool(after.get('manual')),
        ends_on=date.fromisoformat(after['ends_on']) if after.get('ends_on') else None)
    tier = after.get('tier') or BASIC
    if not _counts(state, day):
        return BASIC, basic
    row = resolver.subscription_by_id(after['subscription_id']) \
        if after.get('subscription_id') else None
    if row is None or row.tier != tier or row.manual != state.manual:
        row = None if state.manual else resolver.subscription(_country(user), tier)
    return tier, row or basic


def offers_for(user, day=None):
    """[(product, Money)] the doctor is offered on `day` (today when None): the offers of
    their effective subscription for their country (`resolver.offers_under`); [] when
    none applies."""
    day = day or resolver.today()
    held = effective(user, day)
    if held.subscription is None:
        return []
    return resolver.offers_under(held.subscription, day, country=_country(user),
                                 held=held.held)


def price_order_for(user, lines, *, vies, voucher=None, day=None):
    """The `PricedOrder` of the doctor's service order (`resolver.price_order` with their
    country, effective subscription and uid), or `resolver.OrderRefused`. Without a
    subscription (no group, or no Basic in it) it is refused as the pricing function
    refuses, in its order: `no_lines`, `country_not_served` for a country without a
    group, `no_billing_rules`, else `product_not_offered` (nothing is offered)."""
    day = day or resolver.today()
    country = _country(user)
    held = effective(user, day)
    if held.subscription is None:
        lines = list(lines)
        if vies not in resolver.VIES_STATUSES:
            raise ValueError(f'vies is one of {", ".join(resolver.VIES_STATUSES)}, '
                             f'not {vies!r}')
        if not lines:
            raise resolver.OrderRefused(resolver.NO_LINES, 'the order has no lines')
        if resolver.country_group(country) is None:
            raise resolver.OrderRefused(
                resolver.COUNTRY_NOT_SERVED,
                f'the country {country!r} is not served by this region', subject=country)
        if not resolver.has_billing_rules():
            raise resolver.OrderRefused(
                resolver.NO_BILLING_RULES,
                'the catalogue has no billing rules: no company bills')
        product = lines[0].product
        raise resolver.OrderRefused(
            resolver.PRODUCT_NOT_OFFERED,
            f'the product {product.code or product.pk} is not offered to this doctor',
            subject=product)
    return resolver.price_order(country, held.subscription, lines, vies=vies,
                                voucher=voucher, doctor=user.uid, day=day, held=held.held)


@dataclass(frozen=True)
class Level:
    """A level of the upgrade screen: its `tier`, the catalogue `subscription` row its
    name and description come from (`name_in`, `description_in`), whether it is `free`
    (Basic only), its net `monthly` price (with a 12-month commitment) and `upfront`
    price for a year (`Money`, or None when the row has none), whether it is the
    doctor's `current` level, whether the doctor `can_upgrade` to it and (epic-subscriptions
    8.9) whether a Premium doctor `can_downgrade` to it at their next renewal."""
    tier: str
    subscription: object
    free: bool
    monthly: object
    upfront: object
    current: bool
    can_upgrade: bool
    can_downgrade: bool = False


@dataclass(frozen=True)
class UpgradeOptions:
    """What the upgrade screen shows a doctor: their current `tier`, the catalogue row of
    it (`subscription`: the manual one for a manual record, else the standard row; None
    without one), whether that is a `manual` subscription that counts (then `can_switch`
    is False: no buttons), the listed `levels` in tier order and whether anything is
    `on_offer` (else the screen is skipped)."""
    tier: str
    subscription: object
    manual: bool
    can_switch: bool
    levels: tuple
    on_offer: bool

    def level(self, tier):
        """The listed level of `tier`, or None."""
        return next((level for level in self.levels if level.tier == tier), None)


_NOTHING = UpgradeOptions(tier=BASIC, subscription=None, manual=False, can_switch=False,
                          levels=(), on_offer=False)


def upgrade_options(user, day=None, *, log_drift=True, downgrades=True):
    """The doctor's `UpgradeOptions` on `day` (today when None): see the module
    docstring. Nothing on offer for a user who is not a client (staff, a superuser).
    `log_drift` is passed to `effective` (False from `reminder` only); `downgrades` False
    (the reminder, on every doctor page) leaves `can_downgrade` False without looking. Reads
    only; no arithmetic (AD-16): the prices are the row's own."""
    if not is_client(user):
        return _NOTHING
    day = day or resolver.today()
    country = _country(user)
    if resolver.country_group(country) is None:
        return _NOTHING
    held = effective(user, day, log_drift=log_drift)
    manual = held.manual and not held.can_self_switch
    rank = TIERS.index(held.tier)
    levels = []
    # Epic-subscriptions 8.8: from a paid level, only Advanced to Premium mid-term, and only
    # while the record can take it (`upgrade_quote`); from Basic, any higher level (entry 5).
    midterm = (held.can_self_switch and held.tier == ADVANCED
               and _upgrade_refusal(user, day) is None)
    # Epic-subscriptions 8.9: a Premium doctor may choose Advanced for the next term.
    downgrade = (downgrades and held.can_self_switch and held.tier == PREMIUM
                 and downgrade_refusal(user, day) is None)
    for index, tier in enumerate(TIERS):
        row = resolver.subscription(country, tier)
        # Listed only when it can be bought (catalogue.pricing's own condition), and a
        # paid level only with a price (`period_not_offered` otherwise).
        if (row is None or (tier != BASIC and row.free)
                or not resolver.subscription_sold(row, resolver.subscription_rule(row))):
            continue
        levels.append(Level(
            tier=tier, subscription=row, free=tier == BASIC,
            monthly=None if tier == BASIC else row.monthly_price,
            upfront=None if tier == BASIC else row.upfront_price,
            current=not manual and index == rank,
            can_upgrade=held.can_self_switch and index > rank and (
                held.tier == BASIC or (tier == PREMIUM and midterm)),
            can_downgrade=tier == ADVANCED and downgrade))
    on_offer = any(level.tier in PAID_TIERS for level in levels)
    if not on_offer:
        return _NOTHING
    if held.held:
        current = held.subscription
    elif manual:  # its row is gone or changed (logged by `effective`): named by its tier
        current = None
    else:
        current = next((level.subscription for level in levels
                        if level.tier == held.tier), None)
    return UpgradeOptions(tier=held.tier, subscription=current, manual=manual,
                          can_switch=held.can_self_switch, levels=tuple(levels),
                          on_offer=True)


@dataclass(frozen=True)
class Reminder:
    """The upgrade reminder: the doctor's current `tier` and its catalogue row
    (`subscription`, named as on the upgrade screen; None when the group lists no row of
    the tier)."""
    tier: str
    subscription: object


def reminder(user, day=None):
    """The doctor's `Reminder` on `day` (today when None), or None: see the module
    docstring. Quiet about a drifted held row (`log_drift=False`): it runs on every
    doctor page, and the upgrade screen, offers and pricing already log it. Reads only."""
    options = upgrade_options(user, day, log_drift=False, downgrades=False)
    if not (options.on_offer and options.can_switch
            and any(level.can_upgrade for level in options.levels)):
        return None
    return Reminder(tier=options.tier, subscription=options.subscription)


# --- Writes -------------------------------------------------------------------------------

def _madrid_day(moment):
    """The Madrid date of an aware datetime."""
    return resolver.today(moment)


def _has_record(user):
    """Whether the user has a record (the check before `ensure_basic` creates one)."""
    return DoctorSubscription.objects.filter(doctor_id=user.pk).exists()


def ensure_basic(user, actor, *, reason=SIGNUP, started_on=None):
    """Give the doctor `user` a Basic record (active, no subscription id, no end date,
    no period, auto-renew off, not manual, version 1, started `started_on` or today) and
    its change row, made by `actor` for `reason`. Returns the new record, or None for a
    staff or superuser account or a doctor who has one. Reads no catalogue table. Must run
    inside `transaction.atomic()` (the caller's: signup's, the Django admin's); raises
    ServiceError otherwise."""
    if not transaction.get_connection().in_atomic_block:
        raise ServiceError('subscriptions.service.ensure_basic must run inside '
                           'transaction.atomic()')
    _check_actor(actor)
    if not is_client(user) or _has_record(user):
        return None
    now = timezone.now()
    try:
        with transaction.atomic():  # a savepoint: losing a race leaves the caller's intact
            record = DoctorSubscription.objects.create(
                doctor_id=user.pk, tier=BASIC, subscription_id=None,
                started_on=started_on or _madrid_day(now), ends_on=None, billing_period='',
                auto_renew=False, status=DoctorSubscription.ACTIVE, manual=False,
                version=1, actor_type=actor.type, actor_uuid=actor.uuid, created_at=now,
                updated_at=now)
            SubscriptionChange.objects.create(
                record=record, at=now, actor_type=actor.type, actor_uuid=actor.uuid,
                reason=reason, before={}, after=record.business_values(), version=1)
    except IntegrityError:
        if DoctorSubscription.objects.filter(doctor_id=user.pk).exists():
            return None  # another transaction gave it one meanwhile
        raise
    return record


_STATUSES = {value for value, _label in DoctorSubscription.STATUSES}
_PERIODS = {value for value, _label in DoctorSubscription.BILLING_PERIODS}
_BOOLEANS = ('auto_renew', 'manual')
# The levels a record may be set to renew as (epic-subscriptions 8.9): '' (the same level)
# or Advanced, on a standard Premium record only.
_RENEWS_AS = ('', 'advanced')


def _check(record, fields, actor):
    """Check the values `fields` would give the record; raise ChangeRefused."""
    unknown = set(fields) - set(DoctorSubscription.BUSINESS_FIELDS)
    if unknown:
        raise ChangeRefused(f'not a field of the record: {", ".join(sorted(unknown))}')
    if fields.get('manual') is True and actor.type == DOCTOR:
        raise ChangeRefused('a doctor cannot make a record manual')
    values = {name: getattr(record, name) for name in DoctorSubscription.BUSINESS_FIELDS}
    values.update(fields)
    if (actor.type == DOCTOR and values['manual']
            and {'tier', 'subscription_id'} & set(fields)):
        # A doctor leaving a manual record that no longer counts (_write's lock) moves to
        # a standard subscription: the record is no longer manual.
        values['manual'] = False
    if values['tier'] not in DoctorSubscription.TIERS:
        raise ChangeRefused(f'tier is one of {", ".join(DoctorSubscription.TIERS)}')
    if values['status'] not in _STATUSES:
        raise ChangeRefused(f'status is one of {", ".join(sorted(_STATUSES))}')
    if values['billing_period'] not in _PERIODS:
        raise ChangeRefused('billing_period is "", monthly or upfront')
    for name in _BOOLEANS:
        if not isinstance(values[name], bool):
            raise ChangeRefused(f'{name} is True or False')
    for name in ('started_on', 'ends_on'):
        value = values[name]
        if (value is None and name == 'started_on') or (
                value is not None and (not isinstance(value, date)
                                       or isinstance(value, datetime))):
            raise ChangeRefused(f'{name} is a date')
    if values['ends_on'] is not None and values['ends_on'] < values['started_on']:
        raise ChangeRefused('the end date is before the start date')
    if values['renews_as'] not in _RENEWS_AS:
        raise ChangeRefused('renews_as is "" or advanced')
    if values['renews_as'] and (values['tier'] != PREMIUM or values['manual']):
        # Epic-subscriptions 8.9: only a standard Premium record renews as Advanced; a change
        # of its level (a drop to Basic, a staff change, a renewal at Advanced) ends the choice.
        if 'renews_as' in fields:
            raise ChangeRefused('only a standard Premium record renews as Advanced')
        values['renews_as'] = ''
    if values['status'] == DoctorSubscription.CANCELLED and values['ends_on'] is None:
        raise ChangeRefused('a cancelled record has an end date')
    subscription_id = values['subscription_id']
    if subscription_id is None:
        if values['tier'] != BASIC or values['manual']:
            raise ChangeRefused('a paid or manual record names its catalogue subscription')
        return values
    if values['tier'] == BASIC and not values['manual']:
        raise ChangeRefused('a standard Basic record holds the level only (no subscription)')
    row = resolver.subscription_by_id(subscription_id)
    if not (row is not None and row.tier == values['tier']
            and row.manual == values['manual']) and not values['manual']:
        # Epic-subscriptions 8.14: the row gone or changed, the term's copy still holds it
        # (its id and dates unchanged: a staff change of level or dates needs a live row).
        copy = _terms_for(record, subscription_id, values['started_on'], values['ends_on'],
                          renews_as=values['renews_as'])
        if copy is not None and copy.tier == values['tier'] and not copy.manual:
            values['subscription_id'] = copy.pk
            return values
    if row is None:
        raise ChangeRefused(f'the subscription {subscription_id} is not in the catalogue')
    if row.tier != values['tier']:
        raise ChangeRefused(f'the subscription {row.code or row.pk} is {row.tier}, not '
                            f'{values["tier"]}')
    if row.manual != values['manual']:
        raise ChangeRefused(f'the subscription {row.code or row.pk} is '
                            f'{"manual" if row.manual else "standard"}; the record '
                            f'{"is" if values["manual"] else "is not"} manual')
    values['subscription_id'] = row.pk
    return values


def _write(user, expected_version, actor, reason, fields, order_id=None, after=None):
    """Lock the doctor's row and then the record, check the version and the manual lock, check
    the values, apply, version + 1, change row (naming `order_id`, a purchase's order, when
    given); then `after(record)` when given (the caller's follow-up in the same transaction:
    8.10's grants) and, after the outermost transaction commits, the doctor's `client.updated`
    with the subscription block (`accounts.client_sync.emit_on_commit`, 8.10: in its own
    transaction, no doctor-row lock here); in a transaction (the caller's, when there is
    one)."""
    from accounts import client_sync

    _check_actor(actor)
    if not reason or len(reason) > SubscriptionChange._meta.get_field('reason').max_length:
        raise ChangeRefused('reason is a short code')
    with transaction.atomic():
        account = get_user_model().objects.filter(pk=user.pk).first()
        record = (DoctorSubscription.objects.select_for_update()
                  .filter(doctor_id=user.pk).first())
        if record is None or account is None or not is_client(account):
            raise RecordGone(user.pk)  # a staff account's record is ignored
        if record.version != expected_version:
            raise StaleVersion(record.version)
        if (record.manual and actor.type == DOCTOR
                and _counts(record, resolver.today())):
            raise ManualLocked('a manual subscription is changed by an admin user only')
        values = _check(record, fields, actor)
        before = record.business_values()
        for name, value in values.items():
            setattr(record, name, value)
        record.version += 1
        record.actor_type, record.actor_uuid = actor.type, actor.uuid
        record.updated_at = timezone.now()
        record.save()
        SubscriptionChange.objects.create(
            record=record, at=record.updated_at, actor_type=actor.type,
            actor_uuid=actor.uuid, reason=reason, before=before,
            after=record.business_values(), version=record.version, order_id=order_id)
        if after is not None:
            after(record)
        client_sync.emit_on_commit(user.uid)
        return record


def change(user, *, expected_version, actor, reason, **fields):
    """Change the doctor's record (`fields`: any of its business fields), made by `actor`
    for `reason` (a short code), when it is still at `expected_version`: see the module
    docstring. Returns the record."""
    return _write(user, expected_version, actor, reason, fields)


def reset_to_basic(user):
    """Put the doctor back on a standard Basic (active, no subscription, no period or end
    date, auto-renew off, not manual, started today), by the system with reason
    `TEST_RESET`, so a test doctor on a staging site can buy again; a doctor without a
    record gets one. For the `reset_to_basic` command only, which refuses outside the
    staging sites. Returns the record. RecordGone for a staff or superuser account."""
    with transaction.atomic():
        record = record_of(user)
        if record is None:
            if not is_client(user):
                raise RecordGone(user.pk)
            return ensure_basic(user, SYSTEM_ACTOR, reason=TEST_RESET)
        return _write(user, record.version, SYSTEM_ACTOR, TEST_RESET, {
            'tier': BASIC, 'subscription_id': None, 'manual': False, 'auto_renew': False,
            'status': DoctorSubscription.ACTIVE, 'billing_period': '',
            'started_on': resolver.today(), 'ends_on': None})


def assign_manual(user, subscription, *, expected_version, actor, ends_on=None):
    """Assign the manual catalogue subscription `subscription` (a
    `catalogue.models.Subscription`) to the doctor, by an admin user or the system: the
    record takes its tier and id, manual on, auto-renew off, active, nothing billed,
    started today, ending `ends_on` (None for none). A doctor actor, a standard row, a
    deactivated one or one past its `sold_until` (story 5.18) is ChangeRefused. It
    replaces a paid or a manual record at once (epic-subscriptions 8.10): the record's open renewal, month and upgrade orders are
    cancelled first (`_cancel_open_orders`), the first 12-month window of the row's included cases
    is granted (`grant_manual_term`), the doctor's `client.updated` goes with the new state
    and the assignment email is queued after commit (`manual_assigned_notice`); all in the
    caller's transaction. Returns the record."""
    from .tasks import send_manual_assigned
    _check_actor(actor)
    if actor.type == DOCTOR:
        raise ChangeRefused('a doctor cannot assign a manual subscription')
    if not subscription.manual:
        raise ChangeRefused(f'the subscription {subscription.code or subscription.pk} is '
                            'standard, not manual')
    if not subscription.active:
        raise ChangeRefused(f'the subscription {subscription.code or subscription.pk} is '
                            'deactivated')
    if not subscription.sold_on(resolver.today()):  # story 5.18: past its last day of sale
        raise ChangeRefused(f'the subscription {subscription.code or subscription.pk} is '
                            'no longer sold (past its last day of sale)')

    def follow_up(record):
        grant_manual_term(record)

    with transaction.atomic():
        # The open orders go first, before `_write` locks the record (the payment hooks lock
        # an order, then the record); a refused or stale write rolls the cancellations back.
        current = DoctorSubscription.objects.filter(doctor_id=user.pk).first()
        if current is not None:
            _cancel_open_orders(current, actor)
        record = _write(user, expected_version, actor, MANUAL_ASSIGNED, {
            'tier': subscription.tier, 'subscription_id': subscription.pk, 'manual': True,
            'auto_renew': False, 'status': DoctorSubscription.ACTIVE, 'billing_period': '',
            'started_on': resolver.today(), 'ends_on': ends_on}, after=follow_up)
        enqueue_on_commit(send_manual_assigned, str(record.pk), record.version)
    return record


def end_manual(user, *, expected_version, actor):
    """End the doctor's manual subscription now (epic-subscriptions 8.10), by an admin user or
    the system: the record goes to a standard Basic (active, no subscription, no period or end
    date, auto-renew off, started today), reason `manual_ended`, and the doctor's
    `client.updated` goes with it. No email. ChangeRefused for a doctor actor or a standard
    record (nothing changed); StaleVersion, RecordGone as `change`. Returns the record."""
    _check_actor(actor)
    if actor.type == DOCTOR:
        raise ChangeRefused('a doctor cannot end a manual subscription')
    with transaction.atomic():
        record = (DoctorSubscription.objects.select_for_update()
                  .filter(doctor_id=user.pk).first())
        if record is None:
            raise RecordGone(user.pk)
        if record.version != expected_version:
            raise StaleVersion(record.version)
        if not record.manual:
            raise ChangeRefused('only a manual subscription is ended here')
        return _write(user, expected_version, actor, MANUAL_ENDED, _basic_fields(
            resolver.today()))


def _basic_fields(day):
    """The values of a standard Basic record started `day`."""
    return {'tier': BASIC, 'subscription_id': None, 'manual': False, 'auto_renew': False,
            'status': DoctorSubscription.ACTIVE, 'billing_period': '', 'started_on': day,
            'ends_on': None}


def _cancel_open_orders(record, actor):
    """Cancel the open renewal, month and upgrade orders of the record (a manual subscription
    replaces the paid one at once: epic-subscriptions 8.10, user decision 2026-11-30), and
    expire its pending upgrades. An order that cannot be cancelled (a payment attempt of a
    gateway is open, it moved meanwhile) is logged by UUID and left: the doctor may still pay
    it, and `activate` then keeps the payment for staff to refund. Inside the caller's
    transaction."""
    from payments import service as payments
    from payments.models import Order

    ids = {order_id for order_id in (
        *Renewal.objects.filter(record=record).values_list('order_id', flat=True),
        *MonthlyCharge.objects.filter(record=record).values_list('order_id', flat=True),
        *Upgrade.objects.filter(record=record).values_list('order_id', flat=True))
        if order_id is not None}
    for order in Order.objects.filter(pk__in=ids, state__in=Order.OPEN_STATES):
        try:
            with transaction.atomic():  # a savepoint: one order never undoes the rest
                payments.cancel(order, expected_version=order.version, actor=actor)
        except payments.OrderError as failure:
            logger.warning('subscription record %s: order %s was not cancelled by the manual '
                           'assignment (%s)', record.pk, order.pk, type(failure).__name__)
    Upgrade.objects.filter(record=record, outcome=UPGRADE_PENDING).update(
        outcome=UPGRADE_EXPIRED, updated_at=timezone.now())


# --- Manual subscriptions: included cases, expiry, the admin site's block (8.10) ------------

def client_block(user):
    """The `subscription` block of the doctor's `client.updated` (mytp-core 0.41.0,
    `SubscriptionItem`): the record's full state, the included cases granted, used and left
    today, and the record's own version; None for an account with no record (staff, or a
    doctor not yet given Basic). Reads only."""
    record = record_of(user)
    if record is None:
        return None
    row = subscription_named(record.subscription_id, record) if record.subscription_id else None
    granted, used, remaining = included.summary(user)
    return {
        'level': record.tier,
        'subscription_id': str(record.subscription_id) if record.subscription_id else None,
        'code': (getattr(row, 'code', '') or '') if row is not None else '',
        'manual': record.manual, 'status': record.status, 'started_on': record.started_on,
        'ends_on': record.ends_on, 'billing_period': record.billing_period,
        'auto_renew': record.auto_renew, 'included_granted': granted,
        'included_used': used, 'included_remaining': remaining, 'version': record.version}


def _manual_window(record, day):
    """(starts_on, ends_on) of the 12-month window of a manual record that holds `day`:
    rolling from the record's `started_on`, the last one cut at its `ends_on`; None before
    the start or after the end."""
    started = record.started_on
    if day < started or (record.ends_on is not None and day > record.ends_on):
        return None
    years = 0
    while started + relativedelta(years=years + 1) <= day:
        years += 1
    start = started + relativedelta(years=years)
    end = started + relativedelta(years=years + 1) - timedelta(days=1)
    if record.ends_on is not None:
        end = min(end, record.ends_on)
    return start, end


def _manual_source(record, window_start):
    """The grant's source id of the window starting `window_start`: made from the record, the
    catalogue row, the record's start and end date (so a new assignment, even the same day to
    another row or with another end date, grants again), the same every time."""
    return uuid5(record.pk, f'manual_term:{record.subscription_id}:{record.started_on}:'
                            f'{record.ends_on}:{window_start}')


def manual_term_sources(user, day=None):
    """The source ids of the included-case grants that count for the doctor on `day` (today
    when None) through a manual subscription: the current window's, while the record is a
    manual one that counts; [] otherwise. Reads only."""
    day = day or resolver.today()
    record = record_of(user)
    if not (record is not None and record.manual and record.subscription_id is not None
            and _counts(record, day)):
        return []
    window = _manual_window(record, day)
    return [_manual_source(record, window[0])] if window is not None else []


def grant_manual_term(record, day=None):
    """Grant the included cases of the manual record's current 12-month window (`day`, today
    when None) when it has no grant yet: the catalogue row's own `tps_branded` number, all
    at once, from the window's start to its end (`manual_term`). Nothing for a record that is
    not a manual one that counts, a row without cases, or a row gone from the catalogue
    (logged). Returns True when a grant was created. Inside the caller's transaction."""
    day = day or resolver.today()
    if not (record is not None and record.manual and record.subscription_id is not None
            and _counts(record, day)):
        return False
    window = _manual_window(record, day)
    if window is None:
        return False
    row = resolver.subscription_by_id(record.subscription_id)
    if row is None:
        logger.error('subscription record %s: its subscription %s is not in the catalogue; '
                     'no included cases granted', record.pk, record.subscription_id)
        return False
    count = resolver.included_cases(row, included.DEFAULT_CATEGORY)
    if not count:
        return False
    _grant, created = included.grant_manual(
        doctor_uid=record.doctor.uid, source_id=_manual_source(record, window[0]),
        count=count, starts_on=window[0], ends_on=window[1])
    return created


def grant_manual_terms(day=None):
    """The daily step: grant the window that starts today (or any not yet granted) of every
    manual record that counts, and send the doctor's `client.updated` with the new numbers (after the commit);
    each record in its own transaction, a failure logged by record UUID. Returns how many
    grants were made."""
    from accounts import client_sync

    day = day or resolver.today()
    made = 0
    pks = (DoctorSubscription.objects.filter(manual=True, started_on__lte=day)
           .exclude(status__in=(DoctorSubscription.EXPIRED, DoctorSubscription.CANCELLED))
           .exclude(ends_on__lt=day).order_by('pk').values_list('pk', flat=True))
    for pk in list(pks):
        try:
            with transaction.atomic():
                record = (DoctorSubscription.objects.select_for_update()
                          .select_related('doctor').filter(pk=pk).first())
                if grant_manual_term(record, day):
                    client_sync.emit_on_commit(record.doctor.uid)
                    made += 1
        except Exception as failure:  # noqa: BLE001 - one record never stops the run
            logger.error('manual subscription grant failed: record %s (%s)', pk,
                         type(failure).__name__, exc_info=True)
    return made


def _drop_manual_ended(day):
    """Drop to Basic every manual record whose end date passed before `day` (the day after
    `ends_on`), by the system, reason `manual_expired`, and queue the "subscription ended"
    email (once per record and term, after commit); each record in its own transaction, a
    failure logged by record UUID. Returns how many were dropped."""
    dropped = 0
    pks = (DoctorSubscription.objects.filter(manual=True, ends_on__lt=day)
           .exclude(status=DoctorSubscription.EXPIRED).order_by('ends_on', 'pk')
           .values_list('pk', flat=True))
    for pk in list(pks):
        try:
            with transaction.atomic():
                record = (DoctorSubscription.objects.select_for_update()
                          .select_related('doctor').filter(pk=pk).first())
                if not (record is not None and record.manual and record.ends_on is not None
                        and record.ends_on < day
                        and record.status != DoctorSubscription.EXPIRED):
                    continue
                term_ends_on = record.ends_on
                _write(record.doctor, record.version, SYSTEM_ACTOR, MANUAL_EXPIRED,
                       _basic_fields(day))
                _queue_ended(record.pk, term_ends_on)
                dropped += 1
        except Exception as failure:  # noqa: BLE001 - one record never stops the run
            logger.error('manual subscription expiry failed: record %s (%s)', pk,
                         type(failure).__name__, exc_info=True)
    return dropped


@dataclass(frozen=True)
class ManualNotice:
    """What the assignment email says: the doctor (`user`), the `tier` and catalogue row
    (`subscription`, None when gone) assigned and its `ends_on` (None for none)."""
    user: object
    tier: str
    subscription: object
    ends_on: date | None


def manual_assigned_notice(record_id, version):
    """The `ManualNotice` of the assignment that made the record `record_id` version `version`,
    or None when that version is not an assignment of a doctor. Reads only."""
    record = (DoctorSubscription.objects.select_related('doctor')
              .filter(pk=record_id).first())
    if record is None or not is_client(record.doctor):
        return None
    change = record.changes.filter(version=version, reason=MANUAL_ASSIGNED).first()
    if change is None:
        return None
    after = change.after or {}
    ends_on = date.fromisoformat(after['ends_on']) if after.get('ends_on') else None
    return ManualNotice(user=record.doctor, tier=after.get('tier') or BASIC,
                        subscription=subscription_named(after.get('subscription_id'), record),
                        ends_on=ends_on)


# --- Buying Advanced or Premium (epic-subscriptions entry 5) ----------------------------------

def monthly_possible(user):
    """Whether the doctor may be billed monthly (a 12-month commitment, renewed by charging
    a saved card): their `subscription` billing rule (the profile country's group) lists,
    for their country, a gateway of this region that can save cards now
    (`payments.gateways.can_save_cards`). The fake gateway never counts. Reads only."""
    if not is_client(user):
        return False
    country = _country(user)
    rule = resolver.billing_rule(country, resolver.SUBSCRIPTION_CATEGORY)
    if rule is None:
        return False
    region = set(settings.REGION_PROFILE.gateways)
    return any(name != gateways.FAKE and name in region and gateways.can_save_cards(name)
               for name in rule.gateways_for(country))


def term_of(day):
    """(started_on, ends_on) of a subscription bought on `day` (a Madrid date): 12 months,
    the last day included."""
    return day, day + TERM - timedelta(days=1)


def purchase_values(order):
    """The record's business values (`business_values`: JSON-ready) right after the
    purchase `order` activated it, or None when it changed no record. Reads only."""
    change = SubscriptionChange.objects.filter(order_id=order.pk).first()
    return None if change is None else dict(change.after)


def _report(order_id, what):
    """An error to Sentry (and the log) naming the order by its UUID only (AD-23)."""
    import sentry_sdk
    message = f'subscription purchase {what}: order {order_id}'
    logger.warning(message)  # not error: the one explicit capture below reaches Sentry
    with sentry_sdk.new_scope() as scope:
        scope.set_tag('subscriptions.purchase', what)
        sentry_sdk.capture_message(message, level='error')


def activate(order):
    """The `paid` receiver of a SUBSCRIPTION order (`subscriptions_activate`): move the
    buyer's record to the bought tier (see the module docstring), inside the transition's
    transaction. Idempotent per order (the change row names it). Never raises for a
    record that cannot take it: the payment is kept and Sentry hears of it. Returns the
    record when it changed it now, else None."""
    from payments.models import Order

    if order.kind != Order.SUBSCRIPTION or order.user_id is None:
        return None
    if SubscriptionChange.objects.filter(order_id=order.pk).exists():
        return None  # activated by an earlier `paid`
    # Epic-subscriptions 8.6: a renewal order (the job's, or "Renew now") is never a
    # purchase. Its `Renewal` row names it; one being made right now (a 0.00 order is paid
    # inside its creation) is named by `_RENEWING`.
    renewal = _renewal_of_order(order)
    if renewal is not None:
        return _renew(order, renewal)
    # Epic-subscriptions 8.7: a month order of a monthly record, named by its
    # `MonthlyCharge` row, is never a purchase either.
    charge = _month_of_order(order)
    if charge is not None:
        return _month_paid(order, charge)
    # Epic-subscriptions 8.8: an upgrade order of an annual record, named by its `Upgrade`
    # row (or by `_UPGRADING` while a 0.00 one is being made), is never a purchase.
    found = _upgrade_of_order(order)
    if found is not None:
        return _apply_upgrade(order, found)
    line = order.lines.order_by('position').first()
    row = resolver.subscription_by_id(line.subscription_id) if line is not None else None
    if row is None or row.tier == BASIC or row.manual:
        _report(order.pk, 'not a paid standard subscription')
        return None
    user = get_user_model().objects.filter(pk=order.user_id).first()
    if user is None or not is_client(user):
        _report(order.pk, 'not a doctor')
        return None
    ensure_basic(user, SYSTEM_ACTOR, reason=BACKFILL)  # a doctor the previous release left without one
    record = (DoctorSubscription.objects.select_for_update()
              .filter(doctor_id=user.pk).first())
    day = resolver.today(order.paid_at)
    if record is None or (_counts(record, day) and (record.manual or record.tier != BASIC)):
        # Moved since the order was made (a manual subscription, another purchase).
        _report(order.pk, 'record cannot take it')
        return None
    started_on, ends_on = term_of(day)
    try:
        record = _write(user, record.version, doctor_actor(user), PURCHASE, {
            'tier': row.tier, 'subscription_id': row.pk, 'billing_period': line.period,
            'started_on': started_on, 'ends_on': ends_on, 'auto_renew': True,
            'status': DoctorSubscription.ACTIVE}, order_id=order.pk)
    except (ChangeRefused, ManualLocked, RecordGone, StaleVersion) as refused:
        _report(order.pk, f'refused ({type(refused).__name__})')
        return None
    _hold_terms(record, row)  # epic-subscriptions 8.14: the term's terms, held
    # Epic-subscriptions 13: the term's included cases, frozen from the catalogue now. A
    # fault here never undoes the payment (the backfill command can grant it later).
    try:
        with transaction.atomic():
            included.grant_term(
                doctor_uid=user.uid, order_id=order.pk,
                count=resolver.included_cases(row, included.DEFAULT_CATEGORY),
                accrual=line.period, starts_on=started_on, ends_on=ends_on)
    except Exception as failure:  # noqa: BLE001
        logger.error('order %s: the included cases could not be granted: %s', order.pk,
                     type(failure).__name__, exc_info=True)
        _report(order.pk, 'included cases not granted')
    from .tasks import send_purchase_email
    enqueue_on_commit(send_purchase_email, str(order.pk))
    return record


def open_purchase(user):
    """The doctor's open subscription order (in checkout or waiting for its payment), or
    None. Reads only."""
    from payments import service as payments
    return payments.open_subscription_order(user)


def purchase(user, subscription, period, voucher_code=''):
    """Buy `subscription` (a catalogue row) for `period` (`MONTHLY` or `UPFRONT`): the
    doctor's open subscription order when there is one (no second order), else a new one,
    made under a lock on the doctor's row. The card is saved whenever `monthly_possible`.
    Raises `pricing.OrderRefused` for a period not offered (monthly where it is not
    possible, or without a price) and for a voucher code with monthly (`voucher_period`), for a level the doctor cannot buy now (a paid tier, a
    manual record that counts: `subscription_not_offered`),
    or whatever the voucher or the pricing refuses; `payments.service.NoPaymentMethod`
    and `OrderError` pass through. A voucher covering the whole price gives an order
    already paid. A doctor on a paid level that counts (standard) upgrades mid-term instead
    (epic-subscriptions 8.8: `upgrade`, the period ignored, `UpgradeRefused`)."""
    from payments import service as payments

    # Epic-subscriptions 8.8: an Advanced holder buying Premium upgrades mid-term (same
    # commitment, the period kept): `upgrade` owns the rules.
    held = record_of(user)
    if (held is not None and held.tier in PAID_TIERS and not held.manual
            and _counts(held, resolver.today())):
        return upgrade(user, subscription, voucher_code)
    possible = monthly_possible(user)
    if period == MONTHLY and (not possible or subscription.monthly_price is None):
        raise pricing.OrderRefused(pricing.PERIOD_NOT_OFFERED,
                                   'monthly is not offered to this doctor')
    if period == UPFRONT and subscription.upfront_price is None:
        raise pricing.OrderRefused(pricing.PERIOD_NOT_OFFERED, 'no upfront price')
    if period not in (MONTHLY, UPFRONT):
        raise pricing.OrderRefused(pricing.PERIOD_NOT_OFFERED, 'unknown period')
    if voucher_code and period == MONTHLY:
        raise pricing.OrderRefused(pricing.VOUCHER_PERIOD,
                                   'a voucher applies to the year upfront only')
    from . import vouchers
    voucher = vouchers.voucher_for_code(voucher_code) if voucher_code else None
    with transaction.atomic():
        # One purchase at a time per doctor: a second request waits, then finds the
        # first one's order.
        get_user_model().objects.select_for_update().get(pk=user.pk)
        pending = open_purchase(user)
        if pending is not None:
            return pending
        # Checked under the lock (a request racing a `paid`, another caller): only a doctor
        # who can switch, on Basic, may buy a level they can upgrade to.
        options = upgrade_options(user)
        found = options.level(subscription.tier) if options.on_offer else None
        if (found is None or not found.can_upgrade or not options.can_switch
                or options.tier in PAID_TIERS):
            raise pricing.OrderRefused(pricing.SUBSCRIPTION_NOT_OFFERED,
                                       'this doctor cannot buy this level now')
        return payments.create_subscription_order(
            user, subscription, period, actor=payments.doctor_actor(user),
            voucher=voucher, save_card=possible)


# --- Included cases (epic-subscriptions 13) ---------------------------------------------------

def included_left(user, day=None):
    """`(left, earned)` of the doctor's included TPS branded cases on `day` (today when
    None): see `subscriptions.included.left`. None when no grant counts (Basic, expired,
    a manual or dropped record, a term over) or the grants give none. Reads only."""
    if not is_client(user):
        return None
    found = included.left(user, day)
    if found is None or found[1] <= 0:
        return None
    return found


def _purchase_of(record, day=None):
    """The order id of the purchase or renewal that started the record's term running on
    `day` (its latest `purchase` or `renewal` change whose term has started by then: a term
    renewed in advance starts only after the current one), or None. Without `day`, the
    latest."""
    rows = (SubscriptionChange.objects.filter(record=record, reason__in=(PURCHASE, RENEWAL),
                                              order_id__isnull=False)
            .order_by('-version').values_list('order_id', 'after'))
    for order_id, after in rows:
        started_on = (after or {}).get('started_on') or ''
        if day is None or started_on <= day.isoformat():
            return order_id
    return None


def _missing_grant(record, day):
    """(order id, catalogue row) of the grant the record's current term lacks, or None:
    the record counts on `day` as a standard paid tier of a client (not staff), bought by
    an order without a grant, and its row is in the catalogue. The one check of the dry
    run and the real run of `grant_included_cases`."""
    if (record is None or record.manual or record.tier not in PAID_TIERS
            or not _counts(record, day) or record.ends_on is None
            or not is_client(record.doctor)):
        return None
    order_id = _purchase_of(record, day)
    if order_id is None or included.has_term_grant(order_id):
        return None
    row = resolver.subscription_by_id(record.subscription_id)
    if row is None:
        logger.error('subscription record %s: its subscription %s is not in the catalogue; '
                     'no included cases granted', record.pk, record.subscription_id)
        return None
    return order_id, row


def records_missing_a_grant(day=None):
    """The doctor pks (in order) whose record lacks its term's included-case grant
    (`_missing_grant`): those activated before epic-subscriptions 13
    (`grant_included_cases`). Reads only."""
    day = day or resolver.today()
    records = (DoctorSubscription.objects.filter(manual=False, tier__in=PAID_TIERS)
               .exclude(status=DoctorSubscription.EXPIRED).select_related('doctor')
               .order_by('doctor_id'))
    return [record.doctor_id for record in records if _missing_grant(record, day)]


def grant_missing_term(doctor_pk, day=None):
    """Give the doctor `doctor_pk` the grant of their current term when it is missing
    (`_missing_grant`): today's catalogue number for the held row, the record's period and
    term. Returns True when a grant was created. Run it inside a transaction (the
    command's, one per doctor)."""
    day = day or resolver.today()
    record = (DoctorSubscription.objects.select_for_update()
              .filter(doctor_id=doctor_pk).select_related('doctor').first())
    found = _missing_grant(record, day)
    if found is None:
        return False
    order_id, row = found
    period = record.billing_period if record.billing_period in (MONTHLY, UPFRONT) else UPFRONT
    _grant, created = included.grant_term(
        doctor_uid=record.doctor.uid, order_id=order_id,
        count=resolver.included_cases(row, included.DEFAULT_CATEGORY), accrual=period,
        starts_on=record.started_on, ends_on=record.ends_on)
    return created


# --- Annual renewals (epic-subscriptions 8.6) -------------------------------------------------

# The reminder goes this many days before `ends_on`; "Renew now" is offered as long.
RENEWAL_NOTICE = timedelta(days=30)
# The `run_once` effects of the renewal emails (period: the term's `ends_on`).
REMINDER_EFFECT = 'subscription_renewal_reminder'
LINK_EFFECT = 'subscription_renewal_link'
RECEIPT_EFFECT = 'subscription_renewal_receipt'
PENDING, RENEWAL_PAID = Renewal.PENDING, Renewal.PAID
DECLINED, NO_CARD, UNKNOWN, NOT_SOLD = (Renewal.DECLINED, Renewal.NO_CARD, Renewal.UNKNOWN,
                                        Renewal.NOT_SOLD)
# The outcomes that email the doctor a payment link (or, not sold, that the term ends).
LINK_OUTCOMES = (DECLINED, NO_CARD, NOT_SOLD)

# (record pk, term_ends_on) of the renewal order being created now: its `paid` hook may fire
# inside the creation (an order a voucher covers in full), before its `Renewal` row names it.
_RENEWING = contextvars.ContextVar('subscriptions_renewing', default=None)


def _annual(record):
    """Whether the record takes part in annual renewals: a standard (not manual), upfront,
    active paid-tier record with an end date."""
    return (record is not None and not record.manual and record.tier in PAID_TIERS
            and record.billing_period == UPFRONT and record.ends_on is not None
            and record.status == DoctorSubscription.ACTIVE)


def _annual_records():
    return DoctorSubscription.objects.filter(
        manual=False, tier__in=PAID_TIERS, billing_period=UPFRONT,
        status=DoctorSubscription.ACTIVE, ends_on__isnull=False)


def _sold_row(record):
    """The record's held catalogue row when it can still be renewed (in the catalogue,
    active and not past its `sold_until` (story 5.18), of the record's tier, standard),
    else None: the term then just ends (the doctor is told on `ends_on`, `NOT_SOLD`)."""
    row = resolver.subscription_by_id(record.subscription_id)
    if (row is None or not row.active or not row.sold_on(resolver.today())
            or row.tier != record.tier or row.manual):
        return None
    return row


def _order(order_id):
    from payments.models import Order
    return Order.objects.filter(pk=order_id).first() if order_id else None


def _card_last4(user):
    """The last 4 digits of the doctor's saved card at a gateway that can charge it for a
    subscription order of theirs (their `subscription` rule's gateways, then the fake one),
    '' when none ('payment link'). Reads only; nothing of the card but the last 4."""
    from payments import repeat
    country = _country(user)
    rule = resolver.billing_rule(country, resolver.SUBSCRIPTION_CATEGORY)
    names = list(rule.gateways_for(country)) if rule is not None else []
    names.append(gateways.FAKE)
    for name in dict.fromkeys(names):
        if gateways.can_save_cards(name):
            card = repeat.saved_card(user, name)
            if card is not None:
                return card.last4 or '****'
    return ''


@dataclass(frozen=True)
class RenewalInfo:
    """The renewal line of the upgrade screen ("Your current level"): the record's `tier`
    and held catalogue row (`subscription`, None when gone), the term's `ends_on` (the
    renewal date of an annual term: the card is charged, or the link sent, that day),
    whether the held row is still `sold` (active, of the record's tier and kind; else the
    term just ends), `auto_renew`, the saved card's `card_last4` ('' for a payment link), its
    upfront `price` today (monthly: its monthly price; None when not sold or without one),
    whether the doctor `can_renew_now` (the last 30 days of an annual term, sold with a
    price) and the record's `version` (for `set_auto_renew`). A monthly record
    (epic-subscriptions 8.7) also has `monthly` True, `next_charge_on` (the day its card is
    charged next: the next month due, or the next retry of a failed one; None when nothing
    more is charged in the term), `past_due` (a month unpaid, retried), `renews_on` (the
    first day after the term: the renewal's charge), `pay_link` (the failed month has an
    order the doctor can pay) and, for a row no longer sold, `drop_on` (the day the doctor is
    on Basic: the commitment is charged at its held fee to `ends_on`, never renewed; while a
    month is past due, the day of its last retry). It is
    shown past `ends_on` while the renewal month is pending or retried.

    Epic-subscriptions 8.9: `renews_as` is the level of the next term (the record's tier, or
    Advanced when the doctor chose it: `downgrade`), `next_subscription` the catalogue row it
    is bought at (`_renewal_row`: `sold`, `price` and `can_renew_now` are that row's),
    `can_undo` whether the choice can still be undone (not once the renewal is made) and
    `switches_on` the first day of a next term already paid at Advanced (the record is
    Premium until then)."""
    tier: str
    subscription: object
    ends_on: date
    sold: bool
    auto_renew: bool
    card_last4: str
    price: object
    can_renew_now: bool
    version: int
    monthly: bool = False
    next_charge_on: date | None = None
    past_due: bool = False
    renews_on: date | None = None
    pay_link: bool = False
    drop_on: date | None = None
    renews_as: str = ''
    next_subscription: object = None
    downgrade: bool = False
    can_undo: bool = False
    switches_on: date | None = None


def renewal_info(user, day=None):
    """The doctor's `RenewalInfo` on `day` (today when None), or None when their record does
    not take part in annual renewals or monthly charges (Basic, manual, a term over). Reads
    only."""
    day = day or resolver.today()
    record = record_of(user)
    if record is None or not _counts(record, day) or record.ends_on is None:
        return None
    if _monthly(record) and (day <= record.ends_on or _renewal_month_open(record)):
        row = _current_row(record)
        next_row = _renewal_row(record)
        sold = next_row is not None
        failed = _failed_charge(record)
        order = _order(failed.order_id) if failed is not None else None
        return RenewalInfo(
            tier=record.tier, subscription=row, ends_on=record.ends_on, sold=sold,
            auto_renew=record.auto_renew, card_last4=_card_last4(user),
            price=next_row.monthly_price if sold else None, can_renew_now=False,
            version=record.version, monthly=True, **_next_term(record, next_row, day),
            next_charge_on=_next_charge_on(record, day),
            past_due=record.status == DoctorSubscription.PAST_DUE,
            renews_on=record.ends_on + timedelta(days=1),
            pay_link=order is not None and order.state in order.OPEN_STATES,
            drop_on=None if sold else (
                failed.due_on + timedelta(days=RETRY_DAYS[-1])
                if failed is not None and record.status == DoctorSubscription.PAST_DUE
                else record.ends_on + timedelta(days=1)))
    if day > record.ends_on or not _annual(record):
        return None
    row = _current_row(record)
    next_row = _renewal_row(record)
    sold = next_row is not None
    price = next_row.upfront_price if sold else None
    return RenewalInfo(
        tier=record.tier, subscription=row, ends_on=record.ends_on, sold=sold,
        auto_renew=record.auto_renew, card_last4=_card_last4(user), price=price,
        can_renew_now=price is not None and record.ends_on - RENEWAL_NOTICE <= day,
        version=record.version, **_next_term(record, next_row, day))


def _next_term(record, next_row, day):
    """The next term's fields of `RenewalInfo` (epic-subscriptions 8.9)."""
    switching = _pending_switch(record)
    return {
        'renews_as': record.renews_as or record.tier,
        'next_subscription': next_row or switching or (
            _downgrade_row(record) if record.renews_as
            else _current_row(record)),
        'downgrade': bool(record.renews_as),
        # Auto-renew off wins (the term ends, Basic): no next level to undo then.
        'can_undo': (bool(record.renews_as) and record.auto_renew
                     and _downgrade_locked(record, day) is None),
        'switches_on': record.started_on if switching is not None else None,
    }


def set_auto_renew(user, on, *, expected_version):
    """Turn the doctor's auto-renew on or off (the upgrade screen's button), by the doctor,
    when the record is still at `expected_version`. ChangeRefused unless the record takes
    part in annual renewals or monthly charges and its term runs; StaleVersion, RecordGone
    as `change`. A monthly payer who turns it off keeps paying until the commitment ends,
    then is on Basic. Returns the record."""
    if renewal_info(user) is None:
        raise ChangeRefused('auto-renew is turned on or off for a running paid subscription')
    return _write(user, expected_version, doctor_actor(user), AUTO_RENEW,
                  {'auto_renew': bool(on)})


def _bind(record, term_ends_on, order_id, outcome):
    """The `Renewal` row of the record's term, created or pointed at `order_id` (an
    abandoned order replaced) with `outcome`; one already naming the order is left as it
    is. ChangeRefused when the row names another order still open. Inside the caller's
    transaction."""
    now = timezone.now()
    renewal, created = Renewal.objects.select_for_update().get_or_create(
        record_id=getattr(record, 'pk', record), term_ends_on=term_ends_on,
        defaults={'order_id': order_id, 'outcome': outcome, 'created_at': now,
                  'updated_at': now})
    if not created and (renewal.order_id != order_id or order_id is None):
        current = _order(renewal.order_id)
        if current is not None and current.state in current.OPEN_STATES:
            # Never moved off an order the doctor can still pay (it would then be paid as
            # a purchase and refused): the caller's transaction is rolled back.
            raise ChangeRefused(f'the renewal order {current.pk} of this term is still open')
        renewal.order_id, renewal.outcome, renewal.updated_at = order_id, outcome, now
        renewal.save(update_fields=['order_id', 'outcome', 'updated_at'])
    return renewal


def _set_outcome(renewal_pk, outcome):
    """Record what the renewal came to (a paid one stays paid). Returns the row."""
    with transaction.atomic():
        renewal = Renewal.objects.select_for_update().get(pk=renewal_pk)
        if renewal.outcome != RENEWAL_PAID and renewal.outcome != outcome:
            renewal.outcome, renewal.updated_at = outcome, timezone.now()
            renewal.save(update_fields=['outcome', 'updated_at'])
        return renewal


def _make_order(marker_var, marker, create, bind):
    """The order a system flow makes (renewal, month, mid-term upgrade): `create()` and
    `bind(order)` in one transaction, with `marker` set on `marker_var` meanwhile so that
    the order's `created` hook knows what it is (`_renewal_of_order`, `_month_of_order`,
    `_upgrade_of_order`). Inside the caller's transaction. Returns (order, what `bind`
    gave)."""
    token = marker_var.set(marker)
    try:
        with transaction.atomic():
            order = create()
            bound = bind(order)
    finally:
        marker_var.reset(token)
    return order, bound


def _create_renewal_order(user, record, row, *, actor, voucher=None):
    """The renewal order of the record's term (a year upfront of `row`), with its `Renewal`
    row; the card saved whenever a gateway of the doctor can (as a purchase). Inside the
    caller's transaction; `pricing.OrderRefused` and `payments.service` refusals pass
    through, creating nothing."""
    from payments import service as payments

    order, _renewal = _make_order(
        _RENEWING, (record.pk, record.ends_on),
        lambda: payments.create_subscription_order(
            user, row, UPFRONT, actor=actor, voucher=voucher,
            save_card=monthly_possible(user)),
        lambda made: _bind(record, record.ends_on, made.pk, PENDING))
    return order


def _renewal_of_order(order):
    """The `Renewal` row of the renewal order `order` (locked), or None for a purchase."""
    renewal = Renewal.objects.select_for_update().filter(order_id=order.pk).first()
    if renewal is not None:
        return renewal
    pending = _RENEWING.get()
    if pending is None:
        return None
    record_pk, term_ends_on = pending
    record = DoctorSubscription.objects.filter(pk=record_pk).first()
    if record is None or record.doctor_id != order.user_id:
        return None
    return _bind(record, term_ends_on, order.pk, PENDING)


def _warn(subject, what):
    """A Sentry warning naming a record or an order by its UUID only (AD-23)."""
    import sentry_sdk
    message = f'subscription renewal {what}: {subject}'
    logger.warning(message)
    with sentry_sdk.new_scope() as scope:
        scope.set_tag('subscriptions.renewal', what)
        sentry_sdk.capture_message(message, level='warning')


def _auto_renew_before_drop(record, term_ends_on):
    """The auto-renew the record had when `drop_unrenewed` ended the term `term_ends_on`
    (False when it was not that drop)."""
    change = (SubscriptionChange.objects.filter(record=record, reason=RENEWAL_UNPAID)
              .order_by('-version').first())
    before = change.before if change is not None else {}
    return bool(before.get('ends_on') == term_ends_on.isoformat()
                and before.get('auto_renew'))


def _refund_later(order):
    """Queue, after the outermost transaction commits, the full refund of the paid renewal
    `order` that `_renew` refused (`tasks.refund_renewal`): it never runs inside the
    payment's transaction (`payments.refunds.refund` refuses `atomic`)."""
    from .tasks import refund_renewal
    enqueue_on_commit(refund_renewal, str(order.pk))


def _refuse_renewal(order, what):
    """`_renew` refused the paid renewal `order`: Sentry hears of it (by order UUID), the
    record is left as it is, and the payment is refunded after commit. Returns None."""
    _report(order.pk, what)
    _refund_later(order)
    return None


def _renew(order, renewal):
    """`activate` of a renewal order (the `paid` receiver, inside its transaction): the
    record runs another term from the renewed term's `ends_on + 1 day` (see the module
    docstring). Never raises for a record that cannot take it: Sentry hears of it and the
    payment is refunded in full after commit (`_refuse_renewal`, user decision 2026-12-01).
    Returns the record when it changed it now, else None."""
    if renewal.outcome != RENEWAL_PAID:
        renewal.outcome, renewal.updated_at = RENEWAL_PAID, timezone.now()
        renewal.save(update_fields=['outcome', 'updated_at'])
    line = order.lines.order_by('position').first()
    row = resolver.subscription_by_id(line.subscription_id) if line is not None else None
    if row is None or row.tier == BASIC or row.manual or line.period != UPFRONT:
        return _refuse_renewal(order, 'renewal not a paid standard subscription')
    record = (DoctorSubscription.objects.select_for_update().select_related('doctor')
              .filter(pk=renewal.record_id).first())
    user = record.doctor if record is not None else None
    if user is None or not is_client(user) or user.pk != order.user_id:
        return _refuse_renewal(order, 'renewal not a doctor')
    day = resolver.today()
    term = renewal.term_ends_on
    started_on, ends_on = term_of(term + timedelta(days=1))
    fields = {'tier': row.tier, 'subscription_id': row.pk, 'billing_period': UPFRONT,
              'started_on': started_on, 'ends_on': ends_on}
    counts = _counts(record, day)
    # Epic-subscriptions 8.9: renewed at the lower level the doctor chose (`renews_as`).
    downgraded = bool(record.renews_as) and record.renews_as == row.tier != record.tier
    if (not record.manual and counts and (record.tier == row.tier or downgraded)
            and record.billing_period == UPFRONT and record.ends_on == term):
        # The term it renews: extended, auto-renew and status kept.
        if downgraded and started_on > day:
            # Paid before the new term starts (on `ends_on`, or by "Renew now"): the current
            # term stays Premium to its end; `switch_renewed_terms` moves the record to the
            # new term's level on its first day (`_pending_switch`).
            del fields['tier'], fields['subscription_id']
        elif downgraded:
            fields['renews_as'] = ''
    elif not (record.manual and counts) and (record.tier == BASIC or not counts):
        # Dropped to Basic (or ended) since: a late payment restores the level.
        fields.update(status=DoctorSubscription.ACTIVE, manual=False,
                      auto_renew=_auto_renew_before_drop(record, term))
    else:
        return _refuse_renewal(order, 'renewal record cannot take it')
    # The doctor for "Renew now" (they made the order), else the system.
    made_by = (order.changes.filter(event='created').values_list('actor_type', flat=True)
               .first())
    actor = doctor_actor(user) if made_by == DOCTOR else SYSTEM_ACTOR
    try:
        record = _write(user, record.version, actor, RENEWAL, fields, order_id=order.pk)
    except (ChangeRefused, ManualLocked, RecordGone, StaleVersion) as refused:
        return _refuse_renewal(order, f'renewal refused ({type(refused).__name__})')
    # Epic-subscriptions 8.14: the new term holds the order's row (8.9: the Advanced row of a
    # downgrade, also when the record keeps Premium until the new term starts).
    _hold_terms(record, row, started_on, ends_on)
    try:
        with transaction.atomic():
            included.grant_term(
                doctor_uid=user.uid, order_id=order.pk,
                count=resolver.included_cases(row, included.DEFAULT_CATEGORY),
                accrual=UPFRONT, starts_on=started_on, ends_on=ends_on)
    except Exception as failure:  # noqa: BLE001
        logger.error('order %s: the included cases could not be granted: %s', order.pk,
                     type(failure).__name__, exc_info=True)
        _report(order.pk, 'included cases not granted')
    from .tasks import send_renewal_receipt
    enqueue_on_commit(send_renewal_receipt, str(order.pk))
    return record


def renew_now(user, voucher_code=''):
    """Renew the doctor's annual subscription by hand ("Renew now", the last 30 days of the
    term): the doctor's open subscription order when there is one, else a new order of the
    held row for a year upfront with the optional subscription voucher, made under a lock
    on the doctor's row, with its `Renewal` row. Paid, it adds the next term (`_renew`) and
    the job charges nothing for it. `pricing.OrderRefused` (`subscription_not_offered`)
    outside the last 30 days or for a record that does not take part, and whatever the
    voucher or the pricing refuses; `payments.service` refusals pass through."""
    from payments import service as payments

    from . import vouchers
    voucher = vouchers.voucher_for_code(voucher_code) if voucher_code else None
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=user.pk)
        pending = open_purchase(user)
        if pending is not None:
            return pending
        info = renewal_info(user)
        if info is None or not info.can_renew_now:
            raise pricing.OrderRefused(pricing.SUBSCRIPTION_NOT_OFFERED,
                                       'this doctor cannot renew now')
        record = DoctorSubscription.objects.select_for_update().get(doctor_id=user.pk)
        row = _renewal_row(record)  # 8.9: at the level chosen for the next term
        if row is None:
            raise pricing.OrderRefused(pricing.SUBSCRIPTION_NOT_OFFERED,
                                       'this doctor cannot renew now')
        return _create_renewal_order(user, record, row,
                                     actor=payments.doctor_actor(user), voucher=voucher)


def due_reminders(day=None):
    """Queue the renewal reminder of every annual record with auto-renew on whose term ends
    within 30 days of `day` (today when None), and of every monthly one (8.7) whose renewal
    (the first month after the term, `ends_on + 1 day`) is charged within 30 days, once per
    record and term (`run_once`, period `ends_on`; the task checks again). None for a held
    row no longer sold. Returns how many were queued."""
    from .tasks import send_renewal_reminder
    day = day or resolver.today()
    queued = 0
    annual = list(_annual_records().filter(
        auto_renew=True, ends_on__gt=day, ends_on__lte=day + RENEWAL_NOTICE))
    monthly = list(_monthly_records().filter(
        auto_renew=True, ends_on__gte=day, ends_on__lt=day + RENEWAL_NOTICE))
    for record in sorted(annual + monthly, key=lambda found: (found.ends_on, found.pk)):
        ends_on = record.ends_on.isoformat()
        if effect_done(REMINDER_EFFECT, record.pk, period=ends_on):
            continue
        if _renewal_row(record) is None:
            continue  # not renewable: the doctor is told on `ends_on` (NOT_SOLD)
        enqueue_on_commit(send_renewal_reminder, str(record.pk), ends_on)
        queued += 1
    return queued


def _queue_link(record_pk, term_ends_on):
    from .tasks import send_renewal_link
    enqueue_on_commit(send_renewal_link, str(record_pk), term_ends_on.isoformat())


def _prepare(record_pk, day):
    """Under the doctor's lock, then the record's (as `renew_now`): the (renewal, order) to
    charge for the record's term ending on or before `day` (the doctor's open subscription
    order only when it is this term's renewal order; another open one skips the record this
    run); NOT_SOLD when no order could be made now (the row says so, Sentry
    and the doctor hear of it); None when there is nothing to do (not due any more, or done
    by an earlier run)."""
    from payments import service as payments
    from payments.models import Order

    doctor_pk = (DoctorSubscription.objects.filter(pk=record_pk)
                 .values_list('doctor_id', flat=True).first())
    if doctor_pk is None:
        return None
    with transaction.atomic():
        get_user_model().objects.select_for_update().filter(pk=doctor_pk).first()
        record = (DoctorSubscription.objects.select_for_update().select_related('doctor')
                  .filter(pk=record_pk).first())
        if not (_annual(record) and record.auto_renew and record.ends_on <= day
                and is_client(record.doctor)):
            return None
        renewal = (Renewal.objects.select_for_update()
                   .filter(record=record, term_ends_on=record.ends_on).first())
        order = _order(renewal.order_id) if renewal is not None else None
        if renewal is not None and renewal.outcome != PENDING:
            return None  # charged, declined, unknown or not sold by an earlier run
        if order is not None and order.state == Order.PAID:
            return None
        user = record.doctor
        pending = open_purchase(user)
        if pending is not None:
            if renewal is not None and renewal.order_id == pending.pk:
                return renewal, pending  # made by an earlier run (or by hand): charged now
            return None  # another open order of the doctor: the next run looks again
        row = _renewal_row(record)  # 8.9: at the level chosen for the next term
        try:
            if row is None:
                raise pricing.OrderRefused(pricing.SUBSCRIPTION_NOT_OFFERED,
                                           'the held subscription is no longer sold')
            order = _create_renewal_order(user, record, row, actor=payments.SYSTEM_ACTOR)
        except (pricing.OrderRefused, payments.NoPaymentMethod) as refused:
            _bind(record, record.ends_on, None, NOT_SOLD)
            reason = getattr(refused, 'reason', '') or type(refused).__name__
            _warn(f'record {record.pk}', f'not sold ({reason})')
            _queue_link(record.pk, record.ends_on)
            return NOT_SOLD
        renewal = Renewal.objects.get(record=record, term_ends_on=record.ends_on)
        return renewal, order


def _charge(renewal, order):
    """Charge the doctor's saved card for the renewal order, outside any transaction; the
    outcome on the `Renewal` row; a payment link queued when there is no card or it is
    declined. Returns the outcome."""
    from payments import gateways as payment_gateways
    from payments import repeat
    from payments import service as payments

    try:
        result = repeat.charge_saved_card(order.pk, renewal.term_ends_on.isoformat(),
                                          actor=payments.SYSTEM_ACTOR)
        outcome = {repeat.PAID: RENEWAL_PAID, repeat.DECLINED: DECLINED,
                   repeat.UNKNOWN: UNKNOWN}.get(result.outcome)
    except (repeat.NoSavedCard, payment_gateways.UnsupportedOperation):
        outcome = NO_CARD
    except payments.OrderError as refused:  # no usable entity, an attempt open, ...
        _warn(f'order {order.pk}', f'charge refused ({type(refused).__name__})')
        outcome = DECLINED
    if outcome is None:  # not payable: paid meanwhile, or ended (the next run makes another)
        paid = _order(order.pk)
        outcome = RENEWAL_PAID if paid is not None and paid.paid_at is not None else PENDING
    with transaction.atomic():
        renewal = _set_outcome(renewal.pk, outcome)
        if renewal.outcome in LINK_OUTCOMES:
            _queue_link(renewal.record_id, renewal.term_ends_on)
    return renewal.outcome


def renew_due(day=None):
    """Renew every annual record with auto-renew on whose term ends on or before `day`
    (today when None): the order and its charge (see the module docstring), each record on
    its own, a failure logged by record UUID and skipped. Returns {outcome: count} of the
    records handled now (a rerun handles none)."""
    day = day or resolver.today()
    counts = {}
    for pk in list(_annual_records().filter(auto_renew=True, ends_on__lte=day)
                   .order_by('ends_on', 'pk').values_list('pk', flat=True)):
        try:
            found = _prepare(pk, day)
            if found is None:
                continue
            outcome = found if found == NOT_SOLD else _charge(*found)
        except Exception as failure:  # noqa: BLE001 - one record never stops the run
            logger.error('subscription renewal failed: record %s (%s)', pk,
                         type(failure).__name__, exc_info=True)
            continue
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


def drop_unrenewed(day=None):
    """Drop to Basic every annual record whose term ended before `day` (today when None)
    without a paid renewal: auto-renew off, declined or unpaid, not sold. Left alone while
    the renewal order's charge needs staff attention (staff decide), and on the day its
    renewal order was made (a missed run caught up: dropped by the next run if unpaid). By the system, reason
    `renewal_unpaid`; each record in its own transaction, a failure logged by record UUID.
    Epic-subscriptions 8.10: a manual record whose `ends_on` has passed is dropped the same day
    (`_drop_manual_ended`, reason `manual_expired`, the "subscription ended" email).
    Returns how many were dropped."""
    from payments import service as payments
    from payments.models import Order

    day = day or resolver.today()
    dropped = 0
    for pk in list(_annual_records().filter(ends_on__lt=day).order_by('ends_on', 'pk')
                   .values_list('pk', flat=True)):
        try:
            with transaction.atomic():
                record = (DoctorSubscription.objects.select_for_update()
                          .select_related('doctor').filter(pk=pk).first())
                if not (_annual(record) and record.ends_on < day):
                    continue
                renewal = Renewal.objects.filter(record=record,
                                                 term_ends_on=record.ends_on).first()
                order = _order(renewal.order_id) if renewal is not None else None
                if order is not None and order.state == Order.PAID:
                    _warn(f'order {order.pk}', 'paid but not applied')
                    continue
                if order is not None and payments.needs_attention(order):
                    continue  # the charge's outcome is unknown: staff decide
                if order is not None and resolver.today(order.created_at) == day:
                    continue  # made today (a missed run caught up): a day to pay it
                cancelled, term_ends_on = not record.auto_renew, record.ends_on
                _drop(record, day)
                if cancelled:  # 8.9: auto-renew off, the doctor told it has ended
                    _queue_ended(record.pk, term_ends_on)
                dropped += 1
        except Exception as failure:  # noqa: BLE001 - one record never stops the run
            logger.error('subscription renewal drop failed: record %s (%s)', pk,
                         type(failure).__name__, exc_info=True)
    for pk in list(_monthly_records().filter(ends_on__lt=day).order_by('ends_on', 'pk')
                   .values_list('pk', flat=True)):
        try:
            with transaction.atomic():
                if _drop_monthly(pk, day):
                    dropped += 1
        except Exception as failure:  # noqa: BLE001 - one record never stops the run
            logger.error('subscription renewal drop failed: record %s (%s)', pk,
                         type(failure).__name__, exc_info=True)
    return dropped + _drop_manual_ended(day)


def _drop_monthly(record_pk, day):
    """Drop to Basic the monthly record `record_pk` whose term ended before `day` with
    auto-renew off (8.7), or whose level is no longer sold and whose renewal month was never
    attempted (not renewed). A level no longer sold gets the "subscription has ended" email
    after commit, whatever auto-renew is. Otherwise it is never dropped here: the monthly step
    charges the renewal month (a record skipped today is charged by the next run) and drops
    it when its retries are over. Left alone too while a charge of the record needs staff
    attention, and when its order is paid but not applied (a Sentry warning). Inside the
    caller's transaction. Returns True when dropped."""
    from payments import service as payments
    from payments.models import Order

    record = (DoctorSubscription.objects.select_for_update().select_related('doctor')
              .filter(pk=record_pk).first())
    if not (_monthly(record) and record.ends_on < day):
        return False
    charges = list(MonthlyCharge.objects.filter(record=record,
                                                due_on__gt=record.started_on))
    for charge in charges:
        order = _order(charge.order_id)
        if order is None:
            continue
        if order.state == Order.PAID and charge.outcome != MONTH_CHARGE_PAID:
            _warn(f'order {order.pk}', 'paid but not applied')
            return False
        if payments.needs_attention(order):
            return False  # the charge's outcome is unknown: staff decide
    renewing = next((charge for charge in charges
                     if charge.due_on == record.ends_on + timedelta(days=1)), None)
    if _renews(record, renewing):
        return False  # charged and retried by the monthly step; Basic when the grace is over
    ended = _sold_row(record) is None  # the level is no longer sold: "has ended" email
    # Epic-subscriptions 8.9: auto-renew off (or the level chosen for the next term not sold):
    # the "subscription ended" email.
    cancelled = not record.auto_renew or _renewal_row(record) is None
    term_ends_on = record.ends_on
    _drop(record, day)
    if ended:
        from .tasks import send_month_ended
        enqueue_on_commit(send_month_ended, str(record.pk), term_ends_on.isoformat())
    elif cancelled:
        _queue_ended(record.pk, term_ends_on)
    return True


def _queue_ended(record_pk, term_ends_on):
    """Queue the "subscription ended" email of a term dropped to Basic after automatic
    renewal was turned off (epic-subscriptions 8.9), after commit."""
    from .tasks import send_subscription_ended
    enqueue_on_commit(send_subscription_ended, str(record_pk), term_ends_on.isoformat())


def _drop(record, day):
    """The record on Basic from `day` (a term not renewed or not paid): by the system, reason
    `renewal_unpaid`."""
    return _write(record.doctor, record.version, SYSTEM_ACTOR, RENEWAL_UNPAID, {
        'tier': BASIC, 'subscription_id': None, 'manual': False, 'auto_renew': False,
        'status': DoctorSubscription.ACTIVE, 'billing_period': '', 'started_on': day,
        'ends_on': None})


@dataclass(frozen=True)
class RenewalNotice:
    """What a renewal email says: the doctor (`user`), the `tier` and held catalogue row
    (`subscription`, None when gone), the term's `ends_on`, the row's upfront `price` today
    (None without one), the saved card's `card_last4` ('' for a payment link),
    `auto_renew`, the renewal `order` (None before the renewal day or when none could be
    made) and the `outcome` of the `Renewal` row ('' without one). For a monthly record's
    reminder (8.7): `monthly` True, `price` the row's monthly price, and `renews_on` the
    renewal's charge day (`ends_on + 1 day`; an annual term's is `ends_on`). For the reminder of
    a record renewing at a lower level (8.9): `next_tier` and its catalogue row
    (`next_subscription`), whose price `price` is ('' and None otherwise)."""
    user: object
    tier: str
    subscription: object
    ends_on: date
    price: object
    card_last4: str
    auto_renew: bool
    order: object
    outcome: str
    monthly: bool = False
    renews_on: date | None = None
    next_tier: str = ''
    next_subscription: object = None


def renewal_notice(record_id, term_ends_on, *, reminder=False):
    """The `RenewalNotice` of the record `record_id`'s term ending `term_ends_on`, or None
    when no email is due: for the reminder (`reminder`), the record must still take part,
    with auto-renew on, that end date and its held row still sold; for the payment link, the term's `Renewal` row
    must have been declined, found no card or not sold, and its order not be paid. Reads
    only."""
    from payments.models import Order

    record = (DoctorSubscription.objects.select_related('doctor')
              .filter(pk=record_id).first())
    if record is None or not is_client(record.doctor):
        return None
    renewal = Renewal.objects.filter(record=record, term_ends_on=term_ends_on).first()
    order = _order(renewal.order_id) if renewal is not None else None
    if reminder:
        next_row = (_renewal_row(record) if (_annual(record) or _monthly(record))
                    else None)
        if not (next_row is not None and record.auto_renew
                and record.ends_on == term_ends_on):
            return None
        # Epic-subscriptions 8.9: the price is the next term's row's (Advanced when the doctor
        # chose it, then named as the next level).
        monthly = _monthly(record)
        downgrade = next_row.tier != record.tier
        return RenewalNotice(
            user=record.doctor, tier=record.tier,
            subscription=_current_row(record),
            ends_on=term_ends_on,
            price=next_row.monthly_price if monthly else next_row.upfront_price,
            card_last4=_card_last4(record.doctor), auto_renew=True, order=order,
            outcome=renewal.outcome if renewal is not None else '', monthly=monthly,
            renews_on=term_ends_on + timedelta(days=1) if monthly else term_ends_on,
            next_tier=next_row.tier if downgrade else '',
            next_subscription=next_row if downgrade else None)
    elif (renewal is None or renewal.outcome not in LINK_OUTCOMES
          or (order is not None and order.state == Order.PAID)):
        return None
    tier = record.tier if record.tier in PAID_TIERS else None
    line = order.lines.order_by('position').first() if order is not None else None
    row_id = line.subscription_id if line is not None else (
        record.subscription_id if tier else None)
    row = resolver.subscription_by_id(row_id) if row_id else None
    # Epic-subscriptions 8.14: a row gone from the catalogue is named by its held copy (no
    # price: it is never renewed).
    named = subscription_named(row_id, record) if row_id else None
    if named is not None:
        tier = named.tier
    if tier is None:
        changes = (SubscriptionChange.objects.filter(record=record, reason=RENEWAL_UNPAID)
                   .order_by('-version').values_list('before', flat=True))
        tier = next((before.get('tier') for before in changes
                     if before.get('ends_on') == term_ends_on.isoformat()), None)
    return RenewalNotice(
        user=record.doctor, tier=tier or BASIC, subscription=named, ends_on=term_ends_on,
        price=row.upfront_price if row is not None else None,
        card_last4=_card_last4(record.doctor), auto_renew=record.auto_renew, order=order,
        outcome=renewal.outcome if renewal is not None else '', renews_on=term_ends_on)


# --- Monthly charges (epic-subscriptions 8.7) -------------------------------------------------

MONTH_PENDING, MONTH_CHARGE_PAID, MONTH_DECLINED, MONTH_UNKNOWN = (
    MonthlyCharge.PENDING, MonthlyCharge.PAID, MonthlyCharge.DECLINED, MonthlyCharge.UNKNOWN)
# What `charge_months_due` counts besides the charge outcomes: the grace over, Basic.
MONTH_DROPPED = 'dropped'
# A declined month is retried this many days after its due date; the last one declined
# drops the record to Basic that day.
RETRY_DAYS = (1, 3, 7)
# The `run_once` effects of the monthly emails: a failed attempt (record: the charge, period:
# its due date and attempt) and a month's receipt (record: the order).
MONTH_FAILED_EFFECT = 'subscription_month_failed'
MONTH_RECEIPT_EFFECT = 'subscription_month_receipt'
# The "subscription has ended" email of a commitment not renewed (level no longer sold).
MONTH_ENDED_EFFECT = 'subscription_month_ended'
# Epic-subscriptions 8.9: the "subscription ended" email of a term dropped to Basic after
# automatic renewal was turned off (annual or monthly; period: the term's `ends_on`).
SUBSCRIPTION_ENDED_EFFECT = 'subscription_ended'
# Epic-subscriptions 8.10: the assignment email of a manual subscription (record, version).
MANUAL_ASSIGNED_EFFECT = 'subscription_manual_assigned'

# (record pk, due_on) of the month order being created now: its `paid` hook may fire inside
# the creation (a 0.00 order), before its `MonthlyCharge` row names it.
_CHARGING_MONTH = contextvars.ContextVar('subscriptions_charging_month', default=None)


def _monthly(record):
    """Whether the record takes part in monthly charges: a standard (not manual), monthly,
    active or past due paid-tier record with an end date."""
    return (record is not None and not record.manual and record.tier in PAID_TIERS
            and record.billing_period == MONTHLY and record.ends_on is not None
            and record.status in (DoctorSubscription.ACTIVE, DoctorSubscription.PAST_DUE))


def _monthly_records():
    return DoctorSubscription.objects.filter(
        manual=False, tier__in=PAID_TIERS, billing_period=MONTHLY,
        status__in=(DoctorSubscription.ACTIVE, DoctorSubscription.PAST_DUE),
        ends_on__isnull=False)


def _due_dates(record):
    """[(due_on, renews)] of the record's term after its first month (the purchase or
    renewal order itself): month n is due `started_on + n months` (relativedelta clamps the
    29th-31st to the month's last day) while within the term; then the first month after the
    term, `ends_on + 1 day`, which renews the commitment (`renews` True)."""
    dates = []
    for months in range(1, 12):
        due_on = record.started_on + relativedelta(months=months)
        if due_on > record.ends_on:
            break
        dates.append((due_on, False))
    dates.append((record.ends_on + timedelta(days=1), True))
    return dates


def _term_charges(record):
    """{due_on: MonthlyCharge} of the record's current term (its renewal month included)."""
    return {charge.due_on: charge for charge in MonthlyCharge.objects.filter(
        record=record, due_on__gt=record.started_on,
        due_on__lte=record.ends_on + timedelta(days=1))}


def _month_due(record, day):
    """(due_on, renews, charge or None) of the month to charge now on `day`: the first month
    of the term due by `day` that is not paid, when it has no charge yet, an order not yet
    charged, a retry due, or an unknown outcome staff settled unpaid; None when nothing is
    to be charged now (all paid, a retry not due yet, staff deciding, the renewal month with
    auto-renew off). Reads only."""
    from payments import service as payments
    from payments.models import Order

    charges = _term_charges(record)
    for due_on, renews in _due_dates(record):
        charge = charges.get(due_on)
        if due_on > day or (renews and not _renews(record, charge)):
            return None
        if charge is None or charge.outcome == MONTH_PENDING:
            return due_on, renews, charge
        if charge.outcome == MONTH_CHARGE_PAID:
            continue
        if charge.outcome == MONTH_DECLINED:
            if charge.next_try_on is not None and charge.next_try_on <= day:
                return due_on, renews, charge
            return None
        order = _order(charge.order_id)  # unknown
        if order is None or order.state == Order.PAID or payments.needs_attention(order):
            return None
        return due_on, renews, charge  # staff settled it unpaid: charged again
    return None


def _next_charge_on(record, day):
    """The day the monthly record's card is charged next, from `day`: the first unpaid month
    of the term (a past one: its next retry, or `day` when not charged yet); None when nothing
    more is charged in the term (auto-renew off and every month paid) or staff decide."""
    charges = _term_charges(record)
    for due_on, renews in _due_dates(record):
        charge = charges.get(due_on)
        if renews and not _renews(record, charge):
            return None
        outcome = charge.outcome if charge is not None else MONTH_PENDING
        if outcome == MONTH_CHARGE_PAID:
            continue
        if outcome == MONTH_DECLINED:
            return charge.next_try_on
        if outcome == MONTH_UNKNOWN:
            return None
        return max(due_on, day)
    return None


def _renews(record, charge=None):
    """Whether the monthly record's commitment renews after its term: auto-renew on and the
    held row still sold (a level no longer sold is never renewed, user decision
    2026-11-29), or its renewal month already attempted (`charge`, its `MonthlyCharge` row):
    that month carries on as any month whatever the sale state since."""
    return record.auto_renew and (charge is not None or _renewal_row(record) is not None)


def _renewal_month_open(record):
    """Whether the monthly record's renewal month (`ends_on + 1 day`) is still to be charged
    or retried: auto-renew on and its charge none yet, pending, or declined with a retry
    ahead."""
    charge = _term_charges(record).get(record.ends_on + timedelta(days=1))
    if not _renews(record, charge):
        return False
    return (charge is None or charge.outcome == MONTH_PENDING
            or (charge.outcome == MONTH_DECLINED and charge.next_try_on is not None))


def _failed_charge(record):
    """The first declined month of the record's term, or None."""
    return next((charge for _due, charge in sorted(_term_charges(record).items())
                 if charge.outcome == MONTH_DECLINED), None)


def paid_months(doctor_uid, starts_on, ends_on):
    """How many months after the first one the doctor `doctor_uid` paid in the term
    `starts_on`-`ends_on` (their paid `MonthlyCharge` rows due within it; the first month is
    the term's own order): `subscriptions.included` earns a monthly grant's cases by them.
    Reads only."""
    return MonthlyCharge.objects.filter(
        record__doctor__uid=doctor_uid, outcome=MONTH_CHARGE_PAID, due_on__gt=starts_on,
        due_on__lte=ends_on).count()


def _bind_month(record, due_on, order_id):
    """The `MonthlyCharge` row of the record's month `due_on`, created or pointed at
    `order_id` (a fresh order: the previous one no longer payable; None when none could be
    made); a row already naming the order is left as it is. ChangeRefused when the row names
    another order still open. Inside the caller's transaction."""
    now = timezone.now()
    charge, created = MonthlyCharge.objects.select_for_update().get_or_create(
        record_id=getattr(record, 'pk', record), due_on=due_on,
        defaults={'order_id': order_id, 'outcome': MONTH_PENDING, 'created_at': now,
                  'updated_at': now})
    if not created and charge.order_id != order_id:
        current = _order(charge.order_id)
        if current is not None and current.state in current.OPEN_STATES:
            raise ChangeRefused(f'the order {current.pk} of this month is still open')
        charge.order_id, charge.updated_at = order_id, now
        if charge.outcome != MONTH_CHARGE_PAID:
            charge.outcome = MONTH_PENDING
        charge.save(update_fields=['order_id', 'outcome', 'updated_at'])
    return charge


def _month_of_order(order):
    """The `MonthlyCharge` row of the month order `order`, or None for any other order."""
    charge = MonthlyCharge.objects.filter(order_id=order.pk).first()
    if charge is not None:
        return charge
    pending = _CHARGING_MONTH.get()
    if pending is None:
        return None
    record_pk, due_on = pending
    record = DoctorSubscription.objects.filter(pk=record_pk).first()
    if record is None or record.doctor_id != order.user_id:
        return None
    return _bind_month(record, due_on, order.pk)


def _held_fee(record):
    """The monthly fee held for the record's running commitment (user decision 2026-11-29):
    the list amount (before any voucher) of the first order line of the order that started
    the term (its purchase or renewal), as `Money`, or, after a mid-term upgrade (8.8), the
    upgrade's Premium fee; None when that order is not a monthly
    one of the row the record holds now (a record moved by hand, a staff change of level): the
    month is then priced at the catalogue's price."""
    from mytp_core.money import Money

    # Epic-subscriptions 8.8: after a mid-term upgrade, Premium's monthly price of the
    # upgrade day for the rest of the commitment.
    upgraded = _monthly_upgrade(record)
    if upgraded is not None:
        return Money(upgraded.amount, upgraded.currency)
    order = _order(_purchase_of(record, record.started_on))
    line = order.lines.order_by('position').first() if order is not None else None
    if (line is None or line.period != MONTHLY
            or line.subscription_id != record.subscription_id):
        return None  # not a monthly order of the row held now (a staff change since)
    return Money(line.list_amount, order.currency)


def _create_month_order(user, record, row, due_on, held=None):
    """The order of the record's month `due_on` (a month of `row`: at the `held` fee of a
    running commitment, whatever the row's sale state, else at its catalogue price today;
    the system as the actor, the card saved), with its `MonthlyCharge` row. Inside the
    caller's transaction; `pricing.OrderRefused` and `payments.service` refusals pass
    through, creating nothing. Returns (charge, order)."""
    from payments import service as payments

    order, charge = _make_order(
        _CHARGING_MONTH, (record.pk, due_on),
        lambda: payments.create_subscription_order(
            user, row, MONTHLY, actor=payments.SYSTEM_ACTOR, save_card=True, held=held),
        lambda made: _bind_month(record, due_on, made.pk))
    return charge, order


def _prepare_month(record_pk, day):
    """Under the doctor's lock, then the record's (as `_prepare`): (charge, order) of the
    month to charge now (`_month_due`): its order when still payable, else a fresh one (a
    month of the commitment at its held fee, else at the catalogue's price, or at the row's own
    monthly price when it is no longer sold; the renewal month at the catalogue's price, or the
    row's own when no longer sold since its first attempt); the order None when none could be made (the row gone from the catalogue, no payment method: a
    Sentry warning, charged as declined: retried, then Basic). None when there is nothing to do or another
    open subscription order of the doctor (the next run looks again)."""
    from payments import service as payments
    from payments.models import Order

    doctor_pk = (DoctorSubscription.objects.filter(pk=record_pk)
                 .values_list('doctor_id', flat=True).first())
    if doctor_pk is None:
        return None
    with transaction.atomic():
        get_user_model().objects.select_for_update().filter(pk=doctor_pk).first()
        record = (DoctorSubscription.objects.select_for_update().select_related('doctor')
                  .filter(pk=record_pk).first())
        if not (_monthly(record) and is_client(record.doctor)):
            return None
        found = _month_due(record, day)
        if found is None:
            return None
        due_on, renews, charge = found
        order = _order(charge.order_id) if charge is not None else None
        if order is not None and order.state == Order.PAID:
            _warn(f'order {order.pk}', 'paid but not applied')
            return None
        if order is not None and order.state in Order.OPEN_STATES:
            return MonthlyCharge.objects.select_for_update().get(pk=charge.pk), order
        user = record.doctor
        if open_purchase(user) is not None:
            return None  # another open subscription order of the doctor: the next run
        # A month of the running commitment: the held row at the held fee, sold or not
        # (user decision 2026-11-29); without a held fee (the term's order not a monthly one
        # of this row), the catalogue's price, or the row's own monthly price when it is no
        # longer sold. The renewal month: the catalogue's price that day; a row no longer
        # sold is renewed only when its renewal month was attempted before (`_month_due`),
        # then at the row's own monthly price.
        row = resolver.subscription_by_id(record.subscription_id)
        held = None if renews else _held_fee(record)
        if not renews and not _matches(row, record):
            # Epic-subscriptions 8.14: the row gone or changed under the same id: the month
            # of the commitment is a month of the copy its term holds (never renewed).
            row = _terms_for(record) or row
        if renews and record.renews_as:
            # Epic-subscriptions 8.9: the next term at the level the doctor chose, at its
            # catalogue price that day; no longer sold since its first attempt, at that
            # attempt's row's own monthly price.
            row = _renewal_row(record)
            if row is None and order is not None:
                line = order.lines.order_by('position').first()
                row = resolver.subscription_by_id(line.subscription_id) if line else None
                held = row.monthly_price if row is not None else None
        elif held is None and row is not None and _sold_row(record) is None:
            held = row.monthly_price
        try:
            if row is None:
                raise pricing.OrderRefused(pricing.SUBSCRIPTION_NOT_OFFERED,
                                           'the held subscription is not in the catalogue')
            return _create_month_order(user, record, row, due_on, held)
        except (pricing.OrderRefused, payments.NoPaymentMethod) as refused:
            reason = getattr(refused, 'reason', '') or type(refused).__name__
            _warn(f'record {record.pk}', f'month order not made ({reason})')
            return _bind_month(record, due_on, None), None


def _charge_month(charge, order, day):
    """Charge the doctor's saved card for the month's order (period: its due date), outside
    any transaction; no order, no card or a refused charge counts as declined. Returns what
    `_after_charge` makes of it."""
    from payments import gateways as payment_gateways
    from payments import repeat
    from payments import service as payments

    outcome = MONTH_DECLINED
    if order is not None:
        try:
            result = repeat.charge_saved_card(order.pk, charge.due_on.isoformat(),
                                              actor=payments.SYSTEM_ACTOR)
            outcome = {repeat.PAID: MONTH_CHARGE_PAID, repeat.DECLINED: MONTH_DECLINED,
                       repeat.UNKNOWN: MONTH_UNKNOWN}.get(result.outcome)
        except (repeat.NoSavedCard, payment_gateways.UnsupportedOperation):
            outcome = MONTH_DECLINED
        except payments.OrderError as refused:  # no usable entity, an attempt open, ...
            _warn(f'order {order.pk}', f'charge refused ({type(refused).__name__})')
            outcome = MONTH_DECLINED
        if outcome is None:  # not payable: paid meanwhile, or ended (the next run: another)
            paid = _order(order.pk)
            outcome = (MONTH_CHARGE_PAID if paid is not None and paid.paid_at is not None
                       else MONTH_PENDING)
    return _after_charge(charge.pk, outcome, day)


def _after_charge(charge_pk, outcome, day):
    """Record what the month's charge came to, under the record's lock, then the row's. Paid:
    `activate` did it. Unknown: kept as it is (staff decide). Declined: one more attempt, the
    next retry (the first of days 1, 3 and 7 after the due date still ahead of `day`), the
    record `past_due`, and the failed-attempt email; no retry left: the record on Basic that
    day (`MONTH_DROPPED`). Returns the outcome."""
    with transaction.atomic():
        record_pk = (MonthlyCharge.objects.filter(pk=charge_pk)
                     .values_list('record_id', flat=True).first())
        record = (DoctorSubscription.objects.select_for_update().select_related('doctor')
                  .filter(pk=record_pk).first())
        charge = MonthlyCharge.objects.select_for_update().get(pk=charge_pk)
        if charge.outcome == MONTH_CHARGE_PAID:
            return MONTH_CHARGE_PAID
        if outcome in (MONTH_CHARGE_PAID, MONTH_PENDING):
            return outcome
        now = timezone.now()
        if outcome == MONTH_UNKNOWN:
            charge.outcome, charge.next_try_on, charge.updated_at = MONTH_UNKNOWN, None, now
            charge.save(update_fields=['outcome', 'next_try_on', 'updated_at'])
            return MONTH_UNKNOWN
        due_on = charge.due_on
        charge.attempts += 1
        charge.outcome, charge.updated_at = MONTH_DECLINED, now
        charge.next_try_on = next((due_on + timedelta(days=days) for days in RETRY_DAYS
                                   if due_on + timedelta(days=days) > day), None)
        charge.save(update_fields=['attempts', 'outcome', 'next_try_on', 'updated_at'])
        result = MONTH_DECLINED
        if (_monthly(record) and record.started_on < due_on
                <= record.ends_on + timedelta(days=1)):
            if charge.next_try_on is None:
                _drop(record, day)
                result = MONTH_DROPPED
            elif record.status != DoctorSubscription.PAST_DUE:
                try:
                    with transaction.atomic():
                        _write(record.doctor, record.version, SYSTEM_ACTOR, MONTH_UNPAID,
                               {'status': DoctorSubscription.PAST_DUE})
                except ChangeRefused as refused:  # its row gone from the catalogue
                    _warn(f'record {record.pk}', f'not past due ({type(refused).__name__})')
        _queue_month_failed(charge.pk, charge.attempts)
        return result


def _queue_month_failed(charge_pk, attempt):
    from .tasks import send_month_failed
    enqueue_on_commit(send_month_failed, str(charge_pk), attempt)


def charge_months_due(day=None):
    """Charge every monthly record's month due by `day` (today when None): the order and its
    charge, or a retry (see the module docstring); one month per record and run, each record
    on its own, a failure logged by record UUID and skipped. Returns {outcome: count} of the
    records handled now (a rerun handles none)."""
    day = day or resolver.today()
    counts = {}
    for pk in list(_monthly_records().order_by('started_on', 'pk')
                   .values_list('pk', flat=True)):
        try:
            found = _prepare_month(pk, day)
            if found is None:
                continue
            outcome = _charge_month(*found, day)
        except Exception as failure:  # noqa: BLE001 - one record never stops the run
            logger.error('subscription monthly charge failed: record %s (%s)', pk,
                         type(failure).__name__, exc_info=True)
            continue
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


def _dropped_term(record, due_on):
    """The record's business values (`before`) of the monthly term its last change dropped
    to Basic (`renewal_unpaid`), when `due_on` is a month of that term or the first one
    after it; else None."""
    if record is None or record.tier != BASIC or record.manual:
        return None
    last = record.changes.order_by('-version').first()
    if last is None or last.reason != RENEWAL_UNPAID:
        return None
    before = last.before or {}
    if before.get('billing_period') != MONTHLY or not before.get('ends_on'):
        return None
    started_on = date.fromisoformat(before['started_on'])
    ends_on = date.fromisoformat(before['ends_on'])
    if not started_on < due_on <= ends_on + timedelta(days=1):
        return None
    return before


def _month_paid(order, charge):
    """`activate` of a month order (the `paid` receiver, inside its transaction): the charge
    paid; a `past_due` record `active` again (reason `month_paid`); the first month after the
    term renews it for another 12 months from its due date (reason `renewal`, the new term's
    monthly grant); a record dropped to Basic since (the link paid late) gets the term back.
    The monthly receipt after commit. Never raises for a record that cannot take it: the
    payment is kept and Sentry hears of it. Returns the record when it changed it now, else
    None."""
    record = (DoctorSubscription.objects.select_for_update().select_related('doctor')
              .filter(pk=charge.record_id).first())
    charge = MonthlyCharge.objects.select_for_update().get(pk=charge.pk)
    if charge.outcome == MONTH_CHARGE_PAID:
        return None  # an earlier `paid`
    charge.outcome, charge.next_try_on, charge.updated_at = (MONTH_CHARGE_PAID, None,
                                                             timezone.now())
    charge.save(update_fields=['outcome', 'next_try_on', 'updated_at'])
    user = record.doctor if record is not None else None
    if user is None or not is_client(user) or user.pk != order.user_id:
        _report(order.pk, 'month not a doctor')
        return None
    line = order.lines.order_by('position').first()
    row = resolver.subscription_by_id(line.subscription_id) if line is not None else None
    due_on = charge.due_on
    copy = _month_copy(record, line.subscription_id, due_on) if line is not None else None
    if copy is not None and not (row is not None and row.tier == copy.tier
                                 and not row.manual):
        # Epic-subscriptions 8.14: a month of a commitment whose row is gone or changed: the
        # copy its term holds (as `held_month_row`; a renewal month is never one of a copy).
        row = copy
    if row is None or row.tier == BASIC or row.manual or line.period != MONTHLY:
        _report(order.pk, 'month not a paid standard subscription')
        return None
    fields = {}
    if _monthly(record) and record.started_on < due_on <= record.ends_on + timedelta(days=1):
        renews = due_on > record.ends_on
        if record.status != DoctorSubscription.ACTIVE:
            fields['status'] = DoctorSubscription.ACTIVE
    else:
        before = _dropped_term(record, due_on)
        if before is None:
            _report(order.pk, 'month record cannot take it')
            return None
        renews = due_on > date.fromisoformat(before['ends_on'])
        fields.update(
            tier=before['tier'], subscription_id=before['subscription_id'],
            billing_period=MONTHLY, started_on=date.fromisoformat(before['started_on']),
            ends_on=date.fromisoformat(before['ends_on']),
            auto_renew=bool(before.get('auto_renew')), status=DoctorSubscription.ACTIVE,
            manual=False, renews_as=before.get('renews_as') or '')
    # Epic-subscriptions 8.14: a held row is never renewed: the renewal month's row must still
    # be of the level the next term is bought at (the record's, or the one chosen: 8.9).
    held_tier = (fields.get('tier') or record.tier, fields.get('renews_as',
                                                                record.renews_as))
    if renews and (getattr(row, 'held_copy', False)
                   or row.tier != (held_tier[1] or held_tier[0])):
        _report(order.pk, 'month renewal of a subscription no longer sold as held')
        return None
    if renews:
        # The next term at the order's row (8.9: Advanced when the doctor chose it, the
        # choice then done).
        started_on, ends_on = term_of(due_on)
        fields.update(tier=row.tier, subscription_id=row.pk, billing_period=MONTHLY,
                      started_on=started_on, ends_on=ends_on,
                      status=DoctorSubscription.ACTIVE, renews_as='')
    if fields:
        try:
            record = _write(user, record.version, SYSTEM_ACTOR,
                            RENEWAL if renews else MONTH_PAID, fields, order_id=order.pk)
        except (ChangeRefused, ManualLocked, RecordGone, StaleVersion) as refused:
            _report(order.pk, f'month refused ({type(refused).__name__})')
            return None
    if renews:
        _hold_terms(record, row)  # epic-subscriptions 8.14: the new term's terms, held
        try:
            with transaction.atomic():
                included.grant_term(
                    doctor_uid=user.uid, order_id=order.pk,
                    count=resolver.included_cases(row, included.DEFAULT_CATEGORY),
                    accrual=MONTHLY, starts_on=started_on, ends_on=ends_on)
        except Exception as failure:  # noqa: BLE001
            logger.error('order %s: the included cases could not be granted: %s', order.pk,
                         type(failure).__name__, exc_info=True)
            _report(order.pk, 'included cases not granted')
    # 8.10: a month paid earns cases of a monthly grant: the admin site's block is sent again.
    included.announce_cases(user.uid)
    from .tasks import send_month_receipt
    enqueue_on_commit(send_month_receipt, str(order.pk))
    return record if fields else None


@dataclass(frozen=True)
class MonthNotice:
    """What a monthly email says: the doctor (`user`), the `tier` and its catalogue row
    (`subscription`, None when gone), the month's `due_on`, its open `order` (None when none
    can be paid: the email then says to contact us), for a failed attempt the `next_try_on`
    (None: the grace is over, `dropped` to Basic) and the `last_try_on`; for a receipt the
    `order` paid, whether it `renewed` the commitment, the term's `ends_on` and the
    `next_charge_on` (None when nothing more is charged in the term)."""
    user: object
    tier: str
    subscription: object
    due_on: date
    order: object
    next_try_on: date | None = None
    last_try_on: date | None = None
    dropped: bool = False
    renewed: bool = False
    ends_on: date | None = None
    next_charge_on: date | None = None


def _tier_of(record):
    """The paid tier the record holds, or the one its last drop to Basic ended."""
    if record.tier in PAID_TIERS:
        return record.tier
    last = record.changes.filter(reason=RENEWAL_UNPAID).order_by('-version').first()
    if last is None:
        return BASIC
    return (last.before or {}).get('tier') or BASIC


def month_notice(charge_id, attempt):
    """The `MonthNotice` of the failed attempt `attempt` of the month charge `charge_id`, or
    None when no email is due (paid since, another attempt made since, not a doctor). Reads
    only."""
    from payments.models import Order

    charge = (MonthlyCharge.objects.select_related('record__doctor')
              .filter(pk=charge_id).first())
    if (charge is None or charge.outcome != MONTH_DECLINED or charge.attempts != attempt
            or not is_client(charge.record.doctor)):
        return None
    order = _order(charge.order_id)
    if order is not None and order.state == Order.PAID:
        return None
    record = charge.record
    line = order.lines.order_by('position').first() if order is not None else None
    held_id = record.subscription_id or _dropped_row_id(record)
    row_id = line.subscription_id if line is not None else held_id
    row = subscription_named(row_id, record)
    return MonthNotice(
        user=record.doctor, tier=row.tier if row is not None else _tier_of(record),
        subscription=row, due_on=charge.due_on,
        order=order if order is not None and order.state in Order.OPEN_STATES else None,
        next_try_on=charge.next_try_on,
        last_try_on=charge.due_on + timedelta(days=RETRY_DAYS[-1]),
        dropped=charge.next_try_on is None)


def _dropped_row_id(record):
    """The catalogue row id the record's last drop to Basic ended, or None."""
    last = record.changes.filter(reason=RENEWAL_UNPAID).order_by('-version').first()
    return (last.before or {}).get('subscription_id') if last is not None else None


def month_receipt(order_id):
    """The `MonthNotice` of the paid month order `order_id` (its receipt), or None when it is
    not a paid month of a doctor. Reads only."""
    from payments.models import Order

    charge = (MonthlyCharge.objects.select_related('record__doctor')
              .filter(order_id=order_id, outcome=MONTH_CHARGE_PAID).first())
    order = _order(order_id)
    if (charge is None or order is None or order.state != Order.PAID
            or not is_client(charge.record.doctor)):
        return None
    record = charge.record
    line = order.lines.order_by('position').first()
    row = subscription_named(line.subscription_id, record) if line is not None else None
    renewed = SubscriptionChange.objects.filter(order_id=order.pk, reason=RENEWAL).exists()
    monthly = _monthly(record)
    return MonthNotice(
        user=record.doctor, tier=row.tier if row is not None else _tier_of(record),
        subscription=row, due_on=charge.due_on, order=order, renewed=renewed,
        ends_on=record.ends_on if monthly else None,
        next_charge_on=(_next_charge_on(record, max(resolver.today(), charge.due_on))
                        if monthly else None))


def month_ended_notice(record_id, term_ends_on):
    """The `MonthNotice` of the "subscription has ended" email of the record `record_id`
    whose monthly commitment ending `term_ends_on` was not renewed because its level is no
    longer sold (`due_on`: the first day on Basic, the drop's day), or None when its last change is not that
    drop. Reads only."""
    return _ended_notice(record_id, term_ends_on, monthly_only=True)


def ended_notice(record_id, term_ends_on):
    """The `MonthNotice` of the "subscription ended" email (epic-subscriptions 8.9) of the
    record `record_id` whose term ending `term_ends_on` (annual or monthly) was dropped to
    Basic after automatic renewal was turned off (`due_on`: the first day on Basic), or None
    when its last change is not that drop. Reads only."""
    return _ended_notice(record_id, term_ends_on, monthly_only=False)


def _ended_notice(record_id, term_ends_on, *, monthly_only):
    record = (DoctorSubscription.objects.select_related('doctor')
              .filter(pk=record_id).first())
    if record is None or not is_client(record.doctor):
        return None
    last = record.changes.order_by('-version').first()
    before = (last.before or {}) if last is not None else {}
    if last is None:
        return None
    if last.reason == MANUAL_EXPIRED:  # 8.10: a manual subscription reached its end date
        if monthly_only:
            return None
    elif (last.reason != RENEWAL_UNPAID
          or before.get('billing_period') not in ((MONTHLY,) if monthly_only
                                                  else (MONTHLY, UPFRONT))):
        return None
    if before.get('ends_on') != term_ends_on.isoformat():
        return None
    row_id = before.get('subscription_id')
    row = subscription_named(row_id, record)
    dropped_on = date.fromisoformat((last.after or {}).get('started_on')
                                    or (term_ends_on + timedelta(days=1)).isoformat())
    return MonthNotice(user=record.doctor, tier=before.get('tier') or BASIC,
                       subscription=row, due_on=dropped_on, order=None,
                       dropped=True, ends_on=term_ends_on)


def is_held_month(order_id):
    """Whether the order `order_id` is a month of a running monthly commitment (not its
    renewal month), so priced again at its held fee (`payments.service`, user decision
    2026-11-29). Reads only."""
    charge = (MonthlyCharge.objects.select_related('record')
              .filter(order_id=order_id).first())
    if charge is None:
        return False
    record = charge.record
    ends_on = record.ends_on if _monthly(record) else None
    if ends_on is None:
        before = _dropped_term(record, charge.due_on)
        ends_on = date.fromisoformat(before['ends_on']) if before is not None else None
    return ends_on is not None and charge.due_on <= ends_on


# --- Mid-term upgrade to Premium (epic-subscriptions 8.8) -------------------------------------

UPGRADE_PENDING, UPGRADE_APPLIED, UPGRADE_STALE, UPGRADE_EXPIRED = (
    Upgrade.PENDING, Upgrade.APPLIED, Upgrade.STALE, Upgrade.EXPIRED)
# The `run_once` effects of the upgrade emails: the annual receipt (record: the order) and the
# monthly confirmation (record: the `Upgrade` row).
UPGRADE_RECEIPT_EFFECT = 'subscription_upgrade_receipt'
UPGRADE_CONFIRMATION_EFFECT = 'subscription_upgrade_confirmation'
TERM_MONTHS = 12

# Why an upgrade is refused (`UpgradeRefused.reason`); the views word them.
UPGRADE_NOT_ELIGIBLE = 'not_eligible'  # Basic, Premium, manual, not active, no paid term
UPGRADE_NOT_SOLD = 'premium_not_sold'  # the group does not sell Premium now
UPGRADE_PAST_DUE = 'past_due'  # a monthly payment is overdue
UPGRADE_RENEWAL_PENDING = 'renewal_pending'  # an annual renewal or renewal month unpaid
UPGRADE_MONTH_PENDING = 'month_pending'  # this month's charge not paid yet
UPGRADE_NO_MONTHS_LEFT = 'no_months_left'  # nothing left of the term (`on`: the renewal)
UPGRADE_VOUCHER = 'voucher'  # no vouchers on upgrades
UPGRADE_OPEN_ORDER = 'open_order'  # another open subscription order of the doctor

# The fields of the `Upgrade` row of the upgrade order being created now: its `paid` hook
# may fire inside the creation (a 0.00 order), before the row names it.
_UPGRADING = contextvars.ContextVar('subscriptions_upgrading', default=None)


class UpgradeRefused(Exception):
    """A mid-term upgrade the doctor cannot make now: `reason` (one of the `UPGRADE_*`
    codes) and, for `no_months_left`, the day the subscription renews (`on`). Nothing was
    changed."""

    def __init__(self, reason, on=None):
        super().__init__(reason)
        self.reason, self.on = reason, on


@dataclass(frozen=True)
class UpgradeQuote:
    """What a mid-term upgrade to Premium would be today: the `record`, the Premium catalogue
    row (`subscription`), whether the record is `monthly`, the `remaining_months` of the term
    (whole months from the day to `ends_on`, rounded down), the term's `ends_on` (kept); for an annual
    record the net `amount` to pay (`Money`: Premium's upfront price today minus the
    Advanced upfront list price the term was bought at, × remaining ÷ 12, rounded half up to
    cents); for a monthly one Premium's monthly `fee` today (held for the rest of the
    commitment) and the `next_charge_on`, the first month charged at it."""
    record: object
    subscription: object
    monthly: bool
    remaining_months: int
    ends_on: date
    amount: object = None
    fee: object = None
    next_charge_on: date | None = None


def _months_left(day, ends_on):
    """The whole months from `day` to the term's `ends_on`, rounded down (user decision
    2026-11-29): a month partly used is never charged. A term 1 Jan to 31 Dec: 6 on 1 Jul,
    5 on 15 Jul, 0 on 31 Dec."""
    if day > ends_on:
        return 0
    left = relativedelta(ends_on + timedelta(days=1), day)
    return left.years * 12 + left.months


def _held_upfront(record, day):
    """The Advanced upfront list price (`Money`, before any voucher) of the order that
    started the record's term running on `day`, or None when that order is not a year
    upfront of the row held now (a record moved by hand, a staff change)."""
    from mytp_core.money import Money

    order = _order(_purchase_of(record, day))
    line = order.lines.order_by('position').first() if order is not None else None
    if (line is None or line.period != UPFRONT
            or line.subscription_id != record.subscription_id):
        return None
    return Money(line.list_amount, order.currency)


def upgrade_quote(user, day=None):
    """The doctor's `UpgradeQuote` on `day` (today when None), or `UpgradeRefused` (user
    decisions 2026-11-29): only a standard (not manual), `active` Advanced record with a
    paid term running that day (an annual one bought upfront, or a monthly one), whose group
    sells Premium; refused while past due, while an annual renewal or a month of the term is
    unpaid (a renewal order made by hand and abandoned does not count), when the next term is
    already paid (`no_months_left`, `on` its first day) and when no months remain. The open
    order of the doctor is `upgrade`'s check, not this one. Reads only."""
    day = day or resolver.today()
    record = record_of(user)
    if (record is None or record.manual or record.tier != ADVANCED
            or not _counts(record, day)):
        raise UpgradeRefused(UPGRADE_NOT_ELIGIBLE)
    if record.status == DoctorSubscription.PAST_DUE:
        raise UpgradeRefused(UPGRADE_PAST_DUE)
    if (record.status != DoctorSubscription.ACTIVE or record.ends_on is None
            or record.billing_period not in (MONTHLY, UPFRONT)):
        raise UpgradeRefused(UPGRADE_NOT_ELIGIBLE)
    if record.started_on > day:  # the next term is paid already (renewed in advance)
        raise UpgradeRefused(UPGRADE_NO_MONTHS_LEFT, on=record.started_on)
    monthly = record.billing_period == MONTHLY
    if day > record.ends_on:  # the term is over: its renewal is still to be paid
        raise UpgradeRefused(UPGRADE_RENEWAL_PENDING)
    if monthly:
        charges = _term_charges(record).values()
        if (_month_due(record, day) is not None
                or any(charge.outcome != MONTH_CHARGE_PAID for charge in charges)):
            raise UpgradeRefused(UPGRADE_MONTH_PENDING)
    else:
        renewal = Renewal.objects.filter(record=record, term_ends_on=record.ends_on).first()
        if renewal is not None and renewal.outcome != RENEWAL_PAID:
            order = _order(renewal.order_id)
            if renewal.outcome != PENDING or (order is not None
                                              and order.state in order.OPEN_STATES):
                raise UpgradeRefused(UPGRADE_RENEWAL_PENDING)
    remaining = min(_months_left(day, record.ends_on), TERM_MONTHS)
    if remaining <= 0:
        raise UpgradeRefused(UPGRADE_NO_MONTHS_LEFT, on=record.ends_on + timedelta(days=1))
    row = resolver.subscription(_country(user), PREMIUM)
    if (row is None or row.free or row.manual
            or not resolver.subscription_sold(row, resolver.subscription_rule(row))
            or (row.monthly_price if monthly else row.upfront_price) is None):
        raise UpgradeRefused(UPGRADE_NOT_SOLD)
    if monthly:
        return UpgradeQuote(record=record, subscription=row, monthly=True,
                            remaining_months=remaining, ends_on=record.ends_on,
                            fee=row.monthly_price,
                            next_charge_on=_next_charge_on(record, day))
    held = _held_upfront(record, day)
    premium = row.upfront_price
    if held is None or held.currency != premium.currency or premium < held:
        raise UpgradeRefused(UPGRADE_NOT_ELIGIBLE)  # staff change it: contact us
    from mytp_core.money import Money
    amount = Money((premium.amount - held.amount) * remaining / TERM_MONTHS,
                   premium.currency)
    return UpgradeQuote(record=record, subscription=row, monthly=False,
                        remaining_months=remaining, ends_on=record.ends_on, amount=amount)


def _upgrade_refusal(user, day=None):
    """The `UpgradeRefused` of the doctor's mid-term upgrade on `day`, or None when they may
    upgrade (the upgrade screen's button). Reads only."""
    try:
        upgrade_quote(user, day)
    except UpgradeRefused as refused:
        return refused
    return None


def upgrade(user, subscription, voucher_code=''):
    """Upgrade the doctor's Advanced subscription to Premium (`subscription`, the group's
    Premium row) mid-term, in the same commitment (user decisions 2026-11-29), under a lock
    on the doctor's row, then the record's. An annual record: the order of the prorated
    difference (`upgrade_quote`'s `amount`, a year upfront of the Premium row, the doctor as
    the actor, the card saved whenever a gateway of the doctor can), with its `Upgrade` row;
    the record becomes Premium when it is paid (`activate`). The doctor's open upgrade order
    is returned when there is one (a rerun or a double click makes no second order). A
    monthly record: Premium at once (reason `upgrade`, no order), Premium's monthly price
    today held for every later month, the top-up of included cases and the confirmation email
    after commit; returns None. `UpgradeRefused` for a voucher code, another open
    subscription order, a row that is not the quote's Premium, and whatever `upgrade_quote`
    refuses; `payments.service` refusals pass through, creating nothing."""
    from payments import service as payments

    if voucher_code:
        raise UpgradeRefused(UPGRADE_VOUCHER)
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=user.pk)
        record = (DoctorSubscription.objects.select_for_update()
                  .filter(doctor_id=user.pk).first())
        pending = open_purchase(user)
        if pending is not None:
            if record is not None and Upgrade.objects.filter(
                    record=record, order_id=pending.pk).exists():
                return pending
            raise UpgradeRefused(UPGRADE_OPEN_ORDER)
        quote = upgrade_quote(user)
        if getattr(subscription, 'pk', None) != quote.subscription.pk:
            raise UpgradeRefused(UPGRADE_NOT_ELIGIBLE)
        record = quote.record
        # Earlier upgrade orders of the record no longer payable (expired, cancelled).
        Upgrade.objects.filter(record=record, outcome=UPGRADE_PENDING).update(
            outcome=UPGRADE_EXPIRED, updated_at=timezone.now())
        if quote.monthly:
            _switch_monthly(user, quote)
            return None
        fields = {
            'record_id': record.pk, 'from_subscription_id': record.subscription_id,
            'to_subscription_id': quote.subscription.pk, 'billing_period': UPFRONT,
            'amount': quote.amount.amount, 'currency': quote.amount.currency,
            'remaining_months': quote.remaining_months, 'term_ends_on': record.ends_on}
        order, _upgrade = _make_order(
            _UPGRADING, fields,
            lambda: payments.create_subscription_order(
                user, quote.subscription, UPFRONT, actor=payments.doctor_actor(user),
                save_card=monthly_possible(user), amount=quote.amount),
            lambda made: _bind_upgrade(made.pk, fields))
        return order


def _bind_upgrade(order_id, fields):
    """The `Upgrade` row of the upgrade order `order_id` (created from `fields`, or the one
    already naming it), locked. Inside the caller's transaction."""
    now = timezone.now()
    found, _created = Upgrade.objects.select_for_update().get_or_create(
        order_id=order_id, defaults={**fields, 'created_at': now, 'updated_at': now})
    return found


def _upgrade_of_order(order):
    """The `Upgrade` row of the upgrade order `order` (locked), or None for any other
    order."""
    found = Upgrade.objects.select_for_update().filter(order_id=order.pk).first()
    if found is not None:
        return found
    pending = _UPGRADING.get()
    if pending is None:
        return None
    record = DoctorSubscription.objects.filter(pk=pending['record_id']).first()
    if record is None or record.doctor_id != order.user_id:
        return None
    return _bind_upgrade(order.pk, pending)


def is_upgrade(order_id):
    """Whether the order `order_id` is a mid-term upgrade order, so priced again at its
    prorated amount (`payments.service`). Reads only."""
    return Upgrade.objects.filter(order_id=order_id).exists()


def _set_upgrade(found, outcome):
    found.outcome, found.updated_at = outcome, timezone.now()
    found.save(update_fields=['outcome', 'updated_at'])


def _apply_upgrade(order, found):
    """`activate` of an upgrade order (the `paid` receiver, inside its transaction): the
    record becomes Premium (reason `upgrade`, the change row naming the order; its dates,
    period and auto-renew kept), the top-up of included cases, and the receipt after commit.
    A record that changed since the order was made (renewed, dropped, already Premium, its
    term over) is left as it is: the payment is kept and Sentry hears of it as an error, so
    staff can refund it (`stale`). Returns the record when it changed it now, else None."""
    if found.outcome in (UPGRADE_APPLIED, UPGRADE_STALE):
        return None  # an earlier `paid`

    def stale(what):
        _set_upgrade(found, UPGRADE_STALE)
        _report(order.pk, f'upgrade {what}: refund it')
        return None

    line = order.lines.order_by('position').first()
    row = resolver.subscription_by_id(line.subscription_id) if line is not None else None
    record = (DoctorSubscription.objects.select_for_update().select_related('doctor')
              .filter(pk=found.record_id).first())
    user = record.doctor if record is not None else None
    if user is None or not is_client(user) or user.pk != order.user_id:
        return stale('not a doctor')
    if (row is None or row.tier != PREMIUM or row.manual or line.period != UPFRONT
            or row.pk != found.to_subscription_id):
        return stale('not a paid standard subscription')
    day = resolver.today(order.paid_at) if order.paid_at else resolver.today()
    if not (not record.manual and _counts(record, day) and record.tier == ADVANCED
            and record.subscription_id == found.from_subscription_id
            and record.billing_period == UPFRONT
            and record.status == DoctorSubscription.ACTIVE
            and record.ends_on == found.term_ends_on
            and record.started_on <= day <= record.ends_on):
        return stale('record changed')
    try:
        record = _write(user, record.version, doctor_actor(user), UPGRADE,
                        {'tier': row.tier, 'subscription_id': row.pk}, order_id=order.pk)
    except (ChangeRefused, ManualLocked, RecordGone, StaleVersion) as refused:
        return stale(f'refused ({type(refused).__name__})')
    _hold_terms(record, row)  # epic-subscriptions 8.14: Premium's terms for the same term
    _set_upgrade(found, UPGRADE_APPLIED)
    _grant_upgrade(user, record, found, row, source_id=order.pk, starts_on=day)
    from .tasks import send_upgrade_receipt
    enqueue_on_commit(send_upgrade_receipt, str(order.pk))
    return record


def _switch_monthly(user, quote):
    """A monthly record on Premium at once (inside `upgrade`'s transaction and locks): its
    `Upgrade` row (no order, applied, the fee held), the change (reason `upgrade`, no
    order), the top-up of included cases and the confirmation after commit."""
    record, row, now = quote.record, quote.subscription, timezone.now()
    found = Upgrade.objects.create(
        record=record, order_id=None, from_subscription_id=record.subscription_id,
        to_subscription_id=row.pk, billing_period=MONTHLY, amount=quote.fee.amount,
        currency=quote.fee.currency, remaining_months=quote.remaining_months,
        term_ends_on=record.ends_on, outcome=UPGRADE_APPLIED, created_at=now,
        updated_at=now)
    record = _write(user, record.version, doctor_actor(user), UPGRADE,
                    {'tier': row.tier, 'subscription_id': row.pk})
    _hold_terms(record, row)  # epic-subscriptions 8.14: Premium's terms for the same term
    _grant_upgrade(user, record, found, row, source_id=found.pk, starts_on=resolver.today())
    from .tasks import send_upgrade_confirmation
    enqueue_on_commit(send_upgrade_confirmation, str(found.pk))
    return record


def _grant_upgrade(user, record, found, row, *, source_id, starts_on):
    """The top-up of included cases of an upgrade (user decision 2026-11-29), ending with the
    term: the difference between Premium's number today (`row`) and the number granted for
    the term (its grant's frozen count; the Advanced row's today when it has none). Annual:
    that difference × the remaining months ÷ 12, rounded down, all at once. Monthly: the
    difference, earned per Premium month paid (`included.earned`). A fault here never undoes
    the upgrade (logged, Sentry)."""
    try:
        with transaction.atomic():
            term_order = _purchase_of(record, starts_on)
            granted = included.term_count(term_order) if term_order is not None else None
            if granted is None:
                advanced = resolver.subscription_by_id(found.from_subscription_id)
                granted = (resolver.included_cases(advanced, included.DEFAULT_CATEGORY)
                           if advanced is not None else 0)
            difference = max(
                resolver.included_cases(row, included.DEFAULT_CATEGORY) - granted, 0)
            monthly = found.billing_period == MONTHLY
            count = (difference if monthly
                     else difference * found.remaining_months // TERM_MONTHS)
            included.grant_upgrade(
                doctor_uid=user.uid, source_id=source_id, count=count,
                accrual=MONTHLY if monthly else UPFRONT, starts_on=starts_on,
                ends_on=record.ends_on)
    except Exception as failure:  # noqa: BLE001
        logger.error('upgrade %s: the included cases could not be granted: %s', found.pk,
                     type(failure).__name__, exc_info=True)
        if found.order_id is not None:
            _report(found.order_id, 'upgrade included cases not granted')
        else:  # a monthly upgrade has no order: named by its `Upgrade` row
            import sentry_sdk
            message = f'subscription upgrade included cases not granted: upgrade {found.pk}'
            logger.warning(message)
            with sentry_sdk.new_scope() as scope:
                scope.set_tag('subscriptions.purchase', 'upgrade included cases not granted')
                sentry_sdk.capture_message(message, level='error')


def _monthly_upgrade(record):
    """The applied monthly `Upgrade` of the record's running commitment to the row it holds
    now, or None."""
    if record is None or record.ends_on is None:
        return None
    found = (Upgrade.objects.filter(
        record=record, outcome=UPGRADE_APPLIED, billing_period=MONTHLY,
        term_ends_on=record.ends_on, to_subscription_id=record.subscription_id)
        .order_by('-created_at').first())
    # Epic-subscriptions 8.9: only an upgrade made in the running term (never one of the term
    # before a renewal, whatever its level).
    if found is None or resolver.today(found.created_at) < record.started_on:
        return None
    return found


def counting_upgrades(user, day=None):
    """The source ids of the included-case top-ups of the doctor's applied upgrades (the
    upgrade order of an annual record, the `Upgrade` row of a monthly one) whose term has not
    ended by `day` (today when None), while the record counts as a standard paid tier
    (`counting_purchase`); else []. Reads only."""
    day = day or resolver.today()
    if counting_purchase(user, day) is None:
        return []
    record = record_of(user)
    return [found.order_id or found.pk for found in Upgrade.objects.filter(
        record=record, outcome=UPGRADE_APPLIED, term_ends_on__gte=day)]


@dataclass(frozen=True)
class UpgradeNotice:
    """What an upgrade email says: the doctor (`user`), the Premium catalogue row
    (`subscription`, None when gone), whether it is `monthly`, the term's `ends_on`, the
    `remaining_months` it was prorated over; annual: the paid `order`; monthly: the held
    `fee` (`Money`) and the `next_charge_on` (None when nothing more is charged in the
    term)."""
    user: object
    subscription: object
    monthly: bool
    ends_on: date
    remaining_months: int
    order: object = None
    fee: object = None
    next_charge_on: date | None = None


def upgrade_notice(*, order_id=None, upgrade_id=None):
    """The `UpgradeNotice` of the applied upgrade paid by the order `order_id` (annual: the
    receipt) or of the `Upgrade` row `upgrade_id` (monthly: the confirmation), or None when
    no email is due (not applied, not a doctor, the order not paid). Reads only."""
    from mytp_core.money import Money
    from payments.models import Order

    rows = Upgrade.objects.select_related('record__doctor').filter(outcome=UPGRADE_APPLIED)
    if order_id is not None:
        found = rows.filter(order_id=order_id, billing_period=UPFRONT).first()
    else:
        found = rows.filter(pk=upgrade_id, billing_period=MONTHLY).first()
    if found is None or not is_client(found.record.doctor):
        return None
    record = found.record
    row = subscription_named(found.to_subscription_id, record)
    if found.billing_period == UPFRONT:
        order = _order(found.order_id)
        if order is None or order.state != Order.PAID:
            return None
        return UpgradeNotice(user=record.doctor, subscription=row, monthly=False,
                             ends_on=found.term_ends_on,
                             remaining_months=found.remaining_months, order=order)
    next_charge_on = None
    if _monthly(record) and record.ends_on == found.term_ends_on:
        next_charge_on = _next_charge_on(
            record, max(resolver.today(), resolver.today(found.created_at)))
    return UpgradeNotice(user=record.doctor, subscription=row, monthly=True,
                         ends_on=found.term_ends_on, remaining_months=found.remaining_months,
                         fee=Money(found.amount, found.currency),
                         next_charge_on=next_charge_on)


# --- Downgrade at the next renewal (epic-subscriptions 8.9) -----------------------------------

# Why a downgrade is refused (`DowngradeRefused.reason`); the views word them.
DOWNGRADE_NOT_ELIGIBLE = 'not_eligible'  # not a standard Premium with a running paid term
DOWNGRADE_NOT_SOLD = 'advanced_not_sold'  # the group does not sell Advanced for the period
DOWNGRADE_PAST_DUE = 'past_due'  # a monthly payment is overdue
DOWNGRADE_RENEWAL_PENDING = 'renewal_pending'  # the renewal is made, being paid or paid
DOWNGRADE_ALREADY = 'already_chosen'  # Advanced is already chosen
DOWNGRADE_NOT_CHOSEN = 'not_chosen'  # nothing to undo


class DowngradeRefused(Exception):
    """A downgrade (or its undo) the doctor cannot make now: `reason` (one of the
    `DOWNGRADE_*` codes). Nothing was changed."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _downgrade_row(record):
    """The active standard Advanced row of the record's doctor's country group (the level a
    Premium record may renew as), or None."""
    return resolver.subscription(_country(record.doctor), ADVANCED)


def _buyable(row, period):
    """Whether the catalogue row can be bought today for `period` (`MONTHLY` or `UPFRONT`):
    a standard paid row, sold under its group's `subscription` rule, with that price."""
    return (row is not None and row.active and not row.manual and not row.free
            and resolver.subscription_sold(row, resolver.subscription_rule(row))
            and (row.monthly_price if period == MONTHLY else row.upfront_price) is not None)


def _renewal_row(record):
    """The catalogue row the record's next term is bought at, or None when it cannot be
    renewed (the term then just ends): with a downgrade chosen (`renews_as`), the group's
    Advanced row while it can be bought for the record's period; else the held row while it
    can still be renewed (`_sold_row`)."""
    if record.renews_as:
        row = _downgrade_row(record)
        if row is None or row.tier != record.renews_as or not _buyable(
                row, record.billing_period):
            return None
        return row
    return _sold_row(record)


def _pending_switch(record):
    """The Advanced row an annual Premium record holds from the first day of its next term,
    renewed at Advanced (a downgrade) and paid before that day (on `ends_on`, or by "Renew
    now"): the record keeps its Premium tier to the end of the term it was in; else None.
    Told by the term's `renewal` change, whose order's row is the chosen level while the
    change left the tier as it was. Reads only."""
    if not (record is not None and record.renews_as and record.tier == PREMIUM
            and not record.manual and record.billing_period == UPFRONT):
        return None
    change = (SubscriptionChange.objects.filter(
        record=record, reason=RENEWAL, order_id__isnull=False,
        after__started_on=record.started_on.isoformat()).order_by('-version').first())
    if change is None or (change.after or {}).get('tier') == record.renews_as:
        return None
    order = _order(change.order_id)
    line = order.lines.order_by('position').first() if order is not None else None
    row = resolver.subscription_by_id(line.subscription_id) if line is not None else None
    if not (row is not None and row.tier == record.renews_as and not row.manual):
        # Epic-subscriptions 8.14: the Advanced row gone or changed since: the copy `_renew`
        # took for the new term.
        row = (_terms_for(record, line.subscription_id) if line is not None else None) or row
    return row if row is not None and row.tier == record.renews_as else None


def _downgrade_locked(record, day):
    """`DOWNGRADE_RENEWAL_PENDING` when the record's next term is already made or paid (the
    downgrade can no longer be chosen or undone): renewed in advance, a switch pending, the
    annual renewal attempted (its order open or paid, declined, not sold; not a "Renew now"
    order abandoned), a monthly renewal month attempted. Else None."""
    if record.started_on > day or _pending_switch(record) is not None:
        return DOWNGRADE_RENEWAL_PENDING
    if record.billing_period == MONTHLY:
        if record.ends_on + timedelta(days=1) in _term_charges(record):
            return DOWNGRADE_RENEWAL_PENDING
        return None
    renewal = Renewal.objects.filter(record=record, term_ends_on=record.ends_on).first()
    if renewal is None:
        return None
    order = _order(renewal.order_id)
    if renewal.outcome == PENDING and (order is None or order.state not in order.OPEN_STATES):
        return None  # a "Renew now" order abandoned: the job makes another
    return DOWNGRADE_RENEWAL_PENDING  # charged, being paid, or not renewable (the term ends)


def downgrade_refusal(user, day=None):
    """Why the doctor cannot choose Advanced for their next term on `day` (today when None),
    a `DOWNGRADE_*` code, or None when they can (user decisions 2026-11-30): only a standard
    (not manual), `active` Premium record with a running paid term (annual or monthly:
    `renewal_info`), not past due, whose renewal is not made yet, whose group sells Advanced
    for the record's billing period, and which has not chosen it already. Reads only."""
    day = day or resolver.today()
    record = record_of(user)
    if (record is None or record.manual or record.tier != PREMIUM
            or not _counts(record, day) or record.ends_on is None):
        return DOWNGRADE_NOT_ELIGIBLE
    # A running paid term, as `renewal_info` shows one.
    if not ((_annual(record) and day <= record.ends_on) or (_monthly(record) and (
            day <= record.ends_on or _renewal_month_open(record)))):
        return DOWNGRADE_NOT_ELIGIBLE
    if record.status == DoctorSubscription.PAST_DUE:
        return DOWNGRADE_PAST_DUE
    if record.status != DoctorSubscription.ACTIVE:
        return DOWNGRADE_NOT_ELIGIBLE
    if record.renews_as:
        return DOWNGRADE_ALREADY
    locked = _downgrade_locked(record, day)
    if locked is not None:
        return locked
    if not _buyable(_downgrade_row(record), record.billing_period):
        return DOWNGRADE_NOT_SOLD
    return None


def set_downgrade(user, on, *, expected_version):
    """Choose Advanced for the doctor's next term (`on`), or undo that choice, by the doctor,
    when the record is still at `expected_version` (user decisions 2026-11-30): reason
    `downgrade`, the current term untouched (tier, fee, included cases, `ends_on`); the
    renewal then buys Advanced at its catalogue price that day, the period kept. Under a lock
    on the doctor's row (as the renewal job), then the record's. `DowngradeRefused` for what
    `downgrade_refusal` refuses, and for an undo with nothing chosen or the renewal already
    made; StaleVersion, RecordGone as `change`. Returns the record."""
    with transaction.atomic():
        get_user_model().objects.select_for_update().filter(pk=user.pk).first()
        day = resolver.today()
        if on:
            refused = downgrade_refusal(user, day)
            if refused is not None:
                raise DowngradeRefused(refused)
        else:
            record = record_of(user)
            if record is None or record.manual or not record.renews_as:
                raise DowngradeRefused(DOWNGRADE_NOT_CHOSEN)
            locked = _downgrade_locked(record, day)
            if locked is not None:
                raise DowngradeRefused(locked)
        return _write(user, expected_version, doctor_actor(user), DOWNGRADE,
                      {'renews_as': ADVANCED if on else ''})


def switch_renewed_terms(day=None):
    """Move to their new term's level every annual record renewed at Advanced (a downgrade)
    whose new term has started by `day` (today when None) while it is still on Premium
    (`_pending_switch`): by the system, reason `downgrade`, the choice then done. Each record
    in its own transaction, a failure logged by record UUID. Returns how many were moved."""
    day = day or resolver.today()
    switched = 0
    for pk in list(DoctorSubscription.objects.filter(
            manual=False, tier=PREMIUM, billing_period=UPFRONT, renews_as=ADVANCED,
            started_on__lte=day).order_by('started_on', 'pk').values_list('pk', flat=True)):
        try:
            with transaction.atomic():
                record = (DoctorSubscription.objects.select_for_update()
                          .select_related('doctor').filter(pk=pk).first())
                if record is None or record.started_on > day:
                    continue
                row = _pending_switch(record)
                if row is None:
                    continue
                _write(record.doctor, record.version, SYSTEM_ACTOR, DOWNGRADE, {
                    'tier': row.tier, 'subscription_id': row.pk, 'renews_as': ''})
                switched += 1
        except Exception as failure:  # noqa: BLE001 - one record never stops the run
            logger.error('subscription downgrade switch failed: record %s (%s)', pk,
                         type(failure).__name__, exc_info=True)
    return switched
