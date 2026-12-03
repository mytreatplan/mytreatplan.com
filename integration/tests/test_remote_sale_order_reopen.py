"""Record a late bank transfer (epic-sales-finance 13.2; mytp_core 0.52.0, resource `sale_order`):
the signed POST of the sale-orders route with `{"state": "paid"}`, one test (or more) per row of
the plan's matrix. The reopen is an ordinary atomic write: the key, the re-take of what the
cancellation released, the reopen and the payment (its `paid` hooks) are one transaction, and a
refusal anywhere moves nothing. The admin site is played by its signing key; no test reaches the
network."""
import uuid
from datetime import date

import pytest
from django.utils import timezone

from cart.models import CartItem
from cart.tests.test_checkout import (BANK, CODE, bank, by_transfer, finish, pay, ready,  # noqa: F401
                                      tps)
from integration import sale_orders
from integration.models import OutboxEvent, RemoteAccess, RemoteWrite
from integration.tests.snapshot_rows import ADMIN, snapshot_writes
from integration.tests.test_remote_sale_order_refund import admin_site, scope, work_orders  # noqa: F401
from invoices import service as invoices
from invoices.models import Invoice
from mytp_core import interface
from mytp_core.contracts import RemoteRecord, SaleOrderData
from notifications.models import Message
from patients.models import Patient, WorkOrder
from patients.tests.conftest import BRANDED
from patients.tests.conftest import *  # noqa: F401,F403
from payments import service
from payments.models import Order, OrderChange, Payment
from subscriptions.models import CaseGrant, CaseUse, VoucherRedemption
from subscriptions.tests.test_included_cases import included_lines  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('portal_urls', 'admin_site', 'clear_cache')]

URL = '/api/v1/remote/sale-orders'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'


def _headers(method, path, raw, extra):
    token = interface.sign_request(method, path, raw, audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=extra)
    return {'HTTP_AUTHORIZATION': interface.authorization_header(token),
            'REMOTE_ADDR': '203.0.113.9', 'HTTP_USER_AGENT': 'mytp-admindev-test'}


def read(client, order, **kwargs):
    path = f'{URL}?id={order.pk}'
    return client.get(path, **_headers('GET', path, b'', scope(**kwargs)))


def body(order, expected=None, key=None, **changes):
    return {'idempotency_key': key or str(uuid.uuid4()),
            'expected_version': order.version if expected is None else expected,
            'object_id': str(order.pk), 'changes': {'state': 'paid', **changes}}


def post(client, request, **kwargs):
    raw = interface.json_body(request)
    return client.generic('POST', URL, raw, content_type='application/json',
                          **_headers('POST', URL, raw, scope(**kwargs)))


def code(response):
    return response.json()['error']['code']


def fresh(order):
    return Order.objects.get(pk=order.pk)


def cancelled_transfer(doctor, patient, voucher=''):
    """A transfer order (a TPS for `patient`, `voucher` if any) that staff cancelled: its
    transfer attempt closed, its voucher and work order released."""
    tps(doctor, patient)
    order = by_transfer(finish(doctor, voucher), doctor)
    return service.cancel(order, expected_version=order.version,
                          actor=service.admin_actor(ME))


def expired_transfer(doctor, patient, voucher=''):
    """The same, expired before 9.17 (the attempt was closed, as the cancel does)."""
    tps(doctor, patient)
    order = by_transfer(finish(doctor, voucher), doctor)
    Payment.objects.filter(order=order).update(state=Payment.CLOSED)
    return service.expire(order, expected_version=order.version)


def nothing_written(order, state='cancelled'):
    """The order as the cancellation left it: nothing was reopened, paid or invoiced."""
    current = fresh(order)
    assert (current.state, current.version) == (state, order.version)
    assert current.paid_at is None
    assert not Invoice.objects.filter(order=order).exists()
    assert not Payment.objects.filter(order=order, state=Payment.CONFIRMED).exists()
    assert not OrderChange.objects.filter(order=order, event='reopened').exists()
    assert not RemoteWrite.objects.exists()


# --- Cancelled and expired transfer orders -----------------------------------------------------

def test_a_cancelled_transfer_order_with_a_voucher_is_reopened_and_paid(
        client, bank, patient, django_capture_on_commit_callbacks):  # noqa: F811
    order = cancelled_transfer(bank, patient, CODE)
    assert order.voucher_taken > 0
    assert VoucherRedemption.objects.get(order_id=order.pk).state == 'released'
    assert [w.stage for w in work_orders(order)] == ['cancelled']
    before = Message.objects.filter(order_id=order.pk).count()
    data = read(client, order).json()['data']
    SaleOrderData.model_validate(data)
    assert (data['reopen_block'], data['state']) == (None, 'cancelled')

    with django_capture_on_commit_callbacks(execute=False):
        response = post(client, body(order))
    assert response.status_code == 200, response.content
    assert 'no-store' in response['Cache-Control']
    record = RemoteRecord.model_validate(response.json())
    assert record.data['state'] == 'paid' and record.version == fresh(order).version
    SaleOrderData.model_validate(record.data)

    paid = fresh(order)
    assert paid.state == 'paid' and paid.paid_at is not None
    assert paid.total == order.total and paid.version == order.version + 2
    assert (paid.actor_type, paid.actor_uuid) == ('admin', uuid.UUID(ME))
    # The invoice is the order's, dated today, never re-priced.
    invoice = Invoice.objects.get(order=order)
    assert invoice.kind == 'order' and invoice.total == order.total
    assert invoice.issued_at == paid.paid_at and paid.paid_at.date() == timezone.now().date()
    # What the cancellation released is taken again: the voucher is consumed (events go on).
    redemption = VoucherRedemption.objects.get(order_id=order.pk)
    assert (redemption.state, redemption.version) == ('consumed', 4)
    versions = list(OutboxEvent.objects.filter(
        type='voucher.redeemed', aggregate_id=redemption.pk).values_list(
        'aggregate_version', flat=True))
    # reserved 1, (released 2), reserved again 3, consumed 4: the admin site keeps the latest.
    assert sorted(versions) == [1, 3, 4]
    # The work order is a new row that went live; the cancelled one stays as history.
    assert sorted(w.stage for w in work_orders(order)) == ['cancelled', 'pending_assignment']
    # The transfer attempt is the one confirmed, and the money is announced once.
    payment = Payment.objects.get(order=order)
    assert (payment.state, payment.gateway, payment.amount) == (
        'confirmed', 'bank_transfer', order.total)
    assert OutboxEvent.objects.filter(type='payment.confirmed').count() == 1
    assert OutboxEvent.objects.filter(type='invoice.issued').count() == 1
    # The changes: reopened, then paid, by the staff member.
    changes = list(order.changes.order_by('version').values_list('event', 'from_state',
                                                                  'to_state', 'actor_uuid'))
    assert changes[-2:] == [('reopened', 'cancelled', 'pending_payment', uuid.UUID(ME)),
                            ('paid', 'pending_payment', 'paid', uuid.UUID(ME))]
    # One receipt, no second confirmation.
    kinds = sorted(Message.objects.filter(order_id=order.pk).values_list('kind', flat=True))
    assert kinds.count('payment_receipt') == 1 and kinds.count('order_confirmation') == 1
    assert Message.objects.filter(order_id=order.pk).count() == before + 1
    # One granted write row, the field name only.
    granted = list(RemoteAccess.objects.filter(operation='write', outcome='granted'))
    assert len(granted) == 1 and granted[0].access_reason == 'write:state'
    assert RemoteWrite.objects.get().response['data']['state'] == 'paid'
    # Once paid it is not reopenable again.
    assert read(client, fresh(order)).json()['data']['reopen_block'] == 'not_reopenable'


def test_a_legacy_expired_transfer_order_is_reopened_and_paid(client, bank, patient):
    order = expired_transfer(bank, patient)
    assert order.state == 'expired'
    assert read(client, order).json()['data']['reopen_block'] is None
    response = post(client, body(order))
    assert response.status_code == 200, response.content
    assert fresh(order).state == 'paid'
    assert order.changes.filter(event='reopened', from_state='expired').exists()
    assert sorted(w.stage for w in work_orders(order)) == ['cancelled', 'pending_assignment']
    assert Invoice.objects.filter(order=order).count() == 1


def test_the_cart_the_doctor_filled_since_is_kept(client, bank, patient):
    order = cancelled_transfer(bank, patient)
    CartItem.objects.create(doctor=bank, patient=patient, product_id=BRANDED['medium'],
                            add_on_codes=[], maker='undecided')
    assert post(client, body(order)).status_code == 200
    assert list(CartItem.objects.values_list('patient__code', flat=True)) == [patient.code]


# --- Not reopenable ---------------------------------------------------------------------------

def _forced(client, order):
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'not_reopenable')
    assert not RemoteWrite.objects.exists()
    assert not order.changes.filter(event='reopened').exists()
    assert fresh(order).state == order.state and fresh(order).version == order.version


def test_a_pending_order_is_not_reopenable(client, bank, patient):
    tps(bank, patient)
    order = by_transfer(finish(bank), bank)
    assert read(client, order).json()['data']['reopen_block'] == 'not_reopenable'
    _forced(client, order)


def test_a_paid_order_is_not_reopenable(client, bank, patient):
    tps(bank, patient)
    order = by_transfer(finish(bank), bank)
    order = service.mark_transfer_paid(order, order.total, expected_version=order.version,
                                       actor=service.admin_actor(ME))
    assert read(client, order).json()['data']['reopen_block'] == 'not_reopenable'
    _forced(client, order)


def test_a_refunded_order_is_not_reopenable(client, bank, patient):
    order = cancelled_transfer(bank, patient)
    Order.objects.filter(pk=order.pk).update(state=Order.REFUNDED)
    order = fresh(order)
    assert read(client, order).json()['data']['reopen_block'] == 'not_reopenable'
    _forced(client, order)


def test_a_cancelled_card_order_is_not_reopenable(client, ready, patient):
    tps(ready, patient)
    order = finish(ready)
    order = service.start_payment(order, 'fake', expected_version=order.version,
                                  actor=service.doctor_actor(ready))
    Payment.objects.filter(order=order).update(state=Payment.CLOSED)
    order = service.cancel(order, expected_version=order.version,
                           actor=service.admin_actor(ME))
    assert order.state == 'cancelled' and order.gateway == 'fake'
    assert read(client, order).json()['data']['reopen_block'] == 'not_reopenable'
    _forced(client, order)


def test_a_cancelled_subscription_order_is_not_reopenable(client, bank, patient):
    order = cancelled_transfer(bank, patient)
    Order.objects.filter(pk=order.pk).update(kind=Order.SUBSCRIPTION)
    order = fresh(order)
    assert read(client, order).json()['data']['reopen_block'] == 'not_reopenable'
    _forced(client, order)


def test_a_cancelled_order_with_no_transfer_attempt_is_not_reopenable(client, bank, patient):
    order = cancelled_transfer(bank, patient)
    Payment.objects.filter(order=order).delete()
    assert read(client, order).json()['data']['reopen_block'] == 'not_reopenable'
    _forced(client, order)


# --- What the cancellation released can no longer be taken back -------------------------------

def test_a_voucher_used_by_another_order_refuses(client, bank, patient):
    order = cancelled_transfer(bank, patient, CODE)
    tps(bank, patient)
    other = finish(bank, CODE)  # the released voucher is free: another order holds it now
    assert VoucherRedemption.objects.get(order_id=other.pk).state == 'reserved'
    assert read(client, order).json()['data']['reopen_block'] == 'voucher_taken'
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'voucher_taken')
    nothing_written(order)
    assert VoucherRedemption.objects.get(order_id=order.pk).state == 'released'
    assert [w.stage for w in work_orders(order)] == ['cancelled']


@pytest.mark.parametrize('change', [{'active': False}, {'valid_to': date(2020, 1, 1)}])
def test_a_deactivated_or_expired_voucher_refuses(client, bank, patient, change):
    from catalogue.models import Voucher
    order = cancelled_transfer(bank, patient, CODE)
    with snapshot_writes():
        Voucher.objects.filter(pk=order.voucher_id).update(**change)
    assert read(client, order).json()['data']['reopen_block'] == 'voucher_taken'
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'voucher_taken')
    nothing_written(order)


def test_a_voucher_gone_from_the_catalogue_refuses(client, bank, patient):
    from catalogue.models import Voucher
    order = cancelled_transfer(bank, patient, CODE)
    with snapshot_writes():
        Voucher.objects.filter(pk=order.voucher_id).delete()
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'voucher_taken')
    nothing_written(order)


def test_a_patient_with_another_live_case_is_busy(client, bank, patient):
    order = cancelled_transfer(bank, patient)
    tps(bank, patient)
    pay(finish(bank), bank)  # the patient has a live case of another order now
    assert read(client, order).json()['data']['reopen_block'] == 'patient_busy'
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'patient_busy')
    nothing_written(order)


def test_a_patient_with_another_pending_transfer_is_busy(client, bank, patient):
    order = cancelled_transfer(bank, patient)
    tps(bank, patient)
    by_transfer(finish(bank), bank)  # another order waits for its transfer
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'patient_busy')
    nothing_written(order)


@pytest.mark.parametrize('how', ['erased', 'another_doctor'])
def test_a_patient_gone_refuses(client, bank, patient, how, django_user_model):
    order = cancelled_transfer(bank, patient)
    if how == 'erased':
        Patient.objects.filter(pk=patient.pk).update(status=Patient.ERASED)
    else:
        other = django_user_model.objects.create_user('other@example.com', 'x' * 12)
        Patient.objects.filter(pk=patient.pk).update(doctor=other)
    assert read(client, order).json()['data']['reopen_block'] == 'patient_gone'
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'patient_gone')
    nothing_written(order)


def test_a_patient_gone_wins_over_a_patient_busy(client, bank, patient):
    order = cancelled_transfer(bank, patient)
    tps(bank, patient)
    by_transfer(finish(bank), bank)
    Patient.objects.filter(pk=patient.pk).update(status=Patient.ERASED)
    assert sale_orders.reopen_block(order) == 'patient_gone'


# --- Changed between read and write ------------------------------------------------------------

def test_a_voucher_taken_after_the_file_was_read_is_refused_by_the_write(
        client, bank, patient):
    order = cancelled_transfer(bank, patient, CODE)
    assert read(client, order).json()['data']['reopen_block'] is None
    tps(bank, patient)
    finish(bank, CODE)
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'voucher_taken')
    nothing_written(order)


def test_the_service_checks_again_under_the_lock_and_rolls_everything_back(bank, patient):
    order = cancelled_transfer(bank, patient, CODE)
    tps(bank, patient)
    finish(bank, CODE)
    with pytest.raises(service.ReopenRefused) as caught:
        service.reopen_and_pay(order, expected_version=order.version,
                               actor=service.admin_actor(ME))
    assert caught.value.reason == 'voucher_taken'
    nothing_written(order)
    assert [w.stage for w in work_orders(order)] == ['cancelled']


def test_a_race_the_database_refuses_is_the_matching_code(bank, patient, monkeypatch):
    """The voucher is taken after the checks passed: the constraint is the last word."""
    from subscriptions import vouchers
    order = cancelled_transfer(bank, patient, CODE)
    tps(bank, patient)
    finish(bank, CODE)
    monkeypatch.setattr(vouchers, '_retake_checks', lambda *args: None)
    monkeypatch.setattr(vouchers, 'retake_block', lambda *args: None)
    with pytest.raises(service.ReopenRefused) as caught:
        service.reopen_and_pay(order, expected_version=order.version,
                               actor=service.admin_actor(ME))
    assert caught.value.reason == 'voucher_taken'
    nothing_written(order)


def test_a_hook_that_raises_rolls_all_of_it_back(client, bank, patient):
    order = cancelled_transfer(bank, patient, CODE)

    def boom(paid):
        raise RuntimeError('boom')

    from payments import hooks
    real = invoices.issue_for_order
    hooks.unregister('paid', 'invoice_issue')
    hooks.register('paid', 'invoice_issue', boom)
    try:
        response = post(client, body(order))
    finally:
        hooks.unregister('paid', 'invoice_issue')
        hooks.register('paid', 'invoice_issue', real)
    assert (response.status_code, code(response)) == (409, 'refused')
    nothing_written(order)
    assert VoucherRedemption.objects.get(order_id=order.pk).state == 'released'
    assert [w.stage for w in work_orders(order)] == ['cancelled']
    assert Payment.objects.get(order=order).state == 'closed'


# --- Stale, replay, numbering, roles ------------------------------------------------------------

def test_an_old_version_is_stale_and_nothing_is_written(client, bank, patient):
    order = cancelled_transfer(bank, patient)
    response = post(client, body(order, expected=order.version - 1))
    assert (response.status_code, code(response)) == (409, 'stale_version')
    assert response.json()['current_version'] == order.version
    nothing_written(order)


def test_the_same_key_again_returns_the_stored_answer(client, bank, patient):
    order = cancelled_transfer(bank, patient)
    request = body(order)
    first = post(client, request)
    again = post(client, request)
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()
    assert Invoice.objects.filter(order=order).count() == 1
    assert order.changes.filter(event='reopened').count() == 1
    assert OutboxEvent.objects.filter(type='payment.confirmed').count() == 1


def test_numbering_on_hold_writes_nothing(client, bank, patient):
    order = cancelled_transfer(bank, patient, CODE)
    invoices.hold_numbering()
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (503, 'numbering_on_hold')
    nothing_written(order)
    assert VoucherRedemption.objects.get(order_id=order.pk).state == 'released'


@pytest.mark.parametrize('role', ['commercial_manager', 'commercial_regional_manager',
                                  'clinical_manager', 'clinical_user'])
def test_other_roles_are_forbidden(client, bank, patient, role):
    order = cancelled_transfer(bank, patient)
    response = post(client, body(order), role=role)
    assert (response.status_code, code(response)) == (403, 'forbidden')
    nothing_written(order)


def test_the_sysadmin_may_reopen_too(client, bank, patient):
    order = cancelled_transfer(bank, patient)
    assert post(client, body(order), role='sysadmin').status_code == 200
    assert fresh(order).state == 'paid'


@pytest.mark.parametrize('extra', [{'refund_reason': 'error'}, {'refund_note': 'x'},
                                   {'total': '1.00'}])
def test_a_reopen_with_a_refund_field_or_a_price_is_refused(client, bank, patient, extra):
    order = cancelled_transfer(bank, patient)
    response = post(client, body(order, **extra))
    assert response.status_code in (400, 403), response.content
    nothing_written(order)


def test_a_doctor_cannot_record_a_late_transfer(bank, patient):
    order = cancelled_transfer(bank, patient)
    with pytest.raises(service.InvalidActor):
        service.reopen_and_pay(order, expected_version=order.version,
                               actor=service.doctor_actor(bank))
    nothing_written(order)


from patients.tests.test_ice_deduction import doc  # noqa: F401,E402


# --- The included case and the ICE credit (route level) ---------------------------------------

@pytest.fixture
def allowance(bank, monkeypatch):
    """Two included cases for the doctor (an upfront term grant counting today), and every
    service line of an order is an included case (`included_lines`)."""
    from datetime import timedelta
    from catalogue import resolver
    from subscriptions import included
    source = uuid.uuid4()
    today = resolver.today()
    CaseGrant.objects.create(
        doctor_uid=bank.uid, source=CaseGrant.SUBSCRIPTION_TERM if hasattr(
            CaseGrant, 'SUBSCRIPTION_TERM') else included.SUBSCRIPTION_TERM,
        source_id=source, category=resolver.normal_category(included.DEFAULT_CATEGORY),
        count=2, accrual=included.UPFRONT, starts_on=today - timedelta(days=30),
        ends_on=today + timedelta(days=300))
    monkeypatch.setattr(included, '_term_sources', lambda user, day: [source])
    return bank


def test_a_spent_included_case_refuses_at_the_route_and_nothing_moves(
        client, allowance, bank, patient, included_lines):  # noqa: F811
    from datetime import timedelta
    from catalogue import resolver
    order = cancelled_transfer(bank, patient)
    assert [u.state for u in CaseUse.objects.filter(order_id=order.pk)] == ['released']
    over = resolver.today() - timedelta(days=1)
    CaseGrant.objects.update(starts_on=over - timedelta(days=30), ends_on=over)
    assert read(client, order).json()['data']['reopen_block'] == 'included_taken'
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'included_taken')
    nothing_written(order)
    assert [u.state for u in CaseUse.objects.filter(order_id=order.pk)] == ['released']
    assert [w.stage for w in work_orders(order)] == ['cancelled']


def test_a_taken_ice_credit_refuses_at_the_route_and_nothing_moves(client, doc, bank, patient):
    from patients.models import IceDeduction
    from patients.tests.test_ice_deduction import paid_ice
    doctor = bank
    paid_ice(doctor, patient)
    order = cancelled_transfer(doctor, patient)
    assert IceDeduction.objects.get(order_id=order.pk).state == 'released'
    tps(doctor, patient)
    other = finish(doctor)  # the released ICE is free: another order holds it now
    assert IceDeduction.objects.get(order_id=other.pk).state == 'reserved'
    assert read(client, order).json()['data']['reopen_block'] == 'ice_taken'
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'ice_taken')
    nothing_written(order)
    assert IceDeduction.objects.get(order_id=order.pk).state == 'released'


def test_acceptance_a_voucher_and_an_included_case_are_taken_back_through_the_route(
        client, allowance, bank, patient, included_lines):  # noqa: F811
    order = cancelled_transfer(bank, patient, CODE)
    assert order.voucher_taken > 0
    assert VoucherRedemption.objects.get(order_id=order.pk).state == 'released'
    assert [u.state for u in CaseUse.objects.filter(order_id=order.pk)] == ['released']
    response = post(client, body(order))
    assert response.status_code == 200, response.content
    paid = fresh(order)
    assert paid.state == 'paid' and Invoice.objects.filter(order=order).count() == 1
    assert VoucherRedemption.objects.get(order_id=order.pk).state == 'consumed'
    assert [u.state for u in CaseUse.objects.filter(order_id=order.pk)] == ['consumed']
    assert sorted(w.stage for w in work_orders(order)) == ['cancelled', 'pending_assignment']
    assert RemoteWrite.objects.count() == 1
