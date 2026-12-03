"""Manual subscriptions on the portal (epic-subscriptions 8.10, user decisions 2026-11-30): staff
assign a manual catalogue subscription (`service.assign_manual`) or end it (`service.end_manual`)
and the doctor's `client.updated` carries the subscription block. One test (or more) per row of
the plan's matrix: assigning over a paid annual or monthly subscription (its open orders are
cancelled, no more charges), with an end date (Basic the day after, the "subscription ended" email
once), replacing a manual one, ending now (no email), and the included cases (the row's own number
per rolling 12 months, `manual_term` grants; the use of one sends the block again). The renewal
charges run outside any transaction, so these tests commit for real. The emails are queued after
commit and sent here by hand (`subscriptions.tasks`). On the fake gateway; the invoice PDF is
mocked."""
from datetime import timedelta

import pytest
from dateutil.relativedelta import relativedelta
from django.core import mail
from django.utils import translation

from catalogue import resolver
from integration.models import OutboxEvent
from integration.tests.snapshot_rows import ADA, pull
from mytp_core.contracts import ClientUpdatedReader
from payments.models import Order, SavedCard
from payments.tests.conftest import country_map, fake_on  # noqa: F401
from payments.tests.test_redsys import redsys_on, sentry  # noqa: F401
from subscriptions import included, service
from subscriptions.models import CaseGrant, SubscriptionChange
from subscriptions.tests.helpers import ADVANCED, MANUAL, doctor
from subscriptions.tests.test_included_cases import (included_lines, new, pay,  # noqa: F401
                                                     uses)
from subscriptions.tests.test_monthly import month, monthly
from subscriptions.tests.test_purchase import fake_pdf, spanish  # noqa: F401
from subscriptions.tests.test_renewals import VOUCHERS, annual, queued, run_job, send_all
from subscriptions.tests.test_renewals import section as renewals_section

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('clear_cache', 'portal_urls')]

DAY = timedelta(days=1)
ADMIN = service.admin_actor(ADA)
MANUAL_CASES = 6


def section():
    """The renewals tests' catalogue with the manual Ormco including 6 TPS branded cases."""
    data = renewals_section()
    data['manual_subscriptions'][0]['included_cases'] = {'tps_branded': MANUAL_CASES}
    return data


@pytest.fixture
def loaded(admin, fake_on, redsys_on):
    assert pull(admin, 1, section(), vouchers=VOUCHERS) == ('applied', 1)
    return admin


@pytest.fixture
def on_day(monkeypatch):
    def set_day(day):
        monkeypatch.setattr('catalogue.resolver.today', lambda now=None: day)
    return set_day


def today():
    return resolver.today()


def record(user):
    return service.record_of(user)


def ormco():
    return resolver.subscription_by_id(MANUAL)


def assign(user, ends_on=None, **more):
    return service.assign_manual(user, ormco(), expected_version=record(user).version,
                                 actor=ADMIN, ends_on=ends_on, **more)


def block(user):
    """The subscription block of the doctor's latest `client.updated`."""
    event = OutboxEvent.objects.filter(aggregate_id=user.uid,
                                       type='client.updated').latest('id')
    return ClientUpdatedReader.model_validate(event.payload).subscription


def grants(user):
    return list(CaseGrant.objects.filter(doctor_uid=user.uid).order_by('created_at', 'id'))


# --- Assign over a paid subscription ------------------------------------------------------

def test_assigning_over_a_paid_annual_subscription(loaded):
    user = annual(days_left=10)
    order = service.renew_now(user)  # the open renewal order
    assert order.state in Order.OPEN_STATES
    version = record(user).version
    found = assign(user)
    assert (found.tier, str(found.subscription_id), found.manual, found.auto_renew,
            found.status, found.billing_period, found.started_on, found.ends_on) == (
        'premium', MANUAL, True, False, 'active', '', today(), None)
    assert found.version == version + 1
    change = SubscriptionChange.objects.get(record=found, version=found.version)
    assert (change.reason, change.actor_type, str(change.actor_uuid)) == (
        'manual_assigned', 'admin', str(ADA))
    # The open renewal order is cancelled: nothing more to pay or charge for the paid term.
    assert Order.objects.get(pk=order.pk).state == 'cancelled'
    # Premium offers in the cart, and the doctor cannot switch on their own.
    held = service.effective(user)
    assert (held.tier, held.manual, held.can_self_switch) == ('premium', True, False)
    assert service.offers_for(user)
    options = service.upgrade_options(user)
    assert options.manual and not options.can_switch
    assert service.reminder(user) is None


def test_assigning_over_a_paid_monthly_subscription_cancels_the_open_month(loaded):
    user = monthly()
    SavedCard.objects.filter(user=user).delete()  # no card: the month's order stays open
    due = month(user, 1)
    assert service.charge_months_due(due)
    open_month = Order.objects.filter(user=user, state__in=Order.OPEN_STATES).get()
    found = assign(user)
    assert Order.objects.get(pk=open_month.pk).state == 'cancelled'
    assert (found.tier, found.manual, found.billing_period, found.auto_renew) == (
        'premium', True, '', False)
    # No further monthly charges: the commitment ends with the assignment.
    orders = Order.objects.filter(user=user).count()
    for later in (month(user, 2), month(user, 3), month(user, 12)):
        assert service.charge_months_due(later) == {}
    assert Order.objects.filter(user=user).count() == orders
    assert record(user).status == 'active'


def test_an_order_with_an_open_payment_session_is_left_and_logged(loaded, monkeypatch, caplog):
    from payments import service as payments
    user = annual(days_left=10)
    order = service.renew_now(user)

    def refused(order_, **kwargs):
        raise payments.AttemptOpen('a payment attempt of the order is open')
    monkeypatch.setattr(payments, 'cancel', refused)
    found = assign(user)  # the assignment is never blocked by it
    assert found.manual and Order.objects.get(pk=order.pk).state in Order.OPEN_STATES
    assert 'was not cancelled by the manual assignment' in caplog.text
    assert user.email not in caplog.text


def test_a_stale_version_assigns_nothing(loaded):
    user = annual(days_left=10)
    version = record(user).version
    with pytest.raises(service.StaleVersion) as stale:
        service.assign_manual(user, ormco(), expected_version=version + 3, actor=ADMIN)
    assert stale.value.current_version == version
    assert not record(user).manual and not queued('send_manual_assigned')
    assert not grants(user)[1:]


@pytest.mark.parametrize('row', [ADVANCED, None], ids=['standard', 'doctor'])
def test_only_an_admin_or_the_system_assigns_a_manual_row(loaded, row):
    user = annual(days_left=10)
    subject = ormco() if row is None else resolver.subscription_by_id(row)
    actor = service.doctor_actor(user) if row is None else ADMIN
    with pytest.raises(service.ChangeRefused):
        service.assign_manual(user, subject, expected_version=record(user).version,
                              actor=actor)
    assert not record(user).manual


# --- The email --------------------------------------------------------------------------------

def test_the_doctor_is_emailed_on_assignment_with_the_end_date(loaded):
    user = annual(days_left=10)
    ends_on = today() + timedelta(days=90)
    found = assign(user, ends_on=ends_on)
    assert queued('send_manual_assigned') == [[str(found.pk), found.version]]
    assert send_all('send_manual_assigned') == [True]
    message = mail.outbox[-1]
    assert message.to == [user.email]
    assert message.subject == 'Your MyTreatPlan subscription is now Ormco'
    with translation.override('en'):
        from django.utils.formats import date_format
        assert f'is now Ormco, until {date_format(ends_on, "DATE_FORMAT")}.' in message.body
    assert send_all('send_manual_assigned') == [False]  # once per assignment


def test_the_email_without_an_end_date_and_in_spanish(loaded):
    user = annual(days_left=10)
    user.language = 'es'
    from accounts.models import Profile
    Profile.objects.update_or_create(user=user, defaults={'language': 'es'})
    assign(user)
    assert send_all('send_manual_assigned') == [True]
    message = mail.outbox[-1]
    assert message.subject == 'Su suscripción MyTreatPlan ahora es Ormco'
    assert 'Su suscripción MyTreatPlan ahora es Ormco.' in message.body
    assert ', hasta' not in message.body


def test_a_rolled_back_assignment_sends_no_email(loaded):
    from django.db import transaction
    user = annual(days_left=10)
    version = record(user).version
    with pytest.raises(RuntimeError):
        with transaction.atomic():
            service.assign_manual(user, ormco(), expected_version=version, actor=ADMIN)
            raise RuntimeError('rolled back')
    assert not queued('send_manual_assigned') and not record(user).manual


# --- An end date -------------------------------------------------------------------------------

def test_the_day_after_the_end_date_the_doctor_drops_to_basic_with_one_email(loaded):
    user = annual(days_left=10)
    ends_on = today() + timedelta(days=3)
    found = assign(user, ends_on=ends_on)
    assert found.ends_on == ends_on
    # On the end date itself it still counts; the day after it does not, even before the job.
    assert service.effective(user, ends_on).tier == 'premium'
    assert service.effective(user, ends_on + DAY).tier == 'basic'
    assert service.drop_unrenewed(ends_on) == 0
    assert service.drop_unrenewed(ends_on + DAY) == 1
    dropped = record(user)
    assert (dropped.tier, dropped.manual, dropped.subscription_id, dropped.ends_on,
            dropped.status, dropped.started_on) == ('basic', False, None, None, 'active',
                                                    ends_on + DAY)
    change = SubscriptionChange.objects.filter(record=dropped).order_by('-version').first()
    assert (change.reason, change.actor_type) == ('manual_expired', 'system')
    assert queued('send_subscription_ended') == [[str(dropped.pk), ends_on.isoformat()]]
    assert send_all('send_subscription_ended') == [True]
    message = mail.outbox[-1]
    assert message.subject == 'Your MyTreatPlan Ormco subscription has ended'
    assert 'Ormco' in message.body
    assert send_all('send_subscription_ended') == [False]  # once per record and term
    assert service.drop_unrenewed(ends_on + 2 * DAY) == 0  # a rerun drops nothing more
    assert len(queued('send_subscription_ended')) == 1


def test_the_daily_job_drops_and_grants(loaded, on_day):
    user = annual(days_left=10)
    ends_on = today() + timedelta(days=3)
    assign(user, ends_on=ends_on)
    assert '0 manual grant(s)' in run_job()  # the first window was granted by the assignment
    on_day(ends_on + DAY)
    out = run_job()
    assert '1 dropped to Basic' in out
    assert record(user).tier == 'basic'


def test_an_end_date_in_the_past_is_refused(loaded):
    user = annual(days_left=10)
    version = record(user).version
    with pytest.raises(service.ChangeRefused):
        assign(user, ends_on=today() - DAY)
    assert record(user).version == version and not record(user).manual
    assert not queued('send_manual_assigned')
    assert assign(user, ends_on=today()).ends_on == today()  # today itself is allowed


def test_a_drop_for_another_reason_is_not_a_manual_ending(loaded):
    # `ended_notice` tells a manual drop from an unpaid renewal's by the change row.
    user = annual(days_left=10)
    found = assign(user, ends_on=today() + DAY)
    notice = service.ended_notice(found.pk, found.ends_on)
    assert notice is None  # still manual: nothing was dropped
    assert service.month_ended_notice(found.pk, found.ends_on) is None


# --- Replace and end now ------------------------------------------------------------------------

def test_replacing_a_manual_subscription_starts_again_with_a_new_grant(loaded, on_day):
    user = doctor('manual@example.com')
    first = assign(user)
    assert [g.source for g in grants(user)] == ['manual_term']
    on_day(today() + relativedelta(months=5))
    second = assign(user, ends_on=today() + relativedelta(months=8))
    assert second.version == first.version + 1 and second.started_on == today()
    assert second.ends_on == today() + relativedelta(months=8)
    old, new_grant = grants(user)
    assert old.source_id != new_grant.source_id
    assert (new_grant.starts_on, new_grant.ends_on, new_grant.count) == (
        second.started_on, second.ends_on, MANUAL_CASES)
    assert service.included_left(user) == (MANUAL_CASES, MANUAL_CASES)  # the new one only
    assert len(queued('send_manual_assigned')) == 2


def test_end_now_takes_the_doctor_back_to_basic_without_an_email(loaded):
    user = annual(days_left=10)
    found = assign(user)
    ended = service.end_manual(user, expected_version=found.version, actor=ADMIN)
    assert (ended.tier, ended.manual, ended.subscription_id, ended.ends_on,
            ended.billing_period, ended.auto_renew, ended.status, ended.started_on) == (
        'basic', False, None, None, '', False, 'active', today())
    change = SubscriptionChange.objects.get(record=ended, version=ended.version)
    assert (change.reason, change.actor_type, str(change.actor_uuid)) == (
        'manual_ended', 'admin', str(ADA))
    assert not queued('send_subscription_ended')
    assert service.included_left(user) is None  # the manual grant no longer counts
    assert service.effective(user).can_self_switch


def test_end_now_is_refused_on_a_standard_record_and_for_a_doctor(loaded):
    user = annual(days_left=10)
    version = record(user).version
    with pytest.raises(service.ChangeRefused):
        service.end_manual(user, expected_version=version, actor=ADMIN)
    found = assign(user)
    with pytest.raises(service.ChangeRefused):
        service.end_manual(user, expected_version=found.version,
                           actor=service.doctor_actor(user))
    with pytest.raises(service.StaleVersion):
        service.end_manual(user, expected_version=found.version - 1, actor=ADMIN)
    assert record(user).manual and record(user).version == found.version


# --- Included cases -------------------------------------------------------------------------------

def test_a_manual_subscription_grants_the_rows_own_number_for_a_year(loaded):
    user = doctor('cases@example.com')
    found = assign(user)
    (grant,) = grants(user)
    assert (grant.source, grant.category, grant.count, grant.accrual) == (
        'manual_term', 'tps_branded', MANUAL_CASES, 'upfront')
    assert (grant.starts_on, grant.ends_on) == (
        found.started_on, found.started_on + relativedelta(years=1) - DAY)
    assert service.included_left(user) == (MANUAL_CASES, MANUAL_CASES)
    assert included.summary(user) == (MANUAL_CASES, 0, MANUAL_CASES)
    assert block(user).included_granted == MANUAL_CASES


def test_the_last_window_is_cut_at_the_end_date(loaded):
    user = doctor('cut@example.com')
    ends_on = today() + timedelta(days=100)
    assign(user, ends_on=ends_on)
    (grant,) = grants(user)
    assert grant.ends_on == ends_on


def test_each_12_months_of_a_manual_subscription_grant_again(loaded, on_day):
    user = doctor('windows@example.com')
    start = today()
    ends_on = start + relativedelta(years=1) + timedelta(days=40)
    assign(user, ends_on=ends_on)
    second_start = start + relativedelta(years=1)
    # The day before the second window: nothing to grant, one grant, cases as before.
    on_day(second_start - DAY)
    assert service.grant_manual_terms(second_start - DAY) == 0
    assert len(grants(user)) == 1
    # Its first day: no grant yet (the daily job makes it), so no case counts; then it does.
    on_day(second_start)
    assert service.included_left(user) is None
    assert service.grant_manual_terms(second_start) == 1
    assert service.grant_manual_terms(second_start) == 0  # a rerun makes no second grant
    second = grants(user)[-1]
    assert (second.starts_on, second.ends_on, second.count) == (
        second_start, ends_on, MANUAL_CASES)
    assert service.included_left(user) == (MANUAL_CASES, MANUAL_CASES)
    assert block(user).included_granted == MANUAL_CASES
    # After the end date: the job drops the record; no window is granted for it.
    on_day(ends_on + DAY)
    assert service.grant_manual_terms(ends_on + DAY) == 0
    assert service.drop_unrenewed(ends_on + DAY) == 1


def test_a_row_without_cases_grants_nothing(loaded, admin):
    data = section()
    data['manual_subscriptions'][0]['included_cases'] = {}
    assert pull(admin, 2, data, vouchers=VOUCHERS) == ('applied', 2)
    user = doctor('nocases@example.com')
    assign(user)
    assert grants(user) == [] and service.included_left(user) is None


def test_using_an_included_case_sends_the_block_again(loaded, included_lines):
    user = spanish('use@example.com')  # with a fiscal entity: it pays an order
    assign(user)
    assert (block(user).included_used, block(user).included_remaining) == (0, MANUAL_CASES)
    order = new(user)
    assert uses(order) == ['reserved']
    assert (block(user).included_used, block(user).included_remaining) == (
        1, MANUAL_CASES - 1)
    version_before = block(user).version
    pay(order, user)
    assert uses(order) == ['consumed']
    assert (block(user).included_granted, block(user).included_used,
            block(user).included_remaining) == (MANUAL_CASES, 1, MANUAL_CASES - 1)
    # The record itself did not change: its own version stays.
    assert block(user).version == version_before == record(user).version
    cancelled = new(user)
    assert block(user).included_used == 2
    from payments import service as payments
    payments.cancel(cancelled, expected_version=cancelled.version,
                    actor=payments.doctor_actor(user))
    assert (block(user).included_used, block(user).included_remaining) == (
        1, MANUAL_CASES - 1)


# --- The block of client.updated ---------------------------------------------------------------

def test_every_change_of_the_record_sends_the_full_block(loaded):
    user = doctor('block@example.com')
    events = OutboxEvent.objects.filter(aggregate_id=user.uid).count()
    found = assign(user, ends_on=today() + timedelta(days=30))
    assert OutboxEvent.objects.filter(aggregate_id=user.uid).count() > events
    sent = block(user)
    assert (sent.level, str(sent.subscription_id), sent.code, sent.manual, sent.status,
            sent.started_on, sent.ends_on, sent.billing_period, sent.auto_renew,
            sent.included_granted, sent.included_used, sent.included_remaining,
            sent.version) == ('premium', MANUAL, 'ORMCO', True, 'active', today(),
                              today() + timedelta(days=30), '', False, MANUAL_CASES, 0,
                              MANUAL_CASES, found.version)
    service.end_manual(user, expected_version=found.version, actor=ADMIN)
    ended = block(user)
    assert (ended.level, ended.subscription_id, ended.code, ended.manual, ended.ends_on,
            ended.included_granted, ended.version) == ('basic', None, '', False, None, 0,
                                                       found.version + 1)


def test_a_doctor_without_a_record_sends_no_block(loaded, django_user_model):
    from accounts import client_sync
    from django.db import transaction
    user = django_user_model.objects.create_user('bare@example.com', 'pw', country='ES')
    assert service.client_block(user) is None
    with transaction.atomic():
        client_sync.emit(user)
    event = OutboxEvent.objects.filter(aggregate_id=user.uid).get()
    assert 'subscription' not in event.payload
    assert ClientUpdatedReader.model_validate(event.payload).subscription is None


def test_a_record_change_that_fails_sends_nothing(loaded):
    user = doctor('fail@example.com')
    events = OutboxEvent.objects.filter(aggregate_id=user.uid).count()
    with pytest.raises(service.StaleVersion):
        assign_stale(user)
    assert OutboxEvent.objects.filter(aggregate_id=user.uid).count() == events


def assign_stale(user):
    return service.assign_manual(user, ormco(), expected_version=record(user).version + 1,
                                 actor=ADMIN)


def test_reassigning_the_same_row_the_same_day_without_an_end_date_grants_again(loaded,
                                                                                on_day):
    user = doctor('same@example.com')
    assign(user, ends_on=today() + timedelta(days=30))
    assign(user)  # the same row, the same day, no end date
    assert len(grants(user)) == 2
    on_day(today() + timedelta(days=31))
    assert service.included_left(user) == (MANUAL_CASES, MANUAL_CASES)


def test_a_manual_window_not_yet_granted_does_not_block_a_late_transfer(loaded, included_lines):
    """13.2, 8.10: the daily job may not have made the current window's grant yet. The read
    answers as the write (`retake` makes the grant), so `retake_block` is None, leaves no grant
    behind, and the reopen succeeds."""
    from payments import service as payments
    from subscriptions.tests.test_included_reopen import cancelled_transfer
    user = spanish('late@example.com')
    assign(user)
    order = cancelled_transfer(user)
    uses_rows = included.CaseUse.objects.filter(order_id=order.pk)
    uses_rows.delete()
    CaseGrant.objects.filter(doctor_uid=user.uid).delete()
    assert included.retake_block(order) is None
    assert not CaseGrant.objects.filter(doctor_uid=user.uid).exists()
    assert payments.reopen_block(order) is None
    paid = payments.reopen_and_pay(order, expected_version=order.version,
                                   actor=payments.admin_actor(ADA))
    assert paid.state == 'paid' and uses(order) == ['consumed']
