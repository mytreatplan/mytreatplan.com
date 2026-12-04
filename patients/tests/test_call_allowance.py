"""The call allowance recorded at payment (epic-appointments 12.3): one test per row of the
plan's matrix, the backfill run twice, and the length cap of 12.1 reading the work order. The
doctor, catalogue and helpers are the cart checkout tests' (Advanced doctor, two patients);
the catalogue here gives the sized DigitalTwin 2 calls of 30 minutes, the branded TPS (medium)
1 call of 30, and Premium one extra call of 45 minutes on both categories."""
import io
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from catalogue.models import BillingCompany
from integration.tests.snapshot_rows import snapshot_writes
from cart.tests.test_checkout import (BANK, BIG_CODE, by_transfer, finish, load, pay,  # noqa: F401
                                      ready, tps, twin)
from patients import service
from patients.models import WorkOrder
from patients.tests.conftest import BRANDED, VO_TWIN, manual_work_order
from payments import service as payments
from payments.models import Order
from subscriptions import service as subscriptions
from subscriptions.models import DoctorSubscription
from subscriptions.tests.helpers import ADVANCED, PREMIUM

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls')]

EXTRAS = {'virtuaortho_digitaltwin': {'extra_calls': 1, 'minutes': 45},
          'tps_branded': {'extra_calls': 1, 'minutes': 45}}


def mutate(section):
    for row in section['products']:
        if row['id'] == VO_TWIN['medium']:
            row['calls'] = {'count': 2, 'minutes': 30}
        elif row['id'] == BRANDED['medium']:
            row['calls'] = {'count': 1, 'minutes': 30}
    for row in section['subscriptions']:
        if row['id'] == PREMIUM:
            row['call_extras'] = EXTRAS


@pytest.fixture
def calls(ready, admin):
    load(admin, mutate, version=4)
    return ready


def go(doctor, tier, subscription_id):
    record = subscriptions.record_of(doctor)
    subscriptions.change(doctor, expected_version=record.version,
                         actor=subscriptions.SYSTEM_ACTOR, reason='test', tier=tier,
                         subscription_id=subscription_id)


def allowance(row):
    row.refresh_from_db()
    return row.calls, row.call_minutes, row.call_premium


def paid_twin(doctor, patient):
    twin(doctor, patient)
    assert pay(finish(doctor), doctor).state == 'paid'
    return WorkOrder.objects.get(patient=patient, product_id=VO_TWIN['medium'])


def test_paid_on_basic_without_extras_records_the_products_calls(calls, patient):
    go(calls, 'basic', None)  # Basic is offered the branded TPS, not the DigitalTwin
    assert subscriptions.effective(calls).tier == 'basic'
    tps(calls, patient)
    assert pay(finish(calls), calls).state == 'paid'
    assert allowance(WorkOrder.objects.get(patient=patient)) == (1, 30, False)


def test_paid_on_advanced_has_no_extras_either(calls, patient):
    assert subscriptions.effective(calls).tier == 'advanced'
    assert allowance(paid_twin(calls, patient)) == (2, 30, False)


def test_paid_on_premium_adds_the_extras_and_survives_a_downgrade(calls, patient):
    go(calls, 'premium', PREMIUM)
    row = paid_twin(calls, patient)
    assert allowance(row) == (3, 45, True)
    DoctorSubscription.objects.filter(doctor=calls).update(status='expired')
    assert subscriptions.effective(calls).tier == 'basic'
    assert allowance(row) == (3, 45, True)
    # Nothing re-records it: a replayed hook, or another payment of the doctor's.
    service.create_work_orders_for_order(Order.objects.get())
    assert allowance(row) == (3, 45, True)


def test_a_product_without_calls_records_none(calls, patient):
    go(calls, 'premium', PREMIUM)
    tps(calls, patient, size='short')
    assert pay(finish(calls), calls).state == 'paid'
    row = WorkOrder.objects.get(patient=patient)
    assert allowance(row) == (None, None, True)


@pytest.fixture
def bank_calls(calls):
    with snapshot_writes():
        BillingCompany.objects.update(**BANK)
    return calls


def test_a_bank_transfer_is_recorded_at_approval_with_that_days_subscription(
        bank_calls, patient):
    go(bank_calls, 'premium', PREMIUM)
    twin(bank_calls, patient)
    order = by_transfer(finish(bank_calls), bank_calls)
    held = WorkOrder.objects.get(patient=patient)
    assert held.stage == 'pending_payment' and allowance(held) == (None, None, False)
    DoctorSubscription.objects.filter(doctor=bank_calls).update(status='expired')
    order = Order.objects.get(pk=order.pk)
    payments.mark_transfer_paid(order, order.total, expected_version=order.version,
                                actor=payments.SYSTEM_ACTOR)
    assert allowance(held) == (2, 30, False)


def test_an_adopted_manual_case_is_recorded_at_payment_not_at_creation(calls, patient):
    go(calls, 'premium', PREMIUM)
    row = manual_work_order(calls, patient)
    assert allowance(row) == (None, None, False)
    from cart import service as cart
    cart.add_work_order(calls, row, maker='undecided')
    assert pay(finish(calls), calls).state == 'paid'
    assert allowance(row) == (2, 45, True)


def test_a_zero_amount_order_records_the_allowance(calls, patient):
    twin(calls, patient)
    order = finish(calls, BIG_CODE)
    assert order.total == 0
    assert order.state == 'paid'  # paid by the free path, no `pay` call
    assert allowance(WorkOrder.objects.get(patient=patient)) == (2, 30, False)


def test_an_included_case_line_records_the_allowance_at_payment(calls, patient):
    from payments.models import OrderLine
    go(calls, 'premium', PREMIUM)
    twin(calls, patient)
    order = finish(calls)
    OrderLine.objects.filter(order=order).update(included_case=True)
    assert pay(Order.objects.get(pk=order.pk), calls).state == 'paid'
    assert allowance(WorkOrder.objects.get(patient=patient)) == (3, 45, True)


def run_backfill():
    out = io.StringIO()
    call_command('fill_call_allowance', stdout=out)
    return out.getvalue()


def test_the_backfill_fills_paid_rows_once_with_the_tier_of_the_payment_day(calls, patient):
    go(calls, 'premium', PREMIUM)
    row = paid_twin(calls, patient)
    DoctorSubscription.objects.filter(doctor=calls).update(status='expired')
    WorkOrder.objects.filter(pk=row.pk).update(calls=None, call_minutes=None,
                                               call_premium=False, call_allowance_at=None)
    Order.objects.update(paid_at=timezone_now())
    # The change log says Premium at payment (the log rows are older than paid_at).
    assert 'fill_call_allowance: 1 filled' in run_backfill()
    assert allowance(row) == (3, 45, True)
    assert 'fill_call_allowance: 0 filled' in run_backfill()
    assert allowance(row) == (3, 45, True)


def test_the_backfill_skips_unpaid_rows_and_prints_counts_only(calls, patient):
    held = manual_work_order(calls, patient)
    output = run_backfill()
    assert allowance(held) == (None, None, False)
    assert patient.code not in output and 'Ana' not in output


def test_the_backfill_falls_back_to_the_current_tier_without_a_change_log(calls, patient):
    row = paid_twin(calls, patient)
    WorkOrder.objects.filter(pk=row.pk).update(calls=None, call_minutes=None,
                                               call_allowance_at=None)
    DoctorSubscription.objects.filter(doctor=calls).first().changes.all()._raw_delete(
        DoctorSubscription.objects.db)
    assert 'fill_call_allowance: 1 filled' in run_backfill()
    assert allowance(row) == (2, 30, False)


def test_a_recorded_no_calls_row_is_not_rewritten_when_the_product_gains_calls(
        calls, patient, admin):
    tps(calls, patient, size='short')
    assert pay(finish(calls), calls).state == 'paid'
    row = WorkOrder.objects.get(patient=patient)
    assert allowance(row) == (None, None, False) and row.call_allowance_at is not None

    def gain(section):
        mutate(section)
        for product in section['products']:
            if product['id'] == BRANDED['short']:
                product['calls'] = {'count': 1, 'minutes': 30}
    load(admin, gain, version=5)
    assert 'fill_call_allowance: 0 filled' in run_backfill()
    assert allowance(row) == (None, None, False)


# --- subscriptions.service.tier_at -------------------------------------------------------------

def test_tier_at_ignores_a_change_logged_after_the_payment(calls):
    at = timezone.now()
    go(calls, 'premium', PREMIUM)
    tier, subscription = subscriptions.tier_at(calls, at)
    assert tier == 'advanced' and str(subscription.pk) == ADVANCED
    assert subscriptions.tier_at(calls, timezone.now())[0] == 'premium'


def test_tier_at_reads_basic_when_the_log_starts_after_the_payment(calls):
    tier, subscription = subscriptions.tier_at(calls, timezone.now() - timedelta(days=30))
    assert tier == 'basic' and subscription is not None and subscription.tier == 'basic'


# --- The length cap of 12.1 reads the work order ----------------------------------------------

def test_the_cap_is_60_when_recorded_under_premium_else_30(calls, patient):
    from appointments import service as appointments
    row = paid_twin(calls, patient)
    assert appointments.max_minutes(row) == 30
    WorkOrder.objects.filter(pk=row.pk).update(call_premium=True)
    row.refresh_from_db()
    assert appointments.max_minutes(row) == 60
    assert appointments.max_minutes(WorkOrder()) == 30  # no allowance: 30


def timezone_now():
    from django.utils import timezone
    return timezone.now()
