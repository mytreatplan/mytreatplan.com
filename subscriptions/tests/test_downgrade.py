"""Cancellation and downgrade (epic-subscriptions 8.9, user decisions 2026-11-30): one test (or
more) per row of the plan's matrix. A Premium doctor chooses Advanced for the next term
(`service.set_downgrade`, the upgrade screen's "Switch to Advanced at renewal" and Undo); the
renewal (the annual job's order, "Renew now", the monthly renewal month) then buys Advanced at
its catalogue price that day, the period kept. Cancelling is turning automatic renewal off: a
warning on the screen, Basic after the end date and the "subscription ended" email. The renewal
charges run outside any transaction, so these tests commit for real. The emails are queued after
commit and sent here by hand (`subscriptions.tasks`). On the fake gateway; the invoice PDF is
mocked."""
from datetime import timedelta
from decimal import Decimal

import pytest
from dateutil.relativedelta import relativedelta
from django.core import mail
from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext

from catalogue import resolver
from integration.tests.snapshot_rows import ADA, pull
from payments import fake
from payments.models import Order
from payments.tests.conftest import country_map, fake_on  # noqa: F401
from payments.tests.test_redsys import redsys_on, sentry  # noqa: F401
from subscriptions import included, service
from subscriptions.tests.helpers import ADVANCED, MANUAL, PREMIUM
from subscriptions.tests.test_purchase import (PREMIUM_URL, browser, buy,  # noqa: F401
                                               fake_pdf, html, order_of, pay_on_fake,
                                               spanish)
from subscriptions.tests.test_renewals import VOUCHERS, queued, send_all
from subscriptions.tests.test_upgrade_midterm import (ADVANCED_CASES, PREMIUM_CASES,
                                                      loaded, section)  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('clear_cache', 'portal_urls')]

DAY = timedelta(days=1)
DOWNGRADE_URL = '/en/upgrade/downgrade/'


def today():
    return resolver.today()


def record(user):
    return service.record_of(user)


def orders(user):
    return Order.objects.filter(user=user).count()


def latest_order(user):
    return Order.objects.filter(user=user).order_by('-created_at').first()


def shown(day):
    with translation.override('en'):
        return date_format(day, 'DATE_FORMAT')


def end_on(user, ends_on, **fields):
    """Move the record's term to end on `ends_on` (a test change by the system)."""
    found = record(user)
    return service.change(user, expected_version=found.version, actor=service.SYSTEM_ACTOR,
                          reason='test', started_on=ends_on - relativedelta(months=12) + DAY,
                          ends_on=ends_on, **fields)


def premium(user=None, period='upfront', days_left=None):
    """A doctor who bought Premium (1200.00 EUR upfront or 120.00 EUR a month, paid on the
    fake gateway: the card saved), the term ending in `days_left` days (as bought: None)."""
    user = user or spanish()
    buy(user, period, url=PREMIUM_URL)
    order = pay_on_fake(order_of(user), user)
    found = record(user)
    assert order.state == 'paid' and (found.tier, found.billing_period) == ('premium', period)
    if days_left is not None:
        end_on(user, today() + timedelta(days=days_left))
    return user


def choose(user, on=True):
    return service.set_downgrade(user, on, expected_version=record(user).version)


def refusal(user):
    return service.downgrade_refusal(user)


def month(user, n):
    return record(user).started_on + relativedelta(months=n)


def line_of(order):
    line = order.lines.get()
    return str(line.subscription_id), line.period, line.list_amount


# --- Annual downgrade (acceptance) -------------------------------------------------------------

def test_an_annual_premium_set_to_advanced_renews_as_advanced_upfront_with_its_cases(loaded):
    user = premium(days_left=40)
    client = browser(user)
    page = html(client.get('/en/upgrade/'))
    assert 'data-downgrade' in page and 'Switch to Advanced at renewal' in page
    before = record(user)
    response = client.post(DOWNGRADE_URL, {'downgrade': 'on', 'version': before.version})
    assert response.status_code == 302 and response.url == '/en/upgrade/'
    found = record(user)
    assert (found.renews_as, found.tier, str(found.subscription_id), found.ends_on) == (
        'advanced', 'premium', PREMIUM, before.ends_on)
    change = found.changes.order_by('-version').first()
    assert (change.reason, change.actor_type, change.after['renews_as']) == (
        'downgrade', 'doctor', 'advanced')
    page = html(client.get('/en/upgrade/'))
    assert 'As you chose, your subscription renews as <strong>Advanced</strong>' in page
    assert 'data-undo-downgrade' in page and 'data-downgrade' not in page
    assert 'data-next-term' in page
    assert service.effective(user).tier == 'premium'  # the current term is untouched
    assert service.included_left(user) == (PREMIUM_CASES, PREMIUM_CASES)
    # The renewal on `ends_on`: an Advanced order, a year upfront, at its catalogue price.
    ends_on = today()
    end_on(user, ends_on)
    assert service.renew_due(ends_on) == {'paid': 1}
    order = latest_order(user)
    assert line_of(order) == (ADVANCED, 'upfront', Decimal('600.00'))
    assert (order.state, order.actor_type, order.total) == ('paid', 'system', Decimal('726.00'))
    # Paid the day before the new term: Premium to the end of the current one.
    found = record(user)
    started_on = ends_on + DAY
    assert (found.tier, found.renews_as, found.started_on) == ('premium', 'advanced', started_on)
    assert service.effective(user, ends_on).tier == 'premium'
    assert service.included_left(user, ends_on) == (PREMIUM_CASES, PREMIUM_CASES)
    info = service.renewal_info(user)
    assert (info.switches_on, info.can_undo, info.renews_as) == (started_on, False, 'advanced')
    page = html(client.get('/en/upgrade/'))
    assert (f'Your renewal is paid: your subscription is <strong>Advanced</strong> from '
            f'<strong>{shown(started_on)}</strong>') in page
    assert 'data-undo-downgrade' not in page
    with pytest.raises(service.DowngradeRefused) as refused:
        choose(user, on=False)
    assert refused.value.reason == service.DOWNGRADE_RENEWAL_PENDING
    assert service.switch_renewed_terms(ends_on) == 0
    # The new term's first day: Advanced, its row and its included cases.
    assert service.switch_renewed_terms(started_on) == 1
    assert service.switch_renewed_terms(started_on) == 0
    found = record(user)
    assert (found.tier, str(found.subscription_id), found.billing_period, found.renews_as,
            found.auto_renew, found.started_on) == (
        'advanced', ADVANCED, 'upfront', '', True, started_on)
    change = found.changes.order_by('-version').first()
    assert (change.reason, change.actor_type) == ('downgrade', 'system')
    assert service.effective(user, started_on).tier == 'advanced'
    assert service.included_left(user, started_on) == (ADVANCED_CASES, ADVANCED_CASES)
    assert included.term_count(order.pk) == ADVANCED_CASES
    assert send_all('send_renewal_receipt') == [True]
    assert mail.outbox[-1].subject == 'Your MyTreatPlan Advanced subscription is renewed'
    # The next renewal is at Advanced (the choice is done).
    assert service._renewal_row(record(user)).pk == resolver.subscription_by_id(ADVANCED).pk


def test_an_annual_renewal_paid_after_the_end_date_is_advanced_at_once(loaded):
    user = premium(days_left=10)
    choose(user)
    end_on(user, today() - DAY)  # the job missed `ends_on`: the new term starts today
    assert service.renew_due(today()) == {'paid': 1}
    found = record(user)
    assert (found.tier, str(found.subscription_id), found.renews_as, found.started_on) == (
        'advanced', ADVANCED, '', today())
    assert found.changes.order_by('-version').first().reason == 'renewal'
    assert service.switch_renewed_terms(today()) == 0


def test_the_job_moves_a_renewed_record_on_the_new_terms_first_day(loaded, monkeypatch):
    from subscriptions.tests.test_renewals import run_job
    user = premium(days_left=0)
    choose(user)
    assert service.renew_due(today()) == {'paid': 1}
    assert '0 moved to a lower level' in run_job()
    assert record(user).tier == 'premium'
    tomorrow, real = today() + DAY, resolver.today
    monkeypatch.setattr(resolver, 'today', lambda now=None: real(now) if now else tomorrow)
    out = run_job()
    assert 'renewals: none' in out and '1 moved to a lower level' in out
    found = record(user)
    assert (found.tier, found.renews_as, found.started_on) == ('advanced', '', tomorrow)


# --- Monthly downgrade -------------------------------------------------------------------------

def test_a_monthly_premium_set_to_advanced_pays_premium_to_the_end_then_advanced(loaded):
    user = premium(period='monthly')
    choose(user)
    page = html(browser(user).get('/en/upgrade/'))
    assert 'As you chose, your subscription renews as <strong>Advanced</strong>' in page
    for n in range(1, 12):  # months 2 to 12 at Premium's held fee
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
        assert line_of(latest_order(user)) == (PREMIUM, 'monthly', Decimal('120.00'))
        assert record(user).tier == 'premium'
    found = record(user)
    ends_on, renews_on = found.ends_on, found.ends_on + DAY
    assert service.effective(user, ends_on).tier == 'premium'
    # The renewal month: Advanced's monthly price that day; the record Advanced from then.
    assert service.charge_months_due(renews_on) == {'paid': 1}
    order = latest_order(user)
    assert line_of(order) == (ADVANCED, 'monthly', Decimal('60.00'))
    assert order.total == Decimal('72.60')
    found = record(user)
    assert (found.tier, str(found.subscription_id), found.billing_period, found.renews_as,
            found.started_on, found.ends_on) == (
        'advanced', ADVANCED, 'monthly', '', renews_on, ends_on + relativedelta(months=12))
    assert found.changes.order_by('-version').first().reason == 'renewal'
    assert included.term_count(order.pk) == ADVANCED_CASES
    assert service.counting_purchase(user, renews_on) == order.pk
    # The new term's months at Advanced's fee, never Premium's.
    assert service._held_fee(record(user)).amount == Decimal('60.00')
    assert service.charge_months_due(renews_on + relativedelta(months=1)) == {'paid': 1}
    assert line_of(latest_order(user)) == (ADVANCED, 'monthly', Decimal('60.00'))


def test_a_monthly_upgrade_to_premium_then_advanced_for_the_next_term(loaded):
    """Decision 2026-11-30: a doctor who upgraded mid-term (8.8) may choose Advanced; the
    upgrade's held Premium fee never reaches the new term."""
    user = spanish()
    buy(user, 'monthly')
    pay_on_fake(order_of(user), user)
    assert service.upgrade(user, resolver.subscription_by_id(PREMIUM)) is None
    assert refusal(user) is None
    choose(user)
    for n in range(1, 12):
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
    assert line_of(latest_order(user)) == (PREMIUM, 'monthly', Decimal('120.00'))
    renews_on = record(user).ends_on + DAY
    assert service.charge_months_due(renews_on) == {'paid': 1}
    assert line_of(latest_order(user)) == (ADVANCED, 'monthly', Decimal('60.00'))
    found = record(user)
    assert (found.tier, found.renews_as) == ('advanced', '')
    assert service._monthly_upgrade(found) is None
    assert service.charge_months_due(renews_on + relativedelta(months=1)) == {'paid': 1}
    assert latest_order(user).lines.get().list_amount == Decimal('60.00')


def test_an_annual_upgrade_to_premium_may_choose_advanced_for_the_next_term(loaded):
    user = spanish()
    buy(user)
    pay_on_fake(order_of(user), user)
    started_on = today() - relativedelta(months=6)
    service.change(user, expected_version=record(user).version, actor=service.SYSTEM_ACTOR,
                   reason='test', started_on=started_on,
                   ends_on=started_on + relativedelta(months=12) - DAY)
    pay_on_fake(service.upgrade(user, resolver.subscription_by_id(PREMIUM)), user)
    assert record(user).tier == 'premium'
    assert refusal(user) is None
    choose(user)
    # The term's order is the Advanced purchase: no switch is pending (Premium to the end).
    assert service._pending_switch(record(user)) is None
    assert service.switch_renewed_terms(today()) == 0
    assert record(user).tier == 'premium'


# --- Undo --------------------------------------------------------------------------------------

def test_an_undone_downgrade_renews_at_premium(loaded):
    user = premium(days_left=10)
    choose(user)
    client = browser(user)
    response = client.post(DOWNGRADE_URL, {'downgrade': 'off',
                                           'version': record(user).version})
    assert response.status_code == 302 and record(user).renews_as == ''
    assert record(user).changes.order_by('-version').first().reason == 'downgrade'
    page = html(client.get('/en/upgrade/'))
    assert 'Your subscription renews as Premium.' in page
    assert 'data-undo-downgrade' not in page and 'data-downgrade' in page
    end_on(user, today())
    assert service.renew_due(today()) == {'paid': 1}
    assert line_of(latest_order(user)) == (PREMIUM, 'upfront', Decimal('1200.00'))
    assert record(user).tier == 'premium'
    assert service.switch_renewed_terms(today() + DAY) == 0


def test_undo_with_nothing_chosen_and_a_stale_version_change_nothing(loaded):
    user = premium(days_left=10)
    with pytest.raises(service.DowngradeRefused) as refused:
        choose(user, on=False)
    assert refused.value.reason == service.DOWNGRADE_NOT_CHOSEN
    version = record(user).version
    choose(user)
    client = browser(user)
    page = html(client.post(DOWNGRADE_URL, {'downgrade': 'off', 'version': version},
                            follow=True))
    assert 'Your subscription changed meanwhile' in page and record(user).renews_as
    page = html(client.post(DOWNGRADE_URL, {'downgrade': 'on',
                                            'version': record(user).version}, follow=True))
    assert 'You have already chosen this level for your renewal.' in page


# --- Renew now ---------------------------------------------------------------------------------

def test_renew_now_with_a_downgrade_renews_at_advanced(loaded):
    user = premium(days_left=20)
    ends_on = record(user).ends_on
    choose(user)
    client = browser(user)
    page = html(client.get('/en/upgrade/'))
    assert 'data-renew-now' in page
    page = html(client.get(PREMIUM_URL))
    assert 'Renew Advanced' in page and '600.00 EUR for a year, paid upfront' in page
    response = client.post(PREMIUM_URL, {'period': 'upfront'})
    order = latest_order(user)
    assert response.url == f'/en/checkout/{order.pk}/'
    assert line_of(order) == (ADVANCED, 'upfront', Decimal('600.00'))
    with pytest.raises(service.DowngradeRefused):  # the renewal order is open
        choose(user, on=False)
    pay_on_fake(order, user)
    found = record(user)
    started_on = ends_on + DAY
    assert (found.tier, found.started_on, found.renews_as) == ('premium', started_on,
                                                              'advanced')
    assert service.effective(user).tier == 'premium'
    assert service.renewal_info(user).switches_on == started_on
    assert service.renew_due(ends_on) == {} and service.drop_unrenewed(started_on) == 0
    assert service.switch_renewed_terms(started_on) == 1
    found = record(user)
    assert (found.tier, str(found.subscription_id)) == ('advanced', ADVANCED)
    assert found.changes.filter(reason='renewal').get().actor_type == 'doctor'


# --- Downgrade and auto-renew off ----------------------------------------------------------------

def test_auto_renew_off_wins_over_a_downgrade_basic_after_the_end(loaded):
    user = premium(days_left=0)
    choose(user)
    service.set_auto_renew(user, False, expected_version=record(user).version)
    page = html(browser(user).get('/en/upgrade/'))
    assert 'data-next-term' not in page and 'data-undo-downgrade' not in page
    assert 'data-next-level' not in page and 'data-cancel-warning' in page
    assert service.renewal_info(user).can_undo is False
    assert service.renew_due(today()) == {} and orders(user) == 1
    assert service.drop_unrenewed(today()) == 0
    assert service.drop_unrenewed(today() + DAY) == 1
    found = record(user)
    assert (found.tier, found.renews_as, found.billing_period) == ('basic', '', '')
    assert queued('send_subscription_ended') == [[str(found.pk), today().isoformat()]]


# --- Not eligible --------------------------------------------------------------------------------

def no_button(user):
    page = html(browser(user).get('/en/upgrade/'))
    assert 'data-downgrade' not in page
    return page


def test_basic_advanced_and_manual_doctors_are_refused_and_see_no_button(loaded):
    basic = spanish()
    assert refusal(basic) == service.DOWNGRADE_NOT_ELIGIBLE
    with pytest.raises(service.DowngradeRefused):
        choose(basic)
    no_button(basic)
    advanced = spanish('ada@example.com')
    buy(advanced)
    pay_on_fake(order_of(advanced), advanced)
    assert refusal(advanced) == service.DOWNGRADE_NOT_ELIGIBLE
    no_button(advanced)
    page = html(browser(advanced).post(DOWNGRADE_URL, {
        'downgrade': 'on', 'version': record(advanced).version}, follow=True))
    assert 'Your subscription cannot be changed online now. Please contact us.' in page
    assert record(advanced).renews_as == ''
    manual = spanish('max@example.com')
    service.assign_manual(manual, resolver.subscription_by_id(MANUAL),
                          expected_version=record(manual).version,
                          actor=service.admin_actor(ADA))
    assert refusal(manual) == service.DOWNGRADE_NOT_ELIGIBLE
    with pytest.raises(service.DowngradeRefused):
        choose(manual)


def test_a_premium_record_without_a_running_term_is_refused(loaded):
    user = spanish()
    service.change(user, expected_version=1, actor=service.SYSTEM_ACTOR, reason='test',
                   tier='premium', subscription_id=PREMIUM, billing_period='upfront')
    assert refusal(user) == service.DOWNGRADE_NOT_ELIGIBLE
    with pytest.raises(service.ChangeRefused):  # only a standard Premium renews as Advanced
        service.change(spanish('o@example.com'), expected_version=1,
                       actor=service.SYSTEM_ACTOR, reason='test', renews_as='advanced')


def test_advanced_not_sold_for_the_period_is_refused(admin, fake_on, redsys_on):
    from subscriptions.tests.test_renewals import section as renewals_section
    assert pull(admin, 1, section(), vouchers=VOUCHERS) == ('applied', 1)
    user = premium(days_left=40)
    data = renewals_section(advanced_active=False)
    assert pull(admin, 2, data, vouchers=VOUCHERS) == ('applied', 2)
    assert refusal(user) == service.DOWNGRADE_NOT_SOLD
    no_button(user)
    with pytest.raises(service.DowngradeRefused) as refused:
        choose(user)
    assert refused.value.reason == service.DOWNGRADE_NOT_SOLD


def test_a_downgrade_whose_advanced_stops_selling_is_not_renewed(loaded, sentry):
    user = premium(days_left=1)
    choose(user)
    data = section()
    for row in data['subscriptions']:
        if row['id'] == ADVANCED:
            row['active'] = False
    assert pull(loaded, 2, data, vouchers=VOUCHERS) == ('applied', 2)
    info = service.renewal_info(user)
    assert (info.sold, info.can_undo, info.price) == (False, True, None)
    page = html(browser(user).get('/en/upgrade/'))
    assert 'no longer offered' in page and 'data-undo-downgrade' in page
    assert service.due_reminders(today()) == 0
    end_on(user, today())
    assert service.renew_due(today()) == {'not_sold': 1} and orders(user) == 1
    assert service.renewal_info(user).can_undo is False  # the term ends: Basic after it
    assert service.drop_unrenewed(today() + DAY) == 1
    assert record(user).tier == 'basic'


def test_a_past_due_monthly_premium_is_refused(loaded):
    user = premium(period='monthly')
    service.change(user, expected_version=record(user).version, actor=service.SYSTEM_ACTOR,
                   reason='test', status='past_due')
    assert refusal(user) == service.DOWNGRADE_PAST_DUE
    page = no_button(user)
    assert 'data-renewal' in page
    page = html(browser(user).post(DOWNGRADE_URL, {
        'downgrade': 'on', 'version': record(user).version}, follow=True))
    assert 'Your last monthly payment is overdue.' in page


def test_a_renewal_order_open_locks_the_choice(loaded):
    user = premium(days_left=0)
    fake.decline_next_charge('0190')
    assert service.renew_due(today()) == {'declined': 1}
    assert refusal(user) == service.DOWNGRADE_RENEWAL_PENDING
    no_button(user)


def test_a_monthly_renewal_month_attempted_locks_the_choice(loaded):
    user = premium(period='monthly')
    choose(user)
    for n in range(1, 12):
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
    renews_on = record(user).ends_on + DAY
    fake.decline_next_charge('0190')
    assert service.charge_months_due(renews_on) == {'declined': 1}
    assert line_of(latest_order(user)) == (ADVANCED, 'monthly', Decimal('60.00'))
    assert service.renewal_info(user, renews_on).can_undo is False
    # Retried at Advanced, then the record is Advanced.
    assert service.charge_months_due(renews_on + DAY) == {'paid': 1}
    assert record(user).tier == 'advanced'


# --- Reminder ------------------------------------------------------------------------------------

def test_the_reminder_names_the_next_level_and_its_price(loaded):
    user = premium(days_left=30)
    choose(user)
    assert service.due_reminders(today()) == 1
    assert send_all('send_renewal_reminder') == [True]
    body = mail.outbox[-1].body
    assert 'Your MyTreatPlan Premium subscription, paid a year upfront' in body
    assert 'As you chose, it renews as Advanced, at the price below.' in body
    assert 'Level: Advanced' in body and '600.00 EUR for a year, paid upfront' in body


def test_the_monthly_reminder_names_the_next_level_and_its_monthly_price(loaded):
    user = premium(period='monthly')
    choose(user)
    renews_on = record(user).ends_on + DAY
    assert service.due_reminders(renews_on - timedelta(days=30)) == 1
    assert send_all('send_renewal_reminder') == [True]
    body = mail.outbox[-1].body
    assert 'it renews as Advanced' in body and '60.00 EUR per month' in body


# --- Cancelling: auto-renew off ------------------------------------------------------------------

def test_cancelling_an_annual_subscription_warns_keeps_the_level_then_basic_and_emails(
        loaded):
    user = premium(days_left=40)
    ends_on = record(user).ends_on
    client = browser(user)
    page = html(client.get('/en/upgrade/'))
    warning = (f'You will have to renew your subscription by hand, or it ends on '
               f'<strong>{shown(ends_on)}</strong> and your account moves to Basic.')
    assert 'data-cancel-note' in page and warning in page
    assert 'data-opens-dialog="auto-renew-off"' in page and 'data-cancel-confirm' in page
    client.post('/en/upgrade/auto-renew/', {'auto_renew': 'off',
                                            'version': record(user).version})
    page = html(client.get('/en/upgrade/'))
    assert 'data-cancel-warning' in page and warning in page
    assert 'data-cancel-confirm' not in page
    end_on(user, today())
    ends_on = today()
    assert service.renew_due(ends_on) == {} and orders(user) == 1
    assert service.drop_unrenewed(ends_on) == 0
    assert service.effective(user, ends_on).tier == 'premium'
    assert service.drop_unrenewed(ends_on + DAY) == 1
    assert service.effective(user, ends_on + DAY).tier == 'basic'
    found = record(user)
    assert queued('send_subscription_ended') == [[str(found.pk), ends_on.isoformat()]]
    assert not queued('send_month_ended')
    assert send_all('send_subscription_ended') == [True]
    message = mail.outbox[-1]
    assert message.subject == 'Your MyTreatPlan Premium subscription has ended'
    assert (f'was not renewed, so it ended on {shown(ends_on)}, and your account is on Basic '
            f'from {shown(ends_on + DAY)}') in message.body
    assert send_all('send_subscription_ended') == [False]  # once per record and term
    assert service.drop_unrenewed(ends_on + 2 * DAY) == 0


def test_cancelling_a_monthly_subscription_charges_to_month_12_then_basic_and_emails(
        loaded):
    user = premium(period='monthly')
    ends_on = record(user).ends_on
    client = browser(user)
    page = html(client.get('/en/upgrade/'))
    warning = (f'Turn automatic renewal back on before <strong>{shown(ends_on)}</strong>, '
               f'or your subscription ends then and your account moves to Basic.')
    assert warning in page and 'data-cancel-note' in page
    service.set_auto_renew(user, False, expected_version=record(user).version)
    page = html(client.get('/en/upgrade/'))
    assert 'data-cancel-warning' in page and warning in page
    for n in range(1, 12):  # still charged to month 12
        assert service.charge_months_due(month(user, n)) == {'paid': 1}
    assert orders(user) == 12
    assert service.charge_months_due(ends_on + DAY) == {} and orders(user) == 12
    assert service.drop_unrenewed(ends_on) == 0
    assert service.drop_unrenewed(ends_on + DAY) == 1
    found = record(user)
    assert (found.tier, found.billing_period) == ('basic', '')
    assert queued('send_subscription_ended') == [[str(found.pk), ends_on.isoformat()]]
    assert not queued('send_month_ended')
    assert send_all('send_subscription_ended') == [True]
    assert mail.outbox[-1].subject == 'Your MyTreatPlan Premium subscription has ended'


def test_a_drop_for_an_unpaid_renewal_sends_no_ended_email(loaded):
    user = premium(days_left=0)
    fake.decline_next_charge('0190')
    assert service.renew_due(today()) == {'declined': 1}
    assert service.drop_unrenewed(today() + DAY) == 1
    assert record(user).tier == 'basic' and not queued('send_subscription_ended')


def test_the_spanish_texts_are_translated():
    with translation.override('es'):
        for text in ('Switch to %(name)s at renewal', 'If you turn off automatic renewal:',
                     'Turn off automatic renewal?', 'Keep automatic renewal',
                     'Your level from your renewal',
                     'There is no change of level to undo.',
                     'You have already chosen this level for your renewal.'):
            assert gettext(text) != text, text
