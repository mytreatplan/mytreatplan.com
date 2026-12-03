"""Cancel a paid order with a full refund (epic-sales-finance 13.4; mytp_core 0.50.0, resource
`sale_order`): the signed POST of the sale-orders route, one test (or more) per row of the plan's
matrix. The refund runs outside any transaction with the key and the access log committed
first; the `refunded` receiver of `patients` cancels the order's work orders in the settlement
(it never refuses: an approved one is left as it is, with a Sentry alert). The admin site is played by its signing key; the gateways
are the fake one and a fake Redsys; no test reaches the network."""
import json
import urllib.error
import uuid

import pytest
from django.db import transaction

from cart.tests.test_checkout import bank, by_transfer, finish, ready, tps  # noqa: F401
from integration import sale_orders
from integration.models import RemoteAccess, RemoteWrite
from integration.tests.snapshot_rows import ADMIN
from invoices import service as invoices
from invoices.models import Invoice
from mytp_core import interface, stages
from mytp_core.contracts import RemoteRecord, SaleOrderData
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403
from payments import fake, gateways, service, webhooks
from payments.models import Order, Payment, Refund
from payments.tests.test_redsys import FakeRedsys, paid as paid_redsys, redsys_on, sentry  # noqa: F401
from payments.tests.test_webhooks import attempt, last_log

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('portal_urls', 'admin_site', 'clear_cache')]

URL = '/api/v1/remote/sale-orders'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
NOTE = 'confidential finance note 7731'


@pytest.fixture
def admin_site(interface_settings):
    interface_settings.INTERFACE_ADMIN_SITE = 'admindev'
    return interface_settings


def scope(role='financial_manager', sub=ME, regions=('ae', 'eu')):
    return {'sub': sub, 'role': role, 'regions': list(regions)}


def _headers(method, path, raw, extra):
    token = interface.sign_request(method, path, raw, audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=extra)
    return {'HTTP_AUTHORIZATION': interface.authorization_header(token),
            'REMOTE_ADDR': '203.0.113.9', 'HTTP_USER_AGENT': 'mytp-admindev-test'}


def read(client, order, **kwargs):
    path = f'{URL}?id={order.pk}'
    return client.get(path, **_headers('GET', path, b'', scope(**kwargs)))


def body(order, reason='cancellation', note=None, expected=None, key=None, **changes):
    request = {'idempotency_key': key or str(uuid.uuid4()),
               'expected_version': order.version if expected is None else expected,
               'object_id': str(order.pk),
               'changes': {'state': 'refunded', 'refund_reason': reason, **changes}}
    if note is not None:
        request['changes']['refund_note'] = note
    return request


def post(client, request, **kwargs):
    raw = interface.json_body(request)
    return client.generic('POST', URL, raw, content_type='application/json',
                          **_headers('POST', URL, raw, scope(**kwargs)))


def code(response):
    return response.json()['error']['code']


def fresh(order):
    return Order.objects.get(pk=order.pk)


def paid_card(doctor, patient, *, tps_for=None):
    """A paid fake-card order of a TPS for `patient`: its payment confirmed (as the webhook
    leaves it), its invoice issued and its work order live in `pending_assignment`."""
    tps(doctor, patient)
    order = finish(doctor)
    order, payment = attempt(doctor, 'fake', order=order)
    fake.pay(payment)
    webhooks.process(last_log().pk)
    order = fresh(order)
    assert order.state == 'paid' and Payment.objects.get(pk=payment.pk).state == 'confirmed'
    return order


def paid_bank(doctor, patient):
    tps(doctor, patient)
    order = by_transfer(finish(doctor), doctor)
    return service.mark_transfer_paid(order, order.total, expected_version=order.version,
                                      actor=service.admin_actor(ME))


def work_orders(order):
    return list(WorkOrder.objects.filter(order_id=order.pk).order_by('created_at', 'id'))


def swap_refund(monkeypatch, fn):
    adapter = gateways.adapter('fake')
    monkeypatch.setitem(gateways._registry, 'fake', gateways.Adapter(
        **{**adapter.__dict__, 'refund': fn}))


def nothing_written(order):
    assert fresh(order).state == 'paid'
    assert not Refund.objects.filter(order=order).exists()
    assert not Invoice.objects.filter(kind='credit_note').exists()
    assert not RemoteWrite.objects.exists()


# --- The read: why the cancel is offered or not ----------------------------------------------

def test_a_paid_card_order_is_cancellable_and_says_the_refund_is_by_the_gateway(
        client, ready, patient):
    order = paid_card(ready, patient)
    assert sale_orders.cancel_block(order) is None
    data = read(client, order).json()['data']
    SaleOrderData.model_validate(data)
    assert (data['cancel_block'], data['refund_state'], data['refund_by_hand']) == (
        None, None, False)
    assert data['refund_reason'] is None and data['refund_note'] is None


def test_a_bank_transfer_order_is_refunded_by_hand(client, bank, patient):
    order = paid_bank(bank, patient)
    data = read(client, order).json()['data']
    assert (data['cancel_block'], data['refund_by_hand']) == (None, True)


def test_why_not(client, ready, patient):
    order = paid_card(ready, patient)
    Order.objects.filter(pk=order.pk).update(kind=Order.SUBSCRIPTION)
    assert read(client, order).json()['data']['cancel_block'] == 'subscription'
    Order.objects.filter(pk=order.pk).update(kind=Order.SERVICE)
    WorkOrder.objects.filter(order_id=order.pk).update(stage=stages.APPROVED)
    assert read(client, order).json()['data']['cancel_block'] == 'case_approved'
    Refund.objects.create(order=order, amount=order.total, currency=order.currency,
                          reason='error', actor_type='admin', state='needs_attention')
    data = read(client, order).json()['data']
    assert (data['cancel_block'], data['refund_state']) == ('refund_open', 'needs_attention')
    Order.objects.filter(pk=order.pk).update(state=Order.PENDING_PAYMENT)
    assert read(client, order).json()['data']['cancel_block'] == 'not_paid'


# --- Card order, nothing approved --------------------------------------------------------------

def test_a_card_order_is_refunded_its_work_orders_cancelled_and_it_is_all_logged(
        client, ready, patient, monkeypatch):
    order = paid_card(ready, patient)
    live = work_orders(order)
    assert [w.stage for w in live] == ['pending_assignment']
    seen = []
    adapter = gateways.adapter('fake')

    def spy(payment, amount):
        # The gateway is called outside any transaction, with the key and the access log
        # already committed.
        seen.append((transaction.get_connection().in_atomic_block,
                     RemoteWrite.objects.count(),
                     RemoteAccess.objects.filter(resource='sale_order',
                                                 outcome='granted').count()))
        return adapter.refund(payment, amount)

    swap_refund(monkeypatch, spy)
    response = post(client, body(order, note=NOTE))
    assert response.status_code == 200, response.content
    assert 'no-store' in response['Cache-Control']
    assert seen == [(False, 1, 1)]
    record = RemoteRecord.model_validate(response.json())
    assert record.data['state'] == 'refunded' and record.version == fresh(order).version
    assert (record.data['refund_state'], record.data['cancel_block']) == ('done', 'not_paid')
    SaleOrderData.model_validate(record.data)

    done = fresh(order)
    assert done.state == 'refunded' and done.refunded_at is not None
    refund = Refund.objects.get(order=order)
    assert (refund.state, refund.manual, refund.reason, refund.note) == (
        'done', False, 'cancellation', NOTE)
    assert refund.credit_note.kind == 'credit_note' and refund.actor_uuid == uuid.UUID(ME)
    assert [w.stage for w in work_orders(order)] == ['cancelled']
    # The work-order event went out as for any move.
    from integration.models import OutboxEvent
    assert OutboxEvent.objects.filter(type='work_order.stage_changed').exists()
    # The key holds the answer.
    assert RemoteWrite.objects.get().response['data']['state'] == 'refunded'
    # One granted write row, the field names only: no note, anywhere in the log.
    granted = list(RemoteAccess.objects.filter(operation='write', outcome='granted'))
    assert len(granted) == 1 and granted[0].access_reason == (
        'write:refund_note,refund_reason,state')
    for row in RemoteAccess.objects.all():
        assert NOTE not in json.dumps([str(getattr(row, f.name))
                                       for f in RemoteAccess._meta.fields])


def test_every_non_final_work_order_is_cancelled_and_a_closed_one_is_left(
        client, ready, patient):
    order = paid_card(ready, patient)
    first = work_orders(order)[0]
    WorkOrder.objects.filter(pk=first.pk).update(stage=stages.IN_DEVELOPMENT)
    closed = WorkOrder.objects.get(pk=first.pk)
    closed.pk, closed.order_line_id, closed.stage = uuid.uuid4(), None, stages.CLOSED
    closed.save(force_insert=True)
    assert post(client, body(order, reason='goodwill')).status_code == 200
    assert sorted(w.stage for w in work_orders(order)) == ['cancelled', 'closed']
    assert Refund.objects.get(order=order).reason == 'goodwill'


# --- Bank transfer -----------------------------------------------------------------------------

def test_a_bank_transfer_order_is_refunded_by_hand_with_a_note(client, bank, patient):
    order = paid_bank(bank, patient)
    response = post(client, body(order, reason='error', note=NOTE))
    assert response.status_code == 200, response.content
    refund = Refund.objects.get(order=order)
    assert (refund.state, refund.manual, refund.note) == ('done', True, NOTE)
    assert fresh(order).state == 'refunded' and refund.credit_note_id
    assert [w.stage for w in work_orders(order)] == ['cancelled']


@pytest.mark.parametrize('note', [None, '', '   '])
def test_a_refund_by_hand_without_a_note_is_note_required_and_nothing_is_written(
        client, bank, patient, note):
    order = paid_bank(bank, patient)
    response = post(client, body(order, note=note))
    assert (response.status_code, code(response)) == (400, 'note_required')
    nothing_written(order)
    assert [w.stage for w in work_orders(order)] == ['pending_assignment']
    assert RemoteAccess.objects.filter(outcome='refused', reason='note_required').count() == 1


# --- Approved case -----------------------------------------------------------------------------

def test_an_approved_work_order_refuses_a_forced_write(client, ready, patient, monkeypatch):
    order = paid_card(ready, patient)
    WorkOrder.objects.filter(order_id=order.pk).update(stage=stages.APPROVED)
    called = []
    swap_refund(monkeypatch, lambda payment, amount: called.append(1))
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'case_approved')
    assert not called
    nothing_written(order)
    assert [w.stage for w in work_orders(order)] == ['approved']


def test_approved_between_the_check_and_the_settlement_still_settles(
        client, ready, patient, monkeypatch, sentry):  # noqa: F811
    order = paid_card(ready, patient)
    WorkOrder.objects.filter(order_id=order.pk).update(stage=stages.APPROVED)
    real = sale_orders.has_approved_work_order
    calls = []

    def once_false(checked):
        calls.append(1)
        return False if len(calls) == 1 else real(checked)

    monkeypatch.setattr(sale_orders, 'has_approved_work_order', once_false)
    response = post(client, body(order))
    # The gateway refunded; the receiver does not refuse: the refund settles, the approved
    # (final) work order is left as it is and one alert names the order by its UUID.
    assert response.status_code == 200, response.content
    data = response.json()['data']
    assert (data['state'], data['refund_state']) == ('refunded', 'done')
    row = Refund.objects.get(order=order)
    assert row.state == 'done' and row.gateway_refund_id and row.credit_note_id
    assert fresh(order).state == 'refunded' and Invoice.objects.filter(kind='credit_note')
    assert [w.stage for w in work_orders(order)] == ['approved']
    assert sentry == [f'payment refunded with an approved work order left as it is: '
                      f'order {order.pk}']


def test_approved_between_the_check_and_the_settlement_of_a_manual_refund_settles(
        client, bank, patient, monkeypatch, sentry):  # noqa: F811
    order = paid_bank(bank, patient)
    WorkOrder.objects.filter(order_id=order.pk).update(stage=stages.APPROVED)
    real = sale_orders.has_approved_work_order
    calls = []
    monkeypatch.setattr(sale_orders, 'has_approved_work_order',
                        lambda o: False if not calls.append(1) and len(calls) == 1 else real(o))
    response = post(client, body(order, note=NOTE))
    assert response.status_code == 200, response.content
    assert Refund.objects.get(order=order).state == 'done'
    assert fresh(order).state == 'refunded' and Invoice.objects.filter(kind='credit_note')
    assert [w.stage for w in work_orders(order)] == ['approved']
    assert len(sentry) == 1 and NOTE not in sentry[0]


# --- Subscription, open refund ----------------------------------------------------------------

def test_a_subscription_order_is_refused(client, ready, patient, monkeypatch):
    order = paid_card(ready, patient)
    Order.objects.filter(pk=order.pk).update(kind=Order.SUBSCRIPTION)
    order = fresh(order)
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'subscription_order')
    nothing_written(order)


@pytest.mark.parametrize('state', ['pending', 'needs_attention'])
def test_an_open_refund_refuses(client, ready, patient, state):
    order = paid_card(ready, patient)
    Refund.objects.create(order=order, amount=order.total, currency=order.currency,
                          reason='error', actor_type='admin', state=state)
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'refund_open')
    assert fresh(order).state == 'paid' and Refund.objects.count() == 1
    assert not RemoteWrite.objects.exists()


# --- The gateway ------------------------------------------------------------------------------

def test_a_gateway_that_refuses_fails_the_refund_and_staff_can_try_again(
        client, ready, patient, monkeypatch):
    order = paid_card(ready, patient)
    adapter = gateways.adapter('fake')

    def refuse(payment, amount):
        raise gateways.GatewayError('no')

    swap_refund(monkeypatch, refuse)
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'refund_refused')
    assert (Refund.objects.get().state, fresh(order).state) == ('failed', 'paid')
    assert not Invoice.objects.filter(kind='credit_note') and not RemoteWrite.objects.exists()
    assert [w.stage for w in work_orders(order)] == ['pending_assignment']
    swap_refund(monkeypatch, adapter.refund)
    again = post(client, body(order))
    assert again.status_code == 200 and fresh(order).state == 'refunded'


def test_a_gateway_with_no_answer_is_a_success_that_asks_to_resolve(
        client, ready, patient, monkeypatch, sentry):  # noqa: F811
    order = paid_card(ready, patient)

    def silent(payment, amount):
        raise gateways.GatewayUnknown('timed out')

    swap_refund(monkeypatch, silent)
    response = post(client, body(order))
    assert response.status_code == 200
    data = response.json()['data']
    assert (data['refund_state'], data['cancel_block'], data['state']) == (
        'needs_attention', 'refund_open', 'paid')
    assert sentry == [f'payment refund has no usable gateway answer: order {order.pk}']
    assert [w.stage for w in work_orders(order)] == ['pending_assignment']
    # A second try is refused while it is open.
    assert code(post(client, body(fresh(order)))) == 'refund_open'


def test_a_redsys_timeout_is_a_success_that_asks_to_resolve(
        client, doctor, entity, redsys_on, monkeypatch, sentry):  # noqa: F811
    order, _payment = paid_redsys(doctor)
    monkeypatch.setattr('accounts.http.post_json',
                        FakeRedsys(fault=urllib.error.URLError('timed out')))
    response = post(client, body(fresh(order)))
    assert response.status_code == 200, response.content
    data = response.json()['data']
    assert (data['refund_state'], data['cancel_block']) == ('needs_attention', 'refund_open')
    assert fresh(order).state == 'paid'


def test_a_redsys_order_is_refunded_through_redsys(
        client, doctor, entity, redsys_on, monkeypatch):  # noqa: F811
    order, _payment = paid_redsys(doctor)
    monkeypatch.setattr('accounts.http.post_json', FakeRedsys())
    assert sale_orders.refund_by_hand(fresh(order)) is False
    assert post(client, body(fresh(order))).status_code == 200
    assert fresh(order).state == 'refunded'


# --- Stale, replay, key ------------------------------------------------------------------------

def test_a_stale_version_is_a_409_with_the_current_one_and_nothing_moves(
        client, ready, patient):
    order = paid_card(ready, patient)
    response = post(client, body(order, expected=order.version - 1))
    assert (response.status_code, code(response)) == (409, 'stale_version')
    assert response.json()['current_version'] == order.version
    nothing_written(order)


def test_the_same_key_again_returns_the_stored_answer_and_refunds_once(
        client, ready, patient, monkeypatch):
    order = paid_card(ready, patient)
    calls = []
    adapter = gateways.adapter('fake')
    swap_refund(monkeypatch, lambda payment, amount: calls.append(1) or adapter.refund(
        payment, amount))
    request = body(order)
    first = post(client, request)
    second = post(client, request)
    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json() == first.json() and len(calls) == 1
    assert Refund.objects.filter(order=order).count() == 1
    replay = RemoteAccess.objects.filter(operation='write', outcome='granted',
                                         access_reason__startswith='replay:')
    assert replay.count() == 1


def test_the_same_key_with_another_body_is_422(client, ready, patient):
    order = paid_card(ready, patient)
    request = body(order, reason='goodwill')
    assert post(client, request).status_code == 200
    other = {**request, 'changes': {**request['changes'], 'refund_reason': 'error'}}
    response = post(client, other)
    assert (response.status_code, code(response)) == (422, 'idempotency_key_reused')


def test_a_key_still_running_is_refund_open(client, ready, patient):
    order = paid_card(ready, patient)
    request = body(order)
    from integration.remote import request_hash
    from mytp_core.contracts import RemoteWriteRequest
    write = RemoteWriteRequest.model_validate(request)
    RemoteWrite.objects.create(actor_uuid=ME, idempotency_key=request['idempotency_key'],
                               resource='sale_order', object_id=str(order.pk),
                               request_hash=request_hash('sale_order', write), status=200,
                               response={})
    response = post(client, request)
    assert (response.status_code, code(response)) == (409, 'refund_open')
    assert fresh(order).state == 'paid' and not Refund.objects.exists()


def test_an_order_that_is_not_paid_is_stale(client, ready, patient):
    order = paid_card(ready, patient)
    Order.objects.filter(pk=order.pk).update(state=Order.PENDING_PAYMENT)
    order = fresh(order)
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (409, 'stale_version')
    assert not Refund.objects.exists()


# --- Numbering, roles, the body ---------------------------------------------------------------

def test_numbering_on_hold_writes_nothing(client, ready, patient, monkeypatch):
    order = paid_card(ready, patient)
    monkeypatch.setattr(invoices, 'numbering_on_hold', lambda: True)
    response = post(client, body(order))
    assert (response.status_code, code(response)) == (503, 'numbering_on_hold')
    nothing_written(order)


@pytest.mark.parametrize('role', ['commercial_manager', 'commercial_regional_manager',
                                  'clinical_manager', 'clinical_user'])
def test_other_roles_are_forbidden(client, ready, patient, role):
    order = paid_card(ready, patient)
    response = post(client, body(order), role=role)
    assert (response.status_code, code(response)) == (403, 'forbidden')
    nothing_written(order)
    assert RemoteAccess.objects.filter(outcome='refused', reason__in=(
        'role', 'field')).exists() or role == 'commercial_regional_manager'


def test_a_sysadmin_may_refund(client, ready, patient):
    order = paid_card(ready, patient)
    assert post(client, body(order), role='sysadmin').status_code == 200


@pytest.mark.parametrize('changes', [
    {'state': 'refunded'}, {'state': 'paid', 'refund_reason': 'error'},
    {'state': 'refunded', 'refund_reason': 'other'},
    {'state': 'refunded', 'refund_reason': 'error', 'refund_note': 'x' * 501},
    {'state': 'refunded', 'refund_reason': 'error', 'total': '1.00'}])
def test_a_body_that_is_not_the_refund_change_is_refused(client, ready, patient, changes):
    order = paid_card(ready, patient)
    request = {**body(order), 'changes': changes}
    response = post(client, request)
    assert response.status_code in (400, 403), response.content
    nothing_written(order)


def test_an_unknown_order_is_404(client, db):
    request = {'idempotency_key': str(uuid.uuid4()), 'expected_version': 1,
               'object_id': str(uuid.uuid4()),
               'changes': {'state': 'refunded', 'refund_reason': 'error'}}
    assert post(client, request).status_code == 404


def test_no_refund_inside_a_transaction_is_ever_attempted(client, ready, patient):
    """The write itself never runs inside an atomic block (the portal's refund refuses it)."""
    order = paid_card(ready, patient)
    assert post(client, body(order)).status_code == 200
