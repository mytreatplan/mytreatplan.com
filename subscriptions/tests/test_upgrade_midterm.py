"""Upgrade to Premium mid-term (epic-subscriptions 8.8, user decisions 2026-11-29): one test
(or more) per row of the plan's matrix. `service.upgrade` (the confirmation page's POST, and
`service.purchase` for an Advanced holder) makes the upgrade order of an annual record, whose
`paid` hook (`service.activate`) moves the record to Premium; a monthly record switches at
once and its later months are charged Premium's monthly fee. The monthly charges run
outside any transaction, so these tests commit for real. The emails are queued after commit
and sent here by hand (`subscriptions.tasks`). On the fake gateway and on Redsys (never
called: its notification is built and signed here with Redsys's public test key). The
invoice PDF is mocked."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from dateutil.relativedelta import relativedelta
from django.core import mail
from django.utils import translation
from django.utils.formats import date_format

from catalogue import pricing, resolver
from integration.tests.snapshot_rows import ADA, pull
from invoices.models import Invoice
from mytp_core.money import Money
from payments import service as payments
from payments import webhooks
from payments.models import Order
from payments.tests.conftest import country_map, fake_on  # noqa: F401
from payments.tests.test_redsys import (body_of, notification, post,  # noqa: F401
                                        redsys_on, sentry)
from payments.tests.test_repeat import CARD
from payments.tests.test_webhooks import attempt, last_log
from subscriptions import service
from subscriptions.tests.helpers import ADVANCED, MANUAL, PREMIUM, priced
from subscriptions.tests.test_purchase import (ADVANCED_URL, PREMIUM_URL,  # noqa: F401
                                               browser, buy, fake_pdf, html, order_of,
                                               pay_on_fake, spanish)
from subscriptions.tests.test_renewals import VOUCHERS, VOUCHER_CODE, queued, send_all
from subscriptions.tests.test_renewals import section as renewals_section

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('clear_cache', 'portal_urls')]

DAY = timedelta(days=1)
ADVANCED_CASES, PREMIUM_CASES = 6, 12


def section(premium_active=True, premium_monthly='120.00', premium_upfront='1200.00'):
    """The renewals tests' catalogue with Advanced including 6 TPS branded cases and Premium
    12 (`premium_active`, its monthly price `premium_monthly`, its upfront price
    `premium_upfront`)."""
    data = renewals_section()
    for row in data['subscriptions']:
        if row['id'] == ADVANCED:
            row['included_cases'] = {'tps_branded': ADVANCED_CASES}
        elif row['id'] == PREMIUM:
            row['included_cases'] = {'tps_branded': PREMIUM_CASES}
            row['active'] = premium_active
            row['price'] = dict(row['price'], monthly=premium_monthly,
                                upfront=premium_upfront)
    return data


@pytest.fixture
def loaded(admin, fake_on, redsys_on):
    """The catalogue with a subscription voucher; Redsys and the fake gateway on (a Spanish
    doctor's card is saved; paid here on the fake gateway)."""
    assert pull(admin, 1, section(), vouchers=VOUCHERS) == ('applied', 1)
    return admin


def today():
    return resolver.today()


def record(user):
    return service.record_of(user)


def premium():
    return resolver.subscription_by_id(PREMIUM)


def orders(user):
    return Order.objects.filter(user=user).count()


def latest_order(user):
    return Order.objects.filter(user=user).order_by('-created_at').first()


def shown(day):
    with translation.override('en'):
        return date_format(day, 'DATE_FORMAT')


def move_term(user, started_on, **fields):
    """The record's term started on `started_on` (a test change by the system)."""
    found = record(user)
    return service.change(user, expected_version=found.version, actor=service.SYSTEM_ACTOR,
                          reason='test', started_on=started_on,
                          ends_on=started_on + relativedelta(months=12) - DAY, **fields)


def annual(user=None, months_ago=6):
    """A doctor who bought Advanced upfront (600.00 EUR, paid on the fake gateway), the term
    started `months_ago` months ago."""
    user = user or spanish()
    buy(user)
    order = pay_on_fake(order_of(user), user)
    assert order.state == 'paid' and record(user).tier == 'advanced'
    move_term(user, today() - relativedelta(months=months_ago))
    return user


def monthly(user=None):
    """A doctor who bought Advanced monthly (60.00 EUR, paid on the fake gateway: the card
    saved), the term started today."""
    user = user or spanish()
    buy(user, 'monthly')
    order = pay_on_fake(order_of(user), user)
    assert order.state == 'paid' and record(user).billing_period == 'monthly'
    return user


def month(user, n):
    """The due date of month `n + 1` of the record's term."""
    return record(user).started_on + relativedelta(months=n)


def no_button(user):
    page = html(browser(user).get('/en/upgrade/'))
    assert PREMIUM_URL not in page
    return page


def refusal(user):
    with pytest.raises(service.UpgradeRefused) as refused:
        service.upgrade_quote(user)
    return refused.value


# --- Proration -----------------------------------------------------------------------------

@pytest.mark.parametrize('day, ends_on, left', [
    (date(2027, 1, 1), date(2027, 12, 31), 12),
    (date(2027, 1, 15), date(2027, 12, 31), 11),
    (date(2027, 7, 1), date(2027, 12, 31), 6),  # halfway: half the difference
    (date(2027, 7, 15), date(2027, 12, 31), 5),  # month 7 partly used: not charged
    (date(2027, 12, 1), date(2027, 12, 31), 1),
    (date(2027, 12, 31), date(2027, 12, 31), 0),
    (date(2027, 2, 28), date(2028, 1, 30), 11),  # a term started on 31 January
    (date(2028, 1, 31), date(2027, 12, 31), 0),
])
def test_the_months_left_are_whole_months_to_the_end_rounded_down(day, ends_on, left):
    assert service._months_left(day, ends_on) == left


# --- Annual halfway (acceptance 1) ---------------------------------------------------------

def test_an_annual_halfway_upgrade_pays_half_the_difference_on_redsys_and_keeps_the_end(
        loaded):
    user = annual()
    before = record(user)
    assert service.included_left(user) == (ADVANCED_CASES, ADVANCED_CASES)
    client = browser(user)
    page = html(client.get('/en/upgrade/'))
    assert PREMIUM_URL in page
    page = html(client.get(PREMIUM_URL))
    assert 'data-upgrade-quote="upfront"' in page and 'data-voucher' not in page
    assert 'You pay <strong>300.00 EUR</strong> for the remaining 6 months' in page
    assert f'Your year still ends on <strong>{shown(before.ends_on)}</strong>' in page
    response = client.post(PREMIUM_URL)
    order = latest_order(user)
    assert response.status_code == 302 and response.url == f'/en/checkout/{order.pk}/'
    assert client.post(PREMIUM_URL).url == f'/en/checkout/{order.pk}/'  # a double click
    assert orders(user) == 2 and record(user).tier == 'advanced'  # not paid yet
    line = order.lines.get()
    assert (str(line.subscription_id), line.period, line.list_amount, line.net) == (
        PREMIUM, 'upfront', Decimal('300.00'), Decimal('300.00'))
    assert (order.vat_total, order.total, order.voucher_id, order.save_card) == (
        Decimal('63.00'), Decimal('363.00'), None, True)
    # Paid on Redsys's test terminal (its notification signed with the public test key).
    order, payment = attempt(user, 'redsys', order=order)
    data = notification(payment)
    data.update(CARD)
    assert post(body_of(data)).status_code == 200
    webhooks.process(last_log().pk)
    assert Order.objects.get(pk=order.pk).state == 'paid'
    found = record(user)
    assert (found.tier, str(found.subscription_id), found.billing_period, found.auto_renew,
            found.status, found.started_on, found.ends_on) == (
        'premium', PREMIUM, 'upfront', True, 'active', before.started_on, before.ends_on)
    change = found.changes.order_by('-version').first()
    assert (change.reason, change.order_id, change.actor_type, change.actor_uuid) == (
        'upgrade', order.pk, 'doctor', user.uid)
    upgrade = found.upgrades.get()
    assert (upgrade.order_id, upgrade.outcome, upgrade.amount, upgrade.remaining_months) == (
        order.pk, 'applied', Decimal('300.00'), 6)
    # Premium's prices and products; the term's purchase still counts (renewals, cases).
    assert service.effective(user).tier == 'premium'
    assert priced(user, day=today()).total < priced(spanish('basic@example.com'),
                                                    day=today()).total
    assert service.counting_purchase(user) == record(user).changes.get(
        reason='purchase').order_id
    assert service.included_left(user) == (ADVANCED_CASES + 3, ADVANCED_CASES + 3)
    assert service.renewal_info(user).price == premium().upfront_price
    invoice = Invoice.objects.get(order=order)
    assert invoice.total == Decimal('363.00')
    assert queued('send_upgrade_receipt') == [[str(order.pk)]]
    assert [str(order.pk)] not in queued('send_purchase_email')
    assert send_all('send_upgrade_receipt') == [True]
    message = mail.outbox[-1]
    assert message.subject == 'Your MyTreatPlan subscription is now Premium'
    body = message.body
    assert 'Paid for the remaining 6 months: 363.00 EUR' in body
    assert f'Valid until: {shown(before.ends_on)}' in body and order.reference in body
    assert message.attachments == [(f'{invoice.number}.pdf', b'%PDF-fake',
                                    'application/pdf')]
    assert send_all('send_upgrade_receipt') == [False]
    page = html(client.get('/en/upgrade/'))
    assert 'Your current level is <strong class="text-ink">Premium</strong>' in page


def test_the_amount_uses_the_held_list_price_before_the_voucher_rounded_half_up(loaded):
    user = spanish()
    buy(user, code=VOUCHER_CODE)  # 600.00 - 100.00 voucher
    pay_on_fake(order_of(user), user)
    move_term(user, today() - relativedelta(months=5))  # month 6: 7 months remain
    quote = service.upgrade_quote(user)
    assert (quote.remaining_months, quote.amount) == (7, Money('350.00', 'EUR'))
    assert service._held_upfront(record(user), today()) == Money('600.00', 'EUR')
    assert Money(Decimal('100.00') * 7 / 12, 'EUR') == Money('58.33', 'EUR')


def test_a_rerun_returns_the_open_order_and_purchase_branches_to_the_upgrade(loaded):
    user = annual()
    order = service.upgrade(user, premium())
    assert service.upgrade(user, premium()) == order
    assert service.purchase(user, premium(), 'monthly') == order  # the period is kept
    assert orders(user) == 2 and record(user).upgrades.count() == 1
    assert service.is_upgrade(order.pk) and not service.is_upgrade(order_of_first(user).pk)


def order_of_first(user):
    return Order.objects.filter(user=user).order_by('created_at').first()


def test_the_entity_chosen_again_keeps_the_prorated_amount(loaded):
    user = annual()
    order = service.upgrade(user, premium())
    order = payments.choose_entity(order, order.fiscal_entity_id,
                                   expected_version=order.version,
                                   actor=payments.doctor_actor(user))
    assert order.lines.get().list_amount == Decimal('300.00')
    assert order.total == Decimal('363.00')


# --- Annual not paid -----------------------------------------------------------------------

def test_an_upgrade_order_that_expires_leaves_the_record_advanced(loaded):
    user = annual()
    order = service.upgrade(user, premium())
    payments.expire(order, expected_version=order.version)
    found = record(user)
    assert (found.tier, str(found.subscription_id)) == ('advanced', ADVANCED)
    assert found.upgrades.get().outcome == 'pending'
    again = service.upgrade(user, premium())  # a new order; the old row marked expired
    assert again.pk != order.pk
    assert sorted(found.upgrades.values_list('outcome', flat=True)) == ['expired', 'pending']


# --- Monthly (acceptance 2) ----------------------------------------------------------------

def test_a_monthly_payer_is_premium_at_once_and_the_next_month_is_charged_premium(loaded):
    user = monthly()
    for n in range(1, 4):  # months 2 to 4 paid at Advanced
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
    assert latest_order(user).total == Decimal('72.60')
    before = record(user)
    page = html(browser(user).get(PREMIUM_URL))
    assert 'data-upgrade-quote="monthly"' in page
    assert (f'From your next charge on <strong>{shown(month(user, 4))}</strong> you pay '
            '<strong>120.00 EUR per month</strong>') in page
    response = browser(user).post(PREMIUM_URL)
    assert response.status_code == 302 and response.url == '/en/upgrade/'
    assert orders(user) == 4  # nothing charged now
    found = record(user)
    assert (found.tier, str(found.subscription_id), found.billing_period, found.auto_renew,
            found.started_on, found.ends_on) == (
        'premium', PREMIUM, 'monthly', True, before.started_on, before.ends_on)
    change = found.changes.order_by('-version').first()
    assert (change.reason, change.order_id, change.actor_type) == ('upgrade', None, 'doctor')
    upgrade = found.upgrades.get()
    assert (upgrade.order_id, upgrade.outcome, upgrade.amount, upgrade.billing_period) == (
        None, 'applied', Decimal('120.00'), 'monthly')
    assert send_all('send_upgrade_confirmation') == [True]
    message = mail.outbox[-1]
    assert message.subject == 'Your MyTreatPlan subscription is now Premium'
    assert '120.00 EUR per month' in message.body
    assert f'Next charge: {shown(month(user, 4))}' in message.body
    assert send_all('send_upgrade_confirmation') == [False]
    # Month 5: Premium's monthly fee of the upgrade day.
    assert service.charge_months_due(month(user, 4)) == {'paid': 1}
    order = latest_order(user)
    line = order.lines.get()
    assert (str(line.subscription_id), line.period, line.list_amount, order.total) == (
        PREMIUM, 'monthly', Decimal('120.00'), Decimal('145.20'))


def test_the_premium_fee_is_held_for_the_rest_of_the_commitment(loaded, admin):
    user = monthly()
    assert service.upgrade(user, premium()) is None
    assert pull(admin, 2, section(premium_monthly='150.00'), vouchers=VOUCHERS) == (
        'applied', 2)
    assert service.charge_months_due(month(user, 1)) == {'paid': 1}
    assert latest_order(user).lines.get().list_amount == Decimal('120.00')
    # The renewal month: the catalogue's price that day.
    found = record(user)
    for n in range(2, 12):
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
    assert service.charge_months_due(found.ends_on + DAY) == {'paid': 1}
    assert latest_order(user).lines.get().list_amount == Decimal('150.00')


# --- Included cases ------------------------------------------------------------------------

def test_an_annual_upgrade_tops_up_the_prorated_difference_ending_with_the_term(loaded):
    user = annual()
    order = service.upgrade(user, premium())
    pay_on_fake(order, user)
    ends_on = record(user).ends_on
    assert service.included_left(user) == (9, 9)  # 6 + (12 - 6) × 6 / 12
    assert service.included_left(user, ends_on) == (9, 9)
    # The top-up ends with the record's term (the purchase's grant keeps its own dates here:
    # the test moved the record's term, not the grant's).
    assert service.included_left(user, ends_on + DAY) == (ADVANCED_CASES, ADVANCED_CASES)


def test_a_monthly_payer_earns_advanced_then_premium_cases_by_the_month(loaded):
    user = monthly()
    assert service.upgrade(user, premium()) is None
    assert service.included_left(user) is None  # 6 × 1 // 12, top-up 6 × 0 // 12: none yet
    assert service.charge_months_due(month(user, 1)) == {'paid': 1}
    assert service.included_left(user, month(user, 1)) == (1, 1)  # 6 × 2 // 12 + 6 × 1 // 12
    for n in range(2, 12):
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
    # Advanced's 6 over the 12 months paid, plus the difference (6) over the 11 at Premium.
    assert service.included_left(user, month(user, 11)) == (6 + 5, 6 + 5)


# --- Not eligible --------------------------------------------------------------------------

def test_a_basic_premium_or_manual_doctor_is_refused_and_sees_no_button(loaded):
    basic = spanish()
    assert refusal(basic).reason == service.UPGRADE_NOT_ELIGIBLE
    with pytest.raises(service.UpgradeRefused):
        service.upgrade(basic, premium())
    on_premium = spanish('pia@example.com')
    buy(on_premium, url=PREMIUM_URL)
    pay_on_fake(order_of(on_premium), on_premium)
    assert record(on_premium).tier == 'premium'
    assert refusal(on_premium).reason == service.UPGRADE_NOT_ELIGIBLE
    no_button(on_premium)
    manual = spanish('max@example.com')
    service.assign_manual(manual, resolver.subscription_by_id(MANUAL),
                          expected_version=record(manual).version,
                          actor=service.admin_actor(ADA))
    assert refusal(manual).reason == service.UPGRADE_NOT_ELIGIBLE
    no_button(manual)


def test_an_advanced_record_without_a_paid_term_is_refused(loaded):
    user = spanish()
    service.change(user, expected_version=1, actor=service.SYSTEM_ACTOR, reason='test',
                   tier='advanced', subscription_id=ADVANCED, billing_period='upfront')
    assert refusal(user).reason == service.UPGRADE_NOT_ELIGIBLE
    no_button(user)
    assert service.reminder(user) is None
    response = browser(user).get(PREMIUM_URL, follow=True)
    assert 'Your subscription cannot be upgraded online now. Please contact us.' in html(
        response)


def test_a_past_due_monthly_payer_is_refused(loaded):
    user = monthly()
    found = record(user)
    service.change(user, expected_version=found.version, actor=service.SYSTEM_ACTOR,
                   reason='test', status='past_due')
    assert refusal(user).reason == service.UPGRADE_PAST_DUE
    no_button(user)
    response = browser(user).get(PREMIUM_URL, follow=True)
    assert 'Your last monthly payment is overdue.' in html(response)


def test_a_month_due_and_not_paid_is_refused(loaded):
    user = monthly()
    move_term(user, today() - relativedelta(months=1))  # month 2 due today, not charged
    assert refusal(user).reason == service.UPGRADE_MONTH_PENDING
    no_button(user)


def test_an_annual_renewal_being_paid_is_refused(loaded):
    user = annual(months_ago=11)
    move_term(user, today() - relativedelta(months=12) + timedelta(days=10))  # 9 days left
    renewal = service.renew_now(user)  # its order open
    assert refusal(user).reason == service.UPGRADE_RENEWAL_PENDING
    with pytest.raises(service.UpgradeRefused) as refused:
        service.upgrade(user, premium())
    assert refused.value.reason == service.UPGRADE_OPEN_ORDER
    payments.expire(renewal, expected_version=renewal.version)
    # Abandoned: no longer the renewal's refusal; 9 days are no whole month to charge.
    assert refusal(user).reason == service.UPGRADE_NO_MONTHS_LEFT


def test_a_term_renewed_in_advance_is_refused_until_it_starts(loaded):
    user = annual()
    found = record(user)
    starts_on = found.ends_on + DAY
    move_term(user, starts_on)  # what a paid "Renew now" does
    refused = refusal(user)
    assert (refused.reason, refused.on) == (service.UPGRADE_NO_MONTHS_LEFT, starts_on)
    response = browser(user).get(PREMIUM_URL, follow=True)
    assert (f'Less than a month of your subscription is left; you can choose Premium from '
            f'{shown(starts_on)}.' in html(response))


def test_the_quoted_amount_is_rounded_half_up_to_cents(admin, fake_on, redsys_on):
    """(1100.00 - 600.00) × 7 ÷ 12 = 291.666...: 291.67."""
    assert pull(admin, 1, section(premium_upfront='1100.00'), vouchers=VOUCHERS) == (
        'applied', 1)
    user = annual(months_ago=5)  # 7 whole months left
    quote = service.upgrade_quote(user)
    assert (quote.remaining_months, quote.amount) == (7, Money('291.67', 'EUR'))


def test_a_monthly_term_over_with_its_renewal_month_open_is_refused(loaded):
    user = monthly()
    for n in range(1, 12):  # months 2 to 12 paid
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
    renews_on = record(user).ends_on + DAY  # the renewal month, not charged yet
    with pytest.raises(service.UpgradeRefused) as refused:
        service.upgrade_quote(user, renews_on)
    assert refused.value.reason == service.UPGRADE_RENEWAL_PENDING
    assert service._renewal_month_open(record(user))


def test_a_term_over_with_its_renewal_unpaid_is_refused(loaded):
    user = annual()
    move_term(user, today() - relativedelta(months=12))  # ended yesterday
    assert refusal(user).reason == service.UPGRADE_RENEWAL_PENDING


def test_premium_not_sold_is_refused(admin, fake_on, redsys_on):
    assert pull(admin, 1, section(premium_active=False), vouchers=VOUCHERS) == ('applied', 1)
    user = monthly()
    assert refusal(user).reason in (service.UPGRADE_NOT_SOLD, service.UPGRADE_NOT_ELIGIBLE)
    no_button(user)
    with pytest.raises(service.UpgradeRefused):
        service.upgrade(user, premium())


# --- Voucher ---------------------------------------------------------------------------------

def test_a_voucher_is_refused_on_an_upgrade(loaded):
    user = annual()
    with pytest.raises(service.UpgradeRefused) as refused:
        service.upgrade(user, premium(), VOUCHER_CODE)
    assert refused.value.reason == service.UPGRADE_VOUCHER
    page = html(browser(user).post(PREMIUM_URL, {'voucher': VOUCHER_CODE}))
    assert 'Vouchers do not apply to upgrades.' in page and 'data-error' in page
    assert orders(user) == 1


# --- Race ------------------------------------------------------------------------------------

@pytest.mark.parametrize('how', ['renewed', 'dropped'])
def test_an_upgrade_paid_after_the_record_changed_does_not_apply(loaded, sentry, how):
    user = annual()
    order = service.upgrade(user, premium())
    found = record(user)
    if how == 'renewed':  # the annual renewal paid the same day: a new term
        move_term(user, found.ends_on + DAY)
    else:
        service.change(user, expected_version=found.version, actor=service.SYSTEM_ACTOR,
                       reason='test', tier='basic', subscription_id=None, billing_period='',
                       ends_on=None)
    before = record(user)
    order = pay_on_fake(order, user)
    assert order.state == 'paid'  # the payment is kept: staff refund it
    after = record(user)
    assert (after.tier, after.version) == (before.tier, before.version)
    assert after.upgrades.get().outcome == 'stale'
    assert sentry == [f'subscription purchase upgrade record changed: refund it: order '
                      f'{order.pk}']
    assert not queued('send_upgrade_receipt')


def test_the_pricing_refuses_an_upgrade_amount_in_another_currency(loaded):
    with pytest.raises(pricing.OrderRefused) as refused:
        pricing.price_subscription('ES', premium(), 'upfront', vies=pricing.VIES_NOT_APPLICABLE,
                                   amount=Money('10.00', 'USD'))
    assert refused.value.reason == pricing.SUBSCRIPTION_NOT_OFFERED
    priced_order = pricing.price_subscription('ES', premium(), 'upfront',
                                              vies=pricing.VIES_NOT_APPLICABLE,
                                              amount=Money('300.00', 'EUR'))
    assert priced_order.total == Money('363.00', 'EUR')


def test_the_spanish_confirmation_of_an_annual_upgrade(loaded):
    user = annual()
    page = html(browser(user).get('/es/upgrade/premium/'))
    assert 'Paga <strong>300,00 EUR</strong> por los 6 meses que quedan de su año.' in page


def test_a_purchase_refused_as_an_upgrade_shows_the_page_again(loaded, monkeypatch):
    """A double submit: the first request's order made the doctor Advanced, so the second
    one's `purchase` is an upgrade, refused: the page again with the reason, no 500."""
    user = spanish()
    real = service.purchase

    def raced(user_, subscription, period, voucher_code=''):
        service.change(user_, expected_version=record(user_).version,
                       actor=service.SYSTEM_ACTOR, reason='test', tier='advanced',
                       subscription_id=ADVANCED, billing_period='upfront')
        return real(user_, subscription, period, voucher_code)

    monkeypatch.setattr(service, 'purchase', raced)
    page = html(buy(user, url=PREMIUM_URL))
    assert 'Your subscription cannot be upgraded online now. Please contact us.' in page
    assert 'data-error' in page and orders(user) == 0
