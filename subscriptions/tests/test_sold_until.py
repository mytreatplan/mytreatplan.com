"""The last day of sale of a subscription (epic-catalogue story 5.18, mytp-core 0.42.0): a row
past its `sold_until` behaves exactly like a deactivated one, and one test (or more) per row
of the plan's matrix: the upgrade screen, purchase, mid-term upgrade, "Renew now" and the
downgrade choice refused; an annual holder not renewed (`NOT_SOLD`); a monthly commitment
charged to month 12 at its held fee and then not renewed; a future date still sold; an empty
date unchanged; a manual row past its date not assigned. The renewal charges run outside any
transaction, so these tests commit for real."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core import mail

from catalogue import pricing, resolver
from catalogue.models import Subscription
from integration.tests.snapshot_rows import ADA, pull
from payments.models import Order
from payments.tests.conftest import country_map, fake_on  # noqa: F401
from payments.tests.test_redsys import redsys_on, sentry  # noqa: F401
from subscriptions import service
from subscriptions.models import DoctorSubscription
from subscriptions.tests.helpers import ADVANCED, MANUAL, PREMIUM
from subscriptions.tests.test_downgrade import choose
from subscriptions.tests.test_downgrade import premium as premium_holder
from subscriptions.tests.test_monthly import month, monthly, orders, pay_months
from subscriptions.tests.test_purchase import (ADVANCED_URL, PREMIUM_URL,  # noqa: F401
                                               browser, buy, fake_pdf, html, spanish)
from subscriptions.tests.test_renewals import (VOUCHERS, annual, queued,  # noqa: F401
                                               send_all)
from subscriptions.tests.test_renewals import section as renewals_section
from subscriptions.tests.test_upgrade_midterm import monthly as monthly_advanced  # noqa: F401
from subscriptions.tests.test_upgrade_midterm import refusal as upgrade_refusal
from subscriptions.tests.test_upgrade_midterm import section as upgrade_section

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('clear_cache', 'portal_urls')]

DAY = timedelta(days=1)


def today():
    return resolver.today()


def record(user):
    return service.record_of(user)


def dated(data, *ids, until):
    """`data` with `sold_until` (a day, or None to leave it out) on the standard or manual
    rows `ids`."""
    for row in data['subscriptions'] + data.get('manual_subscriptions', []):
        if row['id'] in ids:
            if until is None:
                row.pop('sold_until', None)
            else:
                row['sold_until'] = until.isoformat()
    return data


def row(id_):
    return resolver.subscription_by_id(id_)


def sold(id_):
    found = row(id_)
    return pricing.subscription_sold(found, resolver.subscription_rule(found))


# --- The column and the test ---------------------------------------------------------------

def test_the_applier_stores_the_date_and_a_snapshot_without_it_leaves_it_empty(
        admin, fake_on):
    assert pull(admin, 1, dated(renewals_section(), ADVANCED, MANUAL, until=today()),
                vouchers=VOUCHERS) == ('applied', 1)
    assert row(ADVANCED).sold_until == today() and row(MANUAL).sold_until == today()
    assert row(PREMIUM).sold_until is None
    assert pull(admin, 2, renewals_section(), vouchers=VOUCHERS) == ('applied', 2)
    assert row(ADVANCED).sold_until is None and sold(ADVANCED)


def test_sold_on_is_inclusive_and_open_without_a_date():
    row_ = Subscription(sold_until=None)
    assert row_.sold_on(today()) and row_.sold_on(today() + 400 * DAY)
    row_ = Subscription(sold_until=today())
    assert row_.sold_on(today() - DAY) and row_.sold_on(today())
    assert not row_.sold_on(today() + DAY)


def test_a_future_date_and_today_are_still_sold_and_yesterday_is_not(admin, fake_on):
    for version, until, expected in ((1, today() + 30 * DAY, True), (2, today(), True),
                                     (3, today() - DAY, False), (4, None, True)):
        assert pull(admin, version, dated(renewals_section(), ADVANCED, until=until),
                    vouchers=VOUCHERS) == ('applied', version)
        assert sold(ADVANCED) is expected


# --- Sold until reached: the screen and the purchase ---------------------------------------

def test_the_upgrade_screen_hides_the_level_and_a_purchase_is_refused(admin, fake_on,
                                                                    redsys_on):
    assert pull(admin, 1, renewals_section(), vouchers=VOUCHERS) == ('applied', 1)
    user = spanish()
    assert ADVANCED_URL in html(browser(user).get('/en/upgrade/'))
    assert pull(admin, 2, dated(renewals_section(), ADVANCED, until=today() - DAY),
                vouchers=VOUCHERS) == ('applied', 2)
    page = html(browser(user).get('/en/upgrade/'))
    assert ADVANCED_URL not in page and PREMIUM_URL in page
    buy(user)
    assert orders(user) == 0 and record(user).tier == 'basic'
    options = service.upgrade_options(user)
    assert ADVANCED not in {str(level.subscription.pk) for level in options.levels}


# --- Mid-term upgrade and the downgrade choice ---------------------------------------------

def test_a_mid_term_upgrade_to_a_level_past_its_date_is_refused(admin, fake_on, redsys_on):
    assert pull(admin, 1, upgrade_section(), vouchers=VOUCHERS) == ('applied', 1)
    user = monthly_advanced()
    service.upgrade_quote(user)  # eligible while the row is sold: no refusal
    assert pull(admin, 2, dated(upgrade_section(), PREMIUM, until=today()),
                vouchers=VOUCHERS) == ('applied', 2)
    service.upgrade_quote(user)  # the last day is still sold
    assert pull(admin, 3, dated(upgrade_section(), PREMIUM, until=today() - DAY),
                vouchers=VOUCHERS) == ('applied', 3)
    assert upgrade_refusal(user).reason == service.UPGRADE_NOT_SOLD
    assert 'data-upgrade' not in html(browser(user).get('/en/upgrade/'))
    with pytest.raises(service.UpgradeRefused):
        service.upgrade(user, row(PREMIUM))


def test_the_downgrade_choice_is_refused_when_advanced_is_past_its_date(admin, fake_on,
                                                                      redsys_on):
    assert pull(admin, 1, upgrade_section(), vouchers=VOUCHERS) == ('applied', 1)
    user = premium_holder(days_left=40)
    assert service.downgrade_refusal(user) is None
    assert pull(admin, 2, dated(renewals_section(), ADVANCED, until=today() - DAY),
                vouchers=VOUCHERS) == ('applied', 2)
    assert service.downgrade_refusal(user) == service.DOWNGRADE_NOT_SOLD
    with pytest.raises(service.DowngradeRefused):
        choose(user)


# --- Renewals --------------------------------------------------------------------------------

@pytest.fixture
def loaded(admin, fake_on, redsys_on):
    assert pull(admin, 1, renewals_section(), vouchers=VOUCHERS) == ('applied', 1)
    return admin


def test_an_annual_holder_is_not_renewed_and_cannot_renew_now_then_basic(loaded, sentry):
    user = annual(days_left=20)
    found = record(user)
    assert service.renewal_info(user).can_renew_now
    assert pull(loaded, 2, dated(renewals_section(), ADVANCED, until=today() - DAY),
                vouchers=VOUCHERS) == ('applied', 2)
    # The holder keeps it to `ends_on`; "Renew now" is gone and refused.
    assert service.effective(user).tier == 'advanced'
    info = service.renewal_info(user)
    assert info.sold is False and info.can_renew_now is False
    assert 'data-renew-now' not in html(browser(user).get('/en/upgrade/'))
    with pytest.raises(pricing.OrderRefused):
        service.renew_now(user)
    # The job: not renewed (`NOT_SOLD`), the doctor told, Basic after `ends_on`.
    assert service.renew_due(found.ends_on) == {'not_sold': 1}
    assert orders(user) == 1
    assert send_all('send_renewal_link') == [True]
    assert 'cannot be renewed' in mail.outbox[-1].body
    assert service.drop_unrenewed(found.ends_on) == 0
    assert service.drop_unrenewed(found.ends_on + DAY) == 1
    assert record(user).tier == 'basic'


def test_a_future_date_does_not_stop_the_renewal(loaded):
    user = annual(days_left=0)
    assert pull(loaded, 2, dated(renewals_section(), ADVANCED, until=today() + 30 * DAY),
                vouchers=VOUCHERS) == ('applied', 2)
    assert service.renewal_info(user).sold is True
    assert 'not_sold' not in service.renew_due(today())
    assert orders(user) == 2  # the renewal order was made


def test_a_monthly_commitment_is_charged_to_month_12_at_its_held_fee_then_not_renewed(
        loaded):
    user = monthly()
    found = record(user)
    ends_on, renews_on = found.ends_on, found.ends_on + DAY
    assert pull(loaded, 2, dated(renewals_section(), ADVANCED, until=today() - DAY),
                vouchers=VOUCHERS) == ('applied', 2)
    info = service.renewal_info(user)
    assert (info.sold, info.drop_on, info.next_charge_on) == (False, renews_on,
                                                              month(user, 1))
    pay_months(user)  # months 2-12 at the held fee, though the row is no longer sold
    assert orders(user) == 12
    assert {order.net_total for order in Order.objects.filter(user=user)} == {
        Decimal('60.00')}
    assert service.charge_months_due(renews_on) == {}
    assert service.drop_unrenewed(renews_on) == 1
    assert record(user).tier == 'basic' and orders(user) == 12


# --- Manual rows -----------------------------------------------------------------------------

def test_a_manual_row_past_its_date_is_not_assigned(loaded):
    user = spanish()
    admin_actor = service.admin_actor(ADA)
    assert pull(loaded, 2, dated(renewals_section(), MANUAL, until=today() - DAY),
                vouchers=VOUCHERS) == ('applied', 2)
    with pytest.raises(service.ChangeRefused):
        service.assign_manual(user, row(MANUAL), expected_version=record(user).version,
                              actor=admin_actor)
    assert not DoctorSubscription.objects.filter(doctor=user, manual=True).exists()
    # Today is the last day: still assigned.
    assert pull(loaded, 3, dated(renewals_section(), MANUAL, until=today()),
                vouchers=VOUCHERS) == ('applied', 3)
    found = service.assign_manual(user, row(MANUAL), expected_version=record(user).version,
                                  actor=admin_actor)
    assert found.manual and found.tier == 'premium'
