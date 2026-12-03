"""The `refunded` receiver of `patients` (epic-sales-finance 13.4): a paid case order refunded
in full stops its work (every non-final work order is cancelled by the system, in the
settlement). It never refuses: an approved work order is final, so it is left as it is with
a Sentry alert by order UUID and the refund settles."""
import pytest
from django.core.management import call_command

from cart.tests.test_checkout import bank, by_transfer, finish, ready, tps  # noqa: F401
from integration.models import OutboxEvent
from mytp_core import stages
from patients import service
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403
from payments import hooks, refunds
from payments import service as payments
from payments.models import Order, Refund

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('portal_urls')]

STAFF = payments.admin_actor('00000000-0000-0000-0000-000000000042')


def paid_order(doctor, patient):
    tps(doctor, patient)
    order = by_transfer(finish(doctor), doctor)
    return payments.mark_transfer_paid(order, order.total, expected_version=order.version,
                                       actor=STAFF)


def refund(order):
    return refunds.refund(Order.objects.get(pk=order.pk), expected_version=Order.objects.get(
        pk=order.pk).version, actor=STAFF, reason='cancellation', manual=True, note='by hand')


def test_the_receiver_is_registered_for_refunded():
    assert 'work_orders_refund' in dict(hooks.receivers('refunded'))


def test_a_refund_cancels_the_live_work_orders_by_the_system(bank, patient):
    order = paid_order(bank, patient)
    [work_order] = WorkOrder.objects.filter(order_id=order.pk)
    WorkOrder.objects.filter(pk=work_order.pk).update(stage=stages.IN_DEVELOPMENT)
    assert refund(order).state == 'done'
    work_order.refresh_from_db()
    assert work_order.stage == stages.CANCELLED
    assert (work_order.actor_type, work_order.actor_uuid) == (
        service.SYSTEM_ACTOR.type, service.SYSTEM_ACTOR.uuid)
    assert OutboxEvent.objects.filter(type='work_order.stage_changed').count() >= 1


@pytest.fixture
def alerts(monkeypatch):
    seen = []
    monkeypatch.setattr('sentry_sdk.capture_message', lambda message, **kw: seen.append(message))
    return seen


def approved_and_live(order):
    """The order's work order made `approved`, and a second one on the same order and patient
    (a manual one: no line) `in_development`. Returns their ids."""
    [first] = WorkOrder.objects.filter(order_id=order.pk)
    WorkOrder.objects.filter(pk=first.pk).update(stage=stages.APPROVED)
    second = WorkOrder.objects.create(
        patient=first.patient, order_id=order.pk, product_id=first.product_id,
        code='MANUAL-1', stage=stages.IN_DEVELOPMENT, actor_type=first.actor_type,
        actor_uuid=None)
    return first.pk, second.pk


def test_an_approved_work_order_is_left_and_the_refund_settles_with_an_alert(
        bank, patient, alerts):
    order = paid_order(bank, patient)
    approved, live = approved_and_live(order)
    done = refund(order)
    assert done.state == 'done' and done.credit_note_id
    assert Order.objects.get(pk=order.pk).state == 'refunded'
    assert WorkOrder.objects.get(pk=approved).stage == stages.APPROVED
    assert WorkOrder.objects.get(pk=live).stage == stages.CANCELLED
    assert alerts == [f'payment refunded with an approved work order left as it is: '
                      f'order {order.pk}']


def test_no_alert_when_nothing_is_approved(bank, patient, alerts):
    order = paid_order(bank, patient)
    assert refund(order).state == 'done'
    assert alerts == []


def test_the_refund_order_command_settles_an_order_with_an_approved_work_order(
        bank, patient, alerts):
    order = paid_order(bank, patient)
    WorkOrder.objects.filter(order_id=order.pk).update(stage=stages.APPROVED)
    call_command('refund_order', order.reference, '--reason', 'error', '--manual',
                 '--note', 'by hand')
    assert Order.objects.get(pk=order.pk).state == 'refunded'
    assert Refund.objects.get().state == 'done'
    assert [w.stage for w in WorkOrder.objects.filter(order_id=order.pk)] == [stages.APPROVED]
    assert len(alerts) == 1


def test_resolving_done_settles_a_needs_attention_refund_of_an_approved_case(
        bank, patient, alerts):
    order = paid_order(bank, patient)
    WorkOrder.objects.filter(order_id=order.pk).update(stage=stages.APPROVED)
    row = Refund.objects.create(order=order, amount=order.total, currency=order.currency,
                                reason='error', actor_type='admin',
                                state=Refund.NEEDS_ATTENTION, manual=True)
    done = refunds.resolve(row, outcome='done', actor=STAFF, note='Checked the console')
    assert done.state == 'done' and done.credit_note_id
    assert Order.objects.get(pk=order.pk).state == 'refunded'
    assert [w.stage for w in WorkOrder.objects.filter(order_id=order.pk)] == [stages.APPROVED]
    assert len(alerts) == 1


def test_a_cancelled_work_order_is_left_and_the_receiver_is_idempotent(bank, patient):
    order = paid_order(bank, patient)
    WorkOrder.objects.filter(order_id=order.pk).update(stage=stages.CANCELLED)
    done = refund(order)
    assert done.state == 'done'
    from django.db import transaction
    with transaction.atomic():
        service.cancel_work_orders_for_refund(Order.objects.select_for_update().get(pk=order.pk))
    assert list(WorkOrder.objects.filter(order_id=order.pk).values_list('stage', flat=True)
                ) == [stages.CANCELLED]
