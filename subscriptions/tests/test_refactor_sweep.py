"""The refactor sweep of epic-subscriptions (ticket 12, user decisions 2026-12-01): one test (or
more) per row of the plan's matrix. An annual renewal paid but refused by the record is
refunded in full after commit (`subscriptions.tasks.refund_renewal`: system actor, reason
`error`, credit note) and the doctor is emailed; "Renew now" after a chosen downgrade links to
the level of the next term; a drifted held row is logged once per record and day; the purchase
email says how to turn automatic renewal off. The renewal payments run outside any
transaction, so these tests commit for real. The invoice PDF is mocked."""
import logging
import re
from datetime import timedelta

import pytest
from django.core import mail
from django.core.cache import cache
from django.db import transaction

from accounts.models import Profile
from catalogue import resolver
from integration.tests.snapshot_rows import pull
from payments import fake, gateways
from payments.models import Order, Refund
from payments.tests.conftest import country_map, fake_on  # noqa: F401
from payments.tests.test_redsys import SITE, redsys_on, sentry  # noqa: F401
from subscriptions import service, tasks
from subscriptions.tests.helpers import MANUAL
from subscriptions.tests.test_downgrade import choose, premium
from subscriptions.tests.test_purchase import (ADVANCED_URL, PREMIUM_URL, browser,  # noqa: F401
                                               buy, fake_pdf, html, order_of, pay_on_fake,
                                               spanish)
from subscriptions.tests.test_renewals import (VOUCHERS, annual, end_on, loaded,  # noqa: F401
                                               queued, record, renewal_order, section, today)
from subscriptions.tests.test_upgrade_midterm import loaded as midterm_loaded  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('clear_cache', 'portal_urls')]

DAY = timedelta(days=1)


def refused_renewal(user):
    """The doctor's open renewal order (the saved card declined), paid after the record's term
    moved: `_renew` refuses it, the payment is kept. Returns the paid order."""
    fake.decline_next_charge('0190')
    assert service.renew_due(today()) == {'declined': 1}
    order = renewal_order(user)
    assert order.state == 'pending_payment'
    end_on(user, today() + 5 * DAY)  # the term the order renews is no longer the record's
    return pay_on_fake(order, user)


def refused_renewal_of_a_manual_record(user):
    """As `refused_renewal`, but staff made the record manual (the system actor, so that the
    open order is left) before the doctor paid."""
    fake.decline_next_charge('0190')
    assert service.renew_due(today()) == {'declined': 1}
    order = renewal_order(user)
    found = record(user)
    service.change(user, expected_version=found.version, actor=service.SYSTEM_ACTOR,
                   reason='test', manual=True, subscription_id=MANUAL,
                   tier=resolver.subscription_by_id(MANUAL).tier)
    assert record(user).manual
    return pay_on_fake(order, user)


def refund_args(order):
    return [str(order.pk)]


# --- Paid but not renewed ------------------------------------------------------------------

def test_a_renewal_the_record_refuses_is_refunded_after_commit_and_the_doctor_told(
        loaded, sentry):  # noqa: F811
    user = annual()
    order = refused_renewal(user)
    before = record(user).business_values(), record(user).version
    assert order.state == 'paid'  # the payment's own transaction never refunds
    assert not Refund.objects.exists()
    assert queued('refund_renewal') == [refund_args(order)]
    assert sentry == [f'subscription purchase renewal record cannot take it: order {order.pk}']
    assert tasks.refund_renewal.call(str(order.pk)) is True
    order.refresh_from_db()
    assert order.state == 'refunded'
    refund = Refund.objects.get()
    assert (refund.state, refund.reason, refund.actor_type, refund.amount) == (
        'done', 'error', 'system', order.total)
    assert refund.credit_note_id is not None
    assert (record(user).business_values(), record(user).version) == before
    (message,) = mail.outbox
    assert message.to == [user.email]
    assert message.subject == 'We could not renew your MyTreatPlan Advanced subscription'
    assert order.reference in message.body and f'{order.total} {order.currency}' in message.body
    assert 'refunded it in full' in message.body and '/en/upgrade/' in message.body


def test_a_renewal_paid_for_a_record_made_manual_meanwhile_is_refunded_and_left_alone(
        loaded, sentry):  # noqa: F811
    user = annual()
    order = refused_renewal_of_a_manual_record(user)
    before = record(user).business_values(), record(user).version
    assert order.state == 'paid' and queued('refund_renewal') == [refund_args(order)]
    assert sentry == [f'subscription purchase renewal record cannot take it: order {order.pk}']
    assert tasks.refund_renewal.call(str(order.pk)) is True
    assert Order.objects.get(pk=order.pk).state == 'refunded'
    assert Refund.objects.get().state == 'done'
    assert mail.outbox[-1].subject == 'We could not renew your MyTreatPlan Advanced subscription'
    assert record(user).manual
    assert (record(user).business_values(), record(user).version) == before


def test_the_refund_email_is_in_the_doctors_language(loaded):  # noqa: F811
    user = annual()
    Profile.objects.create(user=user, language='es')
    order = refused_renewal(user)
    assert tasks.refund_renewal.call(str(order.pk)) is True
    message = mail.outbox[-1]
    assert message.subject == 'No hemos podido renovar su suscripción MyTreatPlan Advanced'
    assert 'reembolsado' in message.body and '/es/upgrade/' in message.body


def test_a_replay_refunds_and_emails_once(loaded):  # noqa: F811
    user = annual()
    order = refused_renewal(user)
    with transaction.atomic():  # `paid` delivered again: refused again, a second task
        assert service.activate(order) is None
    assert [tasks.refund_renewal.call(*args) for args in queued('refund_renewal')] == [True,
                                                                                       False]
    assert tasks.refund_renewal.call(str(order.pk)) is False
    assert Refund.objects.count() == 1 and len(mail.outbox) == 1
    assert Order.objects.get(pk=order.pk).state == 'refunded'


def test_a_gateway_with_no_usable_answer_leaves_the_refund_needing_attention(
        loaded, sentry, monkeypatch):  # noqa: F811
    user = annual()
    order = refused_renewal(user)
    adapter = gateways.adapter('fake')

    def silent(payment, amount):
        raise gateways.GatewayUnknown('no answer')

    monkeypatch.setitem(gateways._registry, 'fake', gateways.Adapter(
        **{**adapter.__dict__, 'refund': silent}))
    assert tasks.refund_renewal.call(str(order.pk)) is False
    assert Refund.objects.get().state == 'needs_attention'
    assert Order.objects.get(pk=order.pk).state == 'paid' and not mail.outbox
    assert f'payment refund has no usable gateway answer: order {order.pk}' in sentry
    assert tasks.refund_renewal.call(str(order.pk)) is None  # blocked: logged, no second refund
    assert Refund.objects.count() == 1


def test_an_email_failure_after_the_refund_is_logged_as_an_email_not_sent(
        loaded, monkeypatch, caplog):  # noqa: F811
    user = annual()
    order = refused_renewal(user)

    def broken(*args, **kwargs):
        raise RuntimeError('smtp down')

    monkeypatch.setattr(tasks.emails, 'build_renewal_refunded', broken)
    with caplog.at_level(logging.ERROR, logger='subscriptions.tasks'):
        assert tasks.refund_renewal.call(str(order.pk)) is True
    assert Order.objects.get(pk=order.pk).state == 'refunded'
    assert (f'subscription renewal refund email not sent: order {order.pk} (RuntimeError)'
            in caplog.text)
    assert 'refund failed' not in caplog.text and not mail.outbox


def test_a_refund_failure_never_touches_the_record(loaded, monkeypatch, caplog):  # noqa: F811
    user = annual()
    order = refused_renewal(user)
    before = record(user).business_values(), record(user).version

    def refuse(*args, **kwargs):
        raise gateways.GatewayError('refused')

    adapter = gateways.adapter('fake')
    monkeypatch.setitem(gateways._registry, 'fake', gateways.Adapter(
        **{**adapter.__dict__, 'refund': refuse}))
    with caplog.at_level(logging.ERROR, logger='subscriptions.tasks'):
        assert tasks.refund_renewal.call(str(order.pk)) is None
    assert f'subscription renewal refund failed: order {order.pk} (RefundFailed)' in caplog.text
    assert (record(user).business_values(), record(user).version) == before
    assert Order.objects.get(pk=order.pk).state == 'paid' and not mail.outbox


def test_the_refund_never_runs_inside_the_payments_transaction(loaded):  # noqa: F811
    user = annual()
    order = refused_renewal(user)
    with transaction.atomic():
        assert tasks.refund_renewal.call(str(order.pk)) is None  # `InsideTransaction`, logged
    assert not Refund.objects.exists()


def test_a_renewal_that_is_applied_is_not_refunded(loaded):  # noqa: F811
    user = annual()
    assert service.renew_due(today()) == {'paid': 1}
    assert queued('refund_renewal') == []
    assert Order.objects.get(pk=renewal_order(user).pk).state == 'paid'
    assert not Refund.objects.exists()


# --- Drift logged once per record and day --------------------------------------------------

def drifted(admin):
    user = annual()
    assert pull(admin, 2, section(advanced=False), vouchers=VOUCHERS) == ('applied', 2)
    return user


def drift_lines(caplog):
    return [line for line in caplog.messages if 'is not in the catalogue' in line]


def test_a_drifted_held_row_is_logged_once_per_record_and_day(loaded, caplog):  # noqa: F811
    user = drifted(loaded)
    with caplog.at_level(logging.ERROR, logger='subscriptions.service'):
        for _view in range(5):
            service.effective(user, today())
        assert len(drift_lines(caplog)) == 1
        assert str(record(user).pk) in drift_lines(caplog)[0]
        service.effective(user, today() + DAY)  # the next day: again
        assert len(drift_lines(caplog)) == 2


def test_a_drifted_row_is_logged_every_time_when_the_cache_is_unavailable(
        loaded, caplog, monkeypatch):  # noqa: F811
    user = drifted(loaded)

    def down(*args, **kwargs):
        raise RuntimeError('cache down')

    monkeypatch.setattr(cache, 'add', down)
    with caplog.at_level(logging.ERROR, logger='subscriptions.service'):
        for _view in range(3):
            service.effective(user, today())
    assert len(drift_lines(caplog)) == 3


# --- Renew now after a chosen downgrade ------------------------------------------------------

def test_renew_now_after_a_downgrade_links_to_the_renewal_level(midterm_loaded):  # noqa: F811
    user = premium(days_left=20)
    choose(user)
    client = browser(user)
    link = re.search(r'href="([^"]+)"[^>]*data-renew-now', html(client.get('/en/upgrade/')))
    assert link and link.group(1) == ADVANCED_URL
    for url in (ADVANCED_URL, PREMIUM_URL):  # the held level's URL opens the same page
        page = html(client.get(url))
        assert 'Renew Advanced' in page and '600.00 EUR for a year, paid upfront' in page


def test_renew_now_without_a_downgrade_links_to_the_held_level(midterm_loaded):  # noqa: F811
    user = premium(days_left=20)
    link = re.search(r'href="([^"]+)"[^>]*data-renew-now',
                     html(browser(user).get('/en/upgrade/')))
    assert link and link.group(1) == PREMIUM_URL


# --- The purchase email's cancel wording -------------------------------------------------------

@pytest.mark.parametrize('language,says,never', [
    ('en', 'choose "Turn off automatic renewal" on your subscription levels:',
     'please contact us'),
    ('es', 'elija «Desactivar la renovación automática» en sus niveles de suscripción:',
     'póngase en contacto'),
])
def test_the_purchase_email_says_to_turn_automatic_renewal_off_on_the_upgrade_screen(
        loaded, language, says, never):  # noqa: F811
    user = spanish()
    Profile.objects.create(user=user, language=language)
    buy(user)
    order = pay_on_fake(order_of(user), user)
    assert tasks.send_purchase_email.call(str(order.pk)) is True
    body = mail.outbox[-1].body
    assert says in body and f'{SITE}/{language}/upgrade/' in body
    assert never not in body and 'To cancel your subscription' not in body
