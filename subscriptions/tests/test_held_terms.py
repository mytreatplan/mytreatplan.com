"""Held terms of a running commitment (epic-subscriptions 8.14; user decisions 2026-11-29 and
2026-11-30): one test (or more) per row of the plan's matrix, annual and monthly, the copy
taken at every term start, the backfill migration, and the frozen row-like object. The
monthly charges run outside any transaction, so these tests commit for real (as the 8.7 and
8.8 tests). On the fake gateway; the invoice PDF is mocked."""
import logging
import uuid
from datetime import timedelta
from decimal import Decimal
from importlib import import_module
from types import SimpleNamespace

import pytest
from dateutil.relativedelta import relativedelta
from django.apps import apps as django_apps
from django.core import mail
from django.db import connection

from catalogue import resolver
from catalogue.models import Subscription
from integration.tests.snapshot_rows import ADA, TPS, VIRTUA, pull
from mytp_core.money import Money
from payments import fake
from payments import service as payments
from payments.models import Order
from payments.tests.conftest import country_map, fake_on  # noqa: F401
from payments.tests.test_redsys import redsys_on, sentry  # noqa: F401
from subscriptions import service
from subscriptions.models import HeldSubscription, HeldTerms, held_subscription, terms_of
from subscriptions.tests.helpers import ADVANCED, MANUAL, PREMIUM, priced
from subscriptions.tests.test_purchase import (PREMIUM_URL, browser, buy,  # noqa: F401
                                               fake_pdf, html, order_of, pay_on_fake,
                                               spanish)
from subscriptions.tests.test_renewals import VOUCHERS, send_all
from subscriptions.tests.test_upgrade_midterm import section as upgrade_section

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('clear_cache', 'portal_urls')]

DAY = timedelta(days=1)
EXTRAS = {'virtuaortho_one': {'extra_calls': 1, 'minutes': 35}}
ADVANCED_CASES = 6


def section(edit=None, premium=True):
    """The 8.8 tests' catalogue (Advanced: 6 % on TPS branded, 6 included cases, 60.00 /
    600.00 EUR; Premium: 12 %, 12 cases), Advanced with call extras, then `edit(data, row)`
    applied to Iberia's Advanced row (`row`); without Iberia's Premium when not `premium`."""
    data = upgrade_section()
    if not premium:
        data['subscriptions'] = [row for row in data['subscriptions'] if row['id'] != PREMIUM]
    row = next(found for found in data['subscriptions'] if found['id'] == ADVANCED)
    row['call_extras'] = dict(EXTRAS)
    if edit is not None:
        edit(data, row)
    return data


def removed(data, row):
    data['subscriptions'].remove(row)


def to_premium(data, row):
    row['tier'] = 'premium'


def to_manual(data, row):
    data['subscriptions'].remove(row)
    data['manual_subscriptions'].append(row)


def staff_edit(data, row):
    """A product removed and the discount changed (an error fixed, force majeure)."""
    row['products'] = [product for product in row['products'] if product != VIRTUA]
    row['discounts'] = {'tps_branded': '3.00'}
    row['tps_discount_percent'] = '3.00'


@pytest.fixture
def loaded(admin, fake_on, redsys_on):  # noqa: F811
    assert pull(admin, 1, section(), vouchers=VOUCHERS) == ('applied', 1)
    return admin


def apply(admin, version, edit=None, premium=True):
    assert pull(admin, version, section(edit, premium=premium), vouchers=VOUCHERS) == (
        'applied', version)


def today():
    return resolver.today()


def record(user):
    return service.record_of(user)


def held_rows(user):
    return list(HeldTerms.objects.filter(record__doctor=user).order_by('started_on'))


def annual(user=None):
    user = user or spanish()
    buy(user)
    order = pay_on_fake(order_of(user), user)
    assert order.state == 'paid' and record(user).tier == 'advanced'
    return user


def monthly(user=None):
    user = user or spanish()
    buy(user, 'monthly')
    order = pay_on_fake(order_of(user), user)
    assert order.state == 'paid' and record(user).billing_period == 'monthly'
    return user


def month(user, n):
    return record(user).started_on + relativedelta(months=n)


def latest_order(user):
    return Order.objects.filter(user=user).order_by('-created_at').first()


def what_is_held(user, day=None):
    found = service.effective(user, day or today())
    sub = found.subscription
    return (found.tier, sub.code if sub else None, found.held,
            bool(getattr(sub, 'held_copy', False)))


def terms_seen(user, day=None):
    """What the doctor is offered and priced at (the cart's own reads)."""
    day = day or today()
    sub = service.effective(user, day).subscription
    tps = resolver.product(TPS)
    return {
        'offers': service.offers_for(user, day),
        'discount': priced(user, day=day).lines[0].discount_percent,
        'tps': resolver.price(tps, sub),
        'cases': resolver.included_cases(sub, 'tps_branded'),
        'extras': sub.call_extras,
    }


# --- The copy ------------------------------------------------------------------------------

def test_a_purchase_holds_the_rows_terms_and_the_copy_reads_as_the_row(loaded):
    user = annual()
    found = record(user)
    (held,) = held_rows(user)
    assert (held.subscription_id, held.started_on, held.ends_on) == (
        found.subscription_id, found.started_on, found.ends_on)
    row = resolver.subscription_by_id(ADVANCED)
    assert held.terms == terms_of(row)
    assert held.terms['upfront_amount'] == '600.00' and held.terms['discounts'] == {
        'tps_branded': '6.00'}
    copy = held.subscription
    assert isinstance(copy, HeldSubscription) and copy.pk == row.pk and copy.active is False
    for name in ('tier', 'manual', 'code', 'texts', 'country_group_id', 'discounts',
                 'tps_discount_percent', 'tps_in_house_discount_percent', 'price_currency',
                 'monthly_amount', 'upfront_amount', 'call_extras', 'included_cases',
                 'free', 'monthly_price', 'upfront_price'):
        assert getattr(copy, name) == getattr(row, name), name
    assert [str(product) for product in row.products] == copy.products
    assert copy.name_in('es') == row.name_in('es') == 'Advanced'
    assert held_subscription(terms_of(copy)) == copy
    with pytest.raises(AttributeError):
        copy.tier = 'premium'  # frozen
    # The resolver and pricing take it as a row, without signature changes.
    tps = resolver.product(TPS)
    assert resolver.price(tps, copy) == resolver.price(tps, row)
    assert resolver.offers_under(copy, today(), country='ES', held=True) == \
        resolver.offers_under(row, today(), country='ES')
    assert resolver.offers_under(copy, today(), country='ES') == []  # never sold
    assert not resolver.subscription_sold(copy, resolver.subscription_rule(copy))


def test_a_live_row_that_still_matches_is_used_as_today(loaded):
    user = annual()
    assert what_is_held(user) == ('advanced', 'ADV-IB', True, False)
    assert isinstance(service.effective(user).subscription, Subscription)


# --- Matrix: row removed, changed tier, changed to manual --------------------------------------

@pytest.mark.parametrize('edit,premium,wording', [
    (removed, True, 'not in the catalogue'),
    (to_premium, False, 'is now standard premium'),
    (to_manual, True, 'is now manual advanced'),
], ids=['row removed', 'changed tier', 'changed to manual'])
def test_an_annual_holder_keeps_their_terms_until_ends_on(loaded, caplog, edit, premium,
                                                           wording):
    """Acceptance 1: the doctor mid-commitment whose row is removed (or changed under the
    same id) prices a cart with their level's products and discount as before."""
    user = annual()
    before = terms_seen(user)
    assert before['discount'] == Decimal('6.00') and before['cases'] == ADVANCED_CASES
    apply(loaded, 2, edit, premium=premium)
    with caplog.at_level(logging.ERROR, logger='subscriptions.service'):
        assert what_is_held(user) == ('advanced', 'ADV-IB', True, True)
    assert wording in caplog.text and 'held terms used until' in caplog.text
    assert 'priced with the Basic' not in caplog.text
    assert terms_seen(user) == before
    ends_on = record(user).ends_on
    assert what_is_held(user, ends_on) == ('advanced', 'ADV-IB', True, True)
    # The screen names the level from the copy; the term is not renewable.
    info = service.renewal_info(user)
    assert (info.subscription.code, info.sold, info.can_renew_now) == ('ADV-IB', False, False)
    assert 'Advanced' in html(browser(user).get('/en/upgrade/'))
    # After `ends_on`: never renewed, Basic.
    assert service.renew_due(ends_on) == {'not_sold': 1}
    assert what_is_held(user, ends_on + DAY)[1:] == ('BAS-0', False, False)
    assert service.drop_unrenewed(ends_on + DAY) == 1
    assert record(user).tier == 'basic'
    assert what_is_held(user, ends_on + DAY) == ('basic', 'BAS-0', False, False)


def test_a_doctor_on_held_terms_can_still_change_their_own_record(loaded):
    user = annual()
    apply(loaded, 2, removed)
    found = service.set_auto_renew(user, False, expected_version=record(user).version)
    assert found.auto_renew is False and str(found.subscription_id) == ADVANCED
    # A staff change of the dates ends the hold (and a gone row cannot be named anew).
    with pytest.raises(service.ChangeRefused):
        service.change(user, expected_version=found.version, actor=service.admin_actor(ADA),
                       reason='test', ends_on=found.ends_on + DAY)


# --- Matrix: staff edit, staff level change -------------------------------------------------

def test_a_staff_edit_of_the_live_row_applies_at_once(loaded, caplog):
    user = annual()
    apply(loaded, 2, staff_edit)
    with caplog.at_level(logging.ERROR, logger='subscriptions.service'):
        assert what_is_held(user) == ('advanced', 'ADV-IB', True, False)
    assert [entry for entry in caplog.records if entry.levelno >= logging.ERROR] == []
    seen = terms_seen(user)
    assert seen['discount'] == Decimal('3.00')
    assert VIRTUA not in {str(product.pk) for product, _money in seen['offers']}


def test_a_staff_level_change_ends_the_hold(loaded):
    user = annual()
    found = service.change(user, expected_version=record(user).version,
                           actor=service.admin_actor(ADA), reason='test', tier='premium',
                           subscription_id=PREMIUM)
    assert what_is_held(user) == ('premium', 'PRE-IB', True, False)
    apply(loaded, 2, removed)  # the Advanced copy is ignored: the record names Premium
    assert what_is_held(user) == ('premium', 'PRE-IB', True, False)
    assert priced(user, day=today()).lines[0].discount_percent == Decimal('12.00')
    assert str(found.subscription_id) == PREMIUM


def test_a_staff_change_of_the_dates_ends_the_hold(loaded, caplog):
    user = annual()
    found = record(user)
    service.change(user, expected_version=found.version, actor=service.admin_actor(ADA),
                   reason='test', started_on=found.started_on - DAY,
                   ends_on=found.ends_on - DAY)
    apply(loaded, 2, removed)
    with caplog.at_level(logging.ERROR, logger='subscriptions.service'):
        assert what_is_held(user) == ('advanced', 'BAS-0', False, False)
    assert 'priced with the Basic of its country group' in caplog.text


def test_no_hold_for_a_manual_record(loaded):
    user = spanish()
    service.assign_manual(user, resolver.subscription_by_id(MANUAL), expected_version=1,
                          actor=service.admin_actor(ADA),
                          ends_on=today() + relativedelta(months=12))
    assert held_rows(user) == []
    found = record(user)
    HeldTerms.objects.create(record=found, subscription_id=found.subscription_id,
                             started_on=found.started_on, ends_on=found.ends_on,
                             terms=terms_of(resolver.subscription_by_id(MANUAL)))
    data = section()
    data['manual_subscriptions'] = []
    assert pull(loaded, 2, data, vouchers=VOUCHERS) == ('applied', 2)
    assert what_is_held(user)[1:] == ('BAS-0', False, False)  # even with a copy: never


# --- Matrix: monthly, row gone --------------------------------------------------------------

def test_a_monthly_commitment_is_charged_the_held_fee_to_ends_on_then_basic(loaded):
    user = monthly()
    apply(loaded, 2, removed)
    found = record(user)
    ends_on, renews_on = found.ends_on, found.ends_on + DAY
    assert what_is_held(user) == ('advanced', 'ADV-IB', True, True)
    info = service.renewal_info(user)
    assert (info.subscription.code, info.sold, info.drop_on) == ('ADV-IB', False, renews_on)
    for n in range(1, 12):  # months 2 to 12, at the held fee
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
        line = latest_order(user).lines.get()
        assert (str(line.subscription_id), line.list_amount, line.period, line.code) == (
            ADVANCED, Decimal('60.00'), 'monthly', 'ADV-IB')
    assert Order.objects.filter(user=user).count() == 12
    assert record(user).status == 'active'
    assert what_is_held(user, ends_on) == ('advanced', 'ADV-IB', True, True)
    # The renewal month: not charged; Basic after.
    assert service.charge_months_due(renews_on) == {}
    assert service.drop_unrenewed(renews_on) == 1
    assert Order.objects.filter(user=user).count() == 12
    assert record(user).tier == 'basic'
    assert send_all('send_month_ended') == [True]
    assert mail.outbox[-1].subject == 'Your MyTreatPlan Advanced subscription has ended'


def test_a_failed_month_of_a_gone_row_is_past_due_repriced_and_paid(loaded):
    user = monthly()
    apply(loaded, 2, removed)
    due = month(user, 1)
    fake.decline_next_charge('0190')
    assert service.charge_months_due(due) == {'declined': 1}
    assert record(user).status == 'past_due'  # the record's own write takes the copy
    order = latest_order(user)
    (inputs,) = payments._inputs(order)  # the checkout link priced again
    subscription, period, held = inputs
    assert getattr(subscription, 'held_copy', False) and subscription.pk == uuid.UUID(
        ADVANCED)
    assert (period, held) == ('monthly', Money(Decimal('60.00'), 'EUR'))
    assert service.held_month_row(order.pk) == subscription
    assert what_is_held(user, due + DAY) == ('advanced', 'ADV-IB', True, True)
    assert service.charge_months_due(due + DAY) == {'paid': 1}
    found = record(user)
    assert (found.status, found.tier) == ('active', 'advanced')
    assert found.changes.order_by('-version').first().reason == 'month_paid'
    notice = service.month_receipt(latest_order(user).pk)
    assert notice.subscription.code == 'ADV-IB' and notice.tier == 'advanced'


def test_a_held_month_of_a_matching_row_is_priced_with_the_live_row(loaded):
    user = monthly()
    assert service.charge_months_due(month(user, 1)) == {'paid': 1}
    row = service.held_month_row(latest_order(user).pk)
    assert isinstance(row, Subscription) and str(row.pk) == ADVANCED


# --- Matrix: renewal / upgrade ----------------------------------------------------------------

def test_a_monthly_renewal_holds_a_new_copy(loaded):
    user = monthly()
    for n in range(1, 12):
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
    first = record(user)
    renews_on = first.ends_on + DAY
    assert service.charge_months_due(renews_on) == {'paid': 1}
    found = record(user)
    assert found.started_on == renews_on
    old, new = held_rows(user)
    assert (old.started_on, new.started_on, new.ends_on) == (
        first.started_on, renews_on, found.ends_on)
    apply(loaded, 2, removed)
    assert what_is_held(user, renews_on) == ('advanced', 'ADV-IB', True, True)


def test_an_annual_renewal_holds_a_new_copy(loaded):
    user = annual()
    first = record(user)
    assert service.renew_due(first.ends_on) == {'paid': 1}
    found = record(user)
    assert found.started_on == first.ends_on + DAY
    old, new = held_rows(user)
    assert (old.started_on, new.started_on, new.ends_on, str(new.subscription_id)) == (
        first.started_on, found.started_on, found.ends_on, ADVANCED)
    apply(loaded, 2, removed)
    assert what_is_held(user, found.started_on) == ('advanced', 'ADV-IB', True, True)


def test_a_downgrade_renewal_holds_the_advanced_row(loaded):
    user = spanish()
    buy(user, url=PREMIUM_URL)
    pay_on_fake(order_of(user), user)
    first = record(user)
    assert first.tier == 'premium'
    service.set_downgrade(user, True, expected_version=first.version)
    assert service.renew_due(first.ends_on) == {'paid': 1}
    found = record(user)
    assert (found.tier, found.started_on) == ('premium', first.ends_on + DAY)
    new = held_rows(user)[-1]
    assert (str(new.subscription_id), new.started_on, new.terms['tier']) == (
        ADVANCED, found.started_on, 'advanced')
    assert service.switch_renewed_terms(found.started_on) == 1
    apply(loaded, 2, removed)
    assert what_is_held(user, found.started_on) == ('advanced', 'ADV-IB', True, True)


def test_a_monthly_upgrade_replaces_the_copy_with_premiums_terms(loaded):
    user = monthly()
    assert browser(user).post(PREMIUM_URL).status_code == 302
    (held,) = held_rows(user)
    assert (str(held.subscription_id), held.terms['tier'], held.started_on) == (
        PREMIUM, 'premium', record(user).started_on)
    data = section()
    data['subscriptions'] = [row for row in data['subscriptions'] if row['id'] != PREMIUM]
    assert pull(loaded, 2, data, vouchers=VOUCHERS) == ('applied', 2)
    assert what_is_held(user) == ('premium', 'PRE-IB', True, True)
    assert priced(user, day=today()).lines[0].discount_percent == Decimal('12.00')
    assert service.charge_months_due(month(user, 1)) == {'paid': 1}
    line = latest_order(user).lines.get()
    assert (str(line.subscription_id), line.list_amount) == (PREMIUM, Decimal('120.00'))


def test_an_annual_upgrade_replaces_the_copy_with_premiums_terms(loaded):
    user = annual()
    found = record(user)
    service.change(user, expected_version=found.version, actor=service.SYSTEM_ACTOR,
                   reason='test', started_on=found.started_on - relativedelta(months=6),
                   ends_on=found.ends_on - relativedelta(months=6))
    order = service.upgrade(user, resolver.subscription_by_id(PREMIUM))
    pay_on_fake(order, user)
    found = record(user)
    assert found.tier == 'premium'
    held = HeldTerms.objects.get(record=found, started_on=found.started_on)
    assert (str(held.subscription_id), held.ends_on, held.terms['tier']) == (
        PREMIUM, found.ends_on, 'premium')
    data = section()
    data['subscriptions'] = [row for row in data['subscriptions'] if row['id'] != PREMIUM]
    assert pull(loaded, 2, data, vouchers=VOUCHERS) == ('applied', 2)
    assert what_is_held(user) == ('premium', 'PRE-IB', True, True)


# --- The backfill migration -----------------------------------------------------------------

def test_the_backfill_holds_the_terms_of_running_matching_records_only(loaded):
    from subscriptions.models import DoctorSubscription
    backfill = import_module('subscriptions.migrations.0011_hold_running_terms')
    holder = annual()
    drifted = annual(spanish('dan@example.com'))
    manual = spanish('mia@example.com')
    service.assign_manual(manual, resolver.subscription_by_id(MANUAL), expected_version=1,
                          actor=service.admin_actor(ADA),
                          ends_on=today() + relativedelta(months=12))
    spanish('basil@example.com')  # Basic: nothing to hold
    HeldTerms.objects.all().delete()
    # The drifted doctor's row is no longer of the record's tier (changed under its id).
    DoctorSubscription.objects.filter(doctor=drifted).update(subscription_id=PREMIUM)
    editor = SimpleNamespace(connection=connection)
    backfill.hold_running_terms(django_apps, editor)
    backfill.hold_running_terms(django_apps, editor)  # a rerun adds nothing
    (held,) = HeldTerms.objects.all()
    found = record(holder)
    assert (held.record_id, held.started_on, held.ends_on, held.terms) == (
        found.pk, found.started_on, found.ends_on,
        terms_of(resolver.subscription_by_id(ADVANCED)))
    apply(loaded, 2, removed)
    assert what_is_held(holder) == ('advanced', 'ADV-IB', True, True)


def test_the_reminder_names_the_held_level_quietly(loaded, caplog):
    user = annual()
    apply(loaded, 2, removed)
    with caplog.at_level(logging.ERROR, logger='subscriptions'):
        found = service.reminder(user)
    assert (found.tier, found.subscription.code) == ('advanced', 'ADV-IB')
    assert [entry for entry in caplog.records if entry.levelno >= logging.ERROR] == []


# --- Review fixes: the downgrade window, names, renewal months --------------------------------

def premium_downgrading():
    """A Premium doctor (bought upfront) who chose Advanced for the next term."""
    user = spanish()
    buy(user, url=PREMIUM_URL)
    pay_on_fake(order_of(user), user)
    found = record(user)
    assert found.tier == 'premium'
    service.set_downgrade(user, True, expected_version=found.version)
    return user, found


def test_premium_removed_after_a_downgrade_renewal_is_held_until_the_switch(loaded):
    user, first = premium_downgrading()
    assert service.renew_due(first.ends_on) == {'paid': 1}
    found = record(user)
    assert (found.tier, found.started_on) == ('premium', first.ends_on + DAY)
    apply(loaded, 2, premium=False)
    for day in (today(), first.ends_on):  # the rest of the Premium term
        assert what_is_held(user, day) == ('premium', 'PRE-IB', True, True)
    assert priced(user, day=first.ends_on).lines[0].discount_percent == Decimal('12.00')
    assert service.switch_renewed_terms(found.started_on) == 1
    assert what_is_held(user, found.started_on) == ('advanced', 'ADV-IB', True, False)


def test_a_downgrade_renewal_paid_after_premium_was_removed_is_applied(loaded):
    user, first = premium_downgrading()
    apply(loaded, 2, premium=False)
    assert what_is_held(user) == ('premium', 'PRE-IB', True, True)
    assert service.renew_due(first.ends_on) == {'paid': 1}
    found = record(user)
    assert (found.tier, str(found.subscription_id), found.started_on, found.renews_as) == (
        'premium', PREMIUM, first.ends_on + DAY, 'advanced')
    assert found.changes.order_by('-version').first().reason == 'renewal'
    assert what_is_held(user, first.ends_on) == ('premium', 'PRE-IB', True, True)
    assert service.switch_renewed_terms(found.started_on) == 1
    assert record(user).tier == 'advanced'


def test_advanced_removed_before_the_switch_still_switches_to_its_copy(loaded):
    user, first = premium_downgrading()
    assert service.renew_due(first.ends_on) == {'paid': 1}
    found = record(user)
    apply(loaded, 2, removed)
    assert service.switch_renewed_terms(found.started_on) == 1
    switched = record(user)
    assert (switched.tier, str(switched.subscription_id), switched.renews_as) == (
        'advanced', ADVANCED, '')
    assert what_is_held(user, found.started_on) == ('advanced', 'ADV-IB', True, True)


def test_a_held_months_receipt_and_notice_name_the_held_level(loaded):
    user = monthly()
    apply(loaded, 2, to_premium, premium=False)
    assert service.charge_months_due(month(user, 1)) == {'paid': 1}
    notice = service.month_receipt(latest_order(user).pk)
    assert (notice.tier, notice.subscription.code, notice.subscription.tier) == (
        'advanced', 'ADV-IB', 'advanced')
    assert getattr(notice.subscription, 'held_copy', False)
    fake.decline_next_charge('0190')
    assert service.charge_months_due(month(user, 2)) == {'declined': 1}
    charge = record(user).monthly_charges.get(due_on=month(user, 2))
    assert service.month_notice(charge.pk, charge.attempts).tier == 'advanced'


def test_a_renewal_month_of_a_row_changed_under_its_id_never_renews(loaded, sentry):  # noqa: F811
    user = monthly()
    for n in range(1, 12):
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
    first = record(user)
    renews_on = first.ends_on + DAY
    fake.decline_next_charge('0190')
    assert service.charge_months_due(renews_on) == {'declined': 1}
    apply(loaded, 2, to_premium, premium=False)
    service.charge_months_due(renews_on + DAY)
    found = record(user)
    assert (found.started_on, found.ends_on, found.tier) == (
        first.started_on, first.ends_on, 'advanced')
    assert not found.changes.filter(reason='renewal').exists()
    assert any('month renewal of a subscription no longer sold as held' in message
               for message in sentry)
