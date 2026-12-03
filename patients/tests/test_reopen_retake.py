"""A late bank transfer (epic-sales-finance 13.2) on the ICE credit and the work orders of a
cancelled or expired order: `patients.ice.retake`, `patients.service.restore_work_orders_for_reopen`
and `payments.service.reopen_and_pay`. The fixtures are those of the ICE deduction tests."""
import uuid
from decimal import Decimal

import pytest

from cart.tests.test_checkout import BANK, by_transfer, finish, ready, tps  # noqa: F401
from integration.tests.snapshot_rows import snapshot_writes
from invoices.models import Invoice
from patients import service as patients_service
from patients.models import IceDeduction, WorkOrder
from patients.tests.test_ice_deduction import doc, paid_ice  # noqa: F401
from payments import service as payments
from payments.models import Order

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls')]
STAFF = payments.admin_actor(uuid.uuid4())


@pytest.fixture
def bank_doc(doc):  # noqa: F811
    from catalogue.models import BillingCompany
    with snapshot_writes():
        BillingCompany.objects.update(**BANK)
    return doc


def cancelled_transfer(doctor, patient, how='cancel'):
    """A TPS order with the patient's ICE credit that waited for a transfer and was cancelled
    (or expired, its attempt closed first as the cancel does)."""
    tps(doctor, patient)
    order = by_transfer(finish(doctor), doctor)
    if how == 'expire':
        order.payments.update(state='closed')
    move = payments.cancel if how == 'cancel' else payments.expire
    return move(order, expected_version=order.version, actor=STAFF)


def reopen(order):
    return payments.reopen_and_pay(order, expected_version=order.version, actor=STAFF)


def deduction(order):
    return IceDeduction.objects.get(order_id=order.pk)


def stages_of(order):
    return sorted(WorkOrder.objects.filter(order_id=order.pk).values_list('stage', flat=True))


@pytest.mark.parametrize('how', ['cancel', 'expire'])
def test_the_ice_credit_and_the_work_order_come_back(bank_doc, patient, how):
    ice_line = paid_ice(bank_doc, patient)
    order = cancelled_transfer(bank_doc, patient, how)
    assert order.ice_total == Decimal('80.00') and deduction(order).state == 'released'
    assert stages_of(order) == ['cancelled']
    assert payments.reopen_block(order) is None
    paid = reopen(order)
    assert paid.state == 'paid'
    taken = deduction(order)
    assert (taken.state, taken.ice_line_id, taken.amount) == (
        'consumed', ice_line.pk, Decimal('80.00'))
    assert stages_of(order) == ['cancelled', 'pending_assignment']
    # The ICE's own work order was closed by the paid planning, as for any paid TPS.
    assert 'closed' in WorkOrder.objects.filter(patient=patient).values_list('stage', flat=True)
    assert Invoice.objects.get(order=order).ice_total == Decimal('80.00')


def test_an_ice_taken_by_another_order_refuses_and_nothing_moves(bank_doc, patient):
    paid_ice(bank_doc, patient)
    order = cancelled_transfer(bank_doc, patient)
    tps(bank_doc, patient)
    other = finish(bank_doc)  # the released ICE is free: another order holds it now
    assert deduction(other).state == 'reserved'
    assert payments.reopen_block(order) == 'ice_taken'
    with pytest.raises(payments.ReopenRefused) as caught:
        reopen(order)
    assert caught.value.reason == 'ice_taken'
    assert deduction(order).state == 'released' and stages_of(order) == ['cancelled']
    assert Order.objects.get(pk=order.pk).state == 'cancelled'
    assert not Invoice.objects.filter(order=order).exists()


def test_an_ice_refunded_since_refuses(bank_doc, patient):
    ice_line = paid_ice(bank_doc, patient)
    order = cancelled_transfer(bank_doc, patient)
    Order.objects.filter(pk=ice_line.order_id).update(state=Order.REFUNDED)
    assert payments.reopen_block(order) == 'ice_taken'


def test_a_new_ice_credit_that_is_not_the_one_priced_refuses(bank_doc, patient):
    paid_ice(bank_doc, patient)
    order = cancelled_transfer(bank_doc, patient)
    order.lines.update(ice_asked=Decimal('70.00'))
    assert payments.reopen_block(order) == 'ice_taken'


def test_the_restore_creates_new_rows_and_keeps_the_cancelled_ones(bank_doc, patient):
    order = cancelled_transfer(bank_doc, patient)
    old = WorkOrder.objects.get(order_id=order.pk)
    assert old.stage == 'cancelled'
    patients_service.restore_work_orders_for_reopen(order)
    rows = WorkOrder.objects.filter(order_id=order.pk).order_by('created_at', 'id')
    assert [row.stage for row in rows] == ['cancelled', 'pending_payment']
    old.refresh_from_db()
    assert old.stage == 'cancelled' and old.order_line_id is None
    assert rows[1].order_line_id == order.lines.get().pk
    # Idempotent: the line has a work order now.
    patients_service.restore_work_orders_for_reopen(order)
    assert WorkOrder.objects.filter(order_id=order.pk).count() == 2


def test_a_manual_work_order_the_line_pays_for_is_held_again_and_adopted_when_paid(
        bank_doc, patient):
    from cart import service as cart
    from patients.tests.conftest import manual_work_order
    manual = manual_work_order(bank_doc, patient)
    cart.add_work_order(bank_doc, manual, maker='undecided')
    order = by_transfer(finish(bank_doc), bank_doc)
    order = payments.cancel(order, expected_version=order.version, actor=STAFF)
    manual.refresh_from_db()
    # Cancelled: it is a plain manual work order again, still pending payment.
    assert (manual.stage, manual.order_id, manual.order_line_id) == (
        'pending_payment', None, None)
    paid = reopen(order)
    manual.refresh_from_db()
    assert paid.state == 'paid'
    assert (manual.stage, manual.order_id, manual.order_line_id) == (
        'pending_assignment', order.pk, order.lines.get().pk)
    assert WorkOrder.objects.filter(patient=patient).count() == 1


def test_a_patient_busy_or_gone_refuses_whatever_the_credit(bank_doc, patient):
    order = cancelled_transfer(bank_doc, patient)
    assert patients_service.retake_block(order) is None
    from patients.models import Patient
    Patient.objects.filter(pk=patient.pk).update(status=Patient.ERASED)
    assert patients_service.retake_block(order) == 'patient_gone'
    with pytest.raises(patients_service.RetakeRefused) as caught:
        patients_service.restore_work_orders_for_reopen(order)
    assert caught.value.reason == 'patient_gone'
