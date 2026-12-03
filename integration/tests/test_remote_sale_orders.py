"""Sale orders on the admin site (epic-sales-finance 13.1; mytp_core 0.44.0, resource
`sale_order`): the list read (signed, only the orders ever placed, newest first, closed
filters, each order in the access log, no lines, no patient name), the single read with its
lines, the REGIONS scope on the client's HOME region (here and for pending transfers), and
their refusals. The admin site is played by its signing key; no test reaches the network."""
import json
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from integration import sale_orders
from integration.models import RemoteAccess
from integration.tests.snapshot_rows import ADMIN
from mytp_core import interface
from mytp_core.contracts import RemoteList, RemoteRecord, SaleOrderData, utc_text
from payments.models import Order, OrderLine
from payments.tests.conftest import *  # noqa: F401,F403  (the doctor, catalogue, hooks)
from payments.tests.test_bank_transfer import bank, start_transfer
from payments.tests.test_service import new, pay
from subscriptions.tests.helpers import doctor as make_doctor

__all__ = ['bank']

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls', 'admin_site')]

URL = '/api/v1/remote/sale-orders'
ME = '6f1c2b8a-3d4e-4f5a-9b6c-7d8e9f0a1b2c'
LIST_FIELDS = ['cancel_block', 'cancelled_at', 'client_uid', 'company_code', 'created_at',
               'expired_at', 'gateway', 'home_region', 'kind', 'net_total', 'paid_at',
               'pending_at', 'reference', 'refund_by_hand', 'refund_note', 'refund_reason',
               'refund_state', 'refunded_at', 'reopen_block', 'state', 'total', 'vat_total']
# A role that only reads has no refund_reason / refund_note (the names of the refund change).
READ_FIELDS = [name for name in LIST_FIELDS if name not in ('refund_note', 'refund_reason')]
ONE_FIELDS = sorted(LIST_FIELDS + ['lines'])


@pytest.fixture
def admin_site(interface_settings):
    interface_settings.INTERFACE_ADMIN_SITE = 'admindev'
    return interface_settings


def scope(role='financial_manager', sub=ME, regions=('ae', 'eu')):
    return {'sub': sub, 'role': role, 'regions': list(regions)}


def get(client, query='', **kwargs):
    path = URL + query
    token = interface.sign_request('GET', path, b'', audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=scope(**kwargs))
    return client.get(path, HTTP_AUTHORIZATION=interface.authorization_header(token),
                      REMOTE_ADDR='203.0.113.9', HTTP_USER_AGENT='mytp-admindev-test')


def ids(response):
    return [record['object_id'] for record in response.json()['records']]


def rows(**filters):
    return list(RemoteAccess.objects.filter(**filters).order_by('at', 'id'))


def ago(days):
    return timezone.now() - timedelta(days=days)


def place(order, days, **changes):
    """The order was placed `days` ago (pending), with `changes` on top."""
    Order.objects.filter(pk=order.pk).update(
        pending_at=ago(days), state=Order.PENDING_PAYMENT, **changes)
    order.refresh_from_db()
    return order


@pytest.fixture
def orders(doctor, entity, bank):
    """A doctor's orders: an open cart (never placed), a pending transfer placed 5 days
    ago, a paid card order placed 3 days ago, an order paid with no pending date (a free one,
    paid 1 day ago) and a cancelled order placed 9 days ago."""
    cart = new(doctor)
    transfer = place(start_transfer(doctor), 5)
    paid = pay(new(doctor), doctor)
    Order.objects.filter(pk=paid.pk).update(pending_at=ago(3), paid_at=ago(2))
    free = new(doctor)
    Order.objects.filter(pk=free.pk).update(state=Order.PAID, paid_at=ago(1), gateway='',
                                            total=0, net_total=0, vat_total=0)
    cancelled = new(doctor)
    Order.objects.filter(pk=cancelled.pk).update(
        state=Order.CANCELLED, pending_at=ago(9), cancelled_at=ago(8), gateway='redsys')
    return {name: Order.objects.get(pk=order.pk) for name, order in {
        'cart': cart, 'transfer': transfer, 'paid': paid, 'free': free,
        'cancelled': cancelled}.items()}


# --- List -------------------------------------------------------------------------------

def test_the_list_has_every_placed_order_newest_first(client, doctor, orders):
    response = get(client)
    assert response.status_code == 200
    assert 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteList.model_validate(answer)
    assert (answer['resource'], answer['region'], answer['fields'], answer['truncated']) == (
        'sale_order', 'eu', LIST_FIELDS, False)
    # Placed date: pending_at, else paid_at: free (1 d), paid (3 d), transfer (5 d),
    # cancelled (9 d). The open cart was never placed.
    assert ids(response) == [str(orders[name].pk) for name in
                             ('free', 'paid', 'transfer', 'cancelled')]
    assert str(orders['cart'].pk) not in ids(response)
    record = answer['records'][2]
    transfer = orders['transfer']
    assert record['version'] == transfer.version
    assert record['data'] == {
        'reference': transfer.reference, 'client_uid': str(doctor.uid), 'home_region': 'eu',
        'kind': 'service', 'state': 'pending_payment', 'gateway': 'bank_transfer',
        'company_code': transfer.company_code,
        'net_total': {'amount': str(transfer.net_total), 'currency': 'EUR'},
        'vat_total': {'amount': str(transfer.vat_total), 'currency': 'EUR'},
        'total': {'amount': str(transfer.total), 'currency': 'EUR'},
        'created_at': utc_text(transfer.created_at),
        'pending_at': utc_text(transfer.pending_at), 'paid_at': None,
        'cancelled_at': None, 'expired_at': None, 'refunded_at': None,
        'refund_state': None, 'cancel_block': None, 'reopen_block': None,
        'refund_by_hand': None,  # single read only
        'refund_reason': None, 'refund_note': None}
    SaleOrderData.model_validate(record['data'])
    assert 'lines' not in record['data']


def test_a_never_placed_expired_cart_is_not_a_sale_order(client, orders):
    expired = new(orders['cart'].user)
    Order.objects.filter(pk=expired.pk).update(state=Order.EXPIRED, expired_at=ago(1))
    assert str(expired.pk) not in ids(get(client))


def test_every_listed_order_is_in_the_access_log_without_lines(client, orders):
    get(client, role='commercial_manager')
    logged = rows()
    assert sorted(r.object_id for r in logged) == sorted(
        str(orders[name].pk) for name in ('free', 'paid', 'transfer', 'cancelled'))
    for row in logged:
        assert (row.operation, row.outcome, row.actor_type, str(row.actor_uuid), row.role,
                row.resource, row.fields, row.access_reason, row.source_site) == (
            'read', 'granted', 'admin', ME, 'commercial_manager', 'sale_order',
            READ_FIELDS, 'list', 'admindev')


def test_an_empty_list_is_logged_once(client, db):
    response = get(client)
    assert response.status_code == 200 and response.json()['records'] == []
    (row,) = rows()
    assert (row.outcome, row.object_id, row.access_reason) == ('granted', '', 'list')


@pytest.mark.parametrize('query, names', [
    ('?state=paid', ['free', 'paid']),
    ('?state=pending_payment', ['transfer']),
    ('?state=cancelled', ['cancelled']),
    ('?state=expired', []),
    ('?gateway=bank_transfer', ['transfer']),
    ('?gateway=redsys', ['cancelled']),
    ('?gateway=', ['free']),
    ('?state=pending_payment&gateway=bank_transfer', ['transfer']),
    ('?state=paid&gateway=bank_transfer', []),
    ('?company=ES', ['free', 'paid', 'transfer', 'cancelled']),
    ('?company=IE', []),
])
def test_the_list_filters_on_the_portal(client, orders, query, names):
    assert ids(get(client, query)) == [str(orders[name].pk) for name in names]


def test_the_placed_dates_are_bounds_in_utc_instants(client, orders):
    def at(days):
        return utc_text(ago(days))
    assert ids(get(client, f'?placed_from={at(4)}')) == [
        str(orders[n].pk) for n in ('free', 'paid')]
    assert ids(get(client, f'?placed_before={at(4)}')) == [
        str(orders[n].pk) for n in ('transfer', 'cancelled')]
    assert ids(get(client, f'?placed_from={at(6)}&placed_before={at(4)}')) == [
        str(orders['transfer'].pk)]
    # The placed date of an order with no pending date is its paid date.
    assert ids(get(client, f'?placed_from={at(1.5)}')) == [str(orders['free'].pk)]


def test_the_lower_bound_is_included_and_the_upper_excluded(client, orders):
    placed = utc_text(sale_orders.load(orders['transfer'].pk).placed_at)
    assert str(orders['transfer'].pk) in ids(get(client, f'?placed_from={placed}'))
    assert str(orders['transfer'].pk) not in ids(get(client, f'?placed_before={placed}'))


def test_an_exact_reference(client, orders):
    reference = orders['paid'].reference
    assert ids(get(client, f'?reference={reference}')) == [str(orders['paid'].pk)]
    assert ids(get(client, f'?reference={reference[:-1]}')) == []
    assert ids(get(client, '?reference=NOPE-1')) == []


@pytest.mark.parametrize('query', [
    '?unknown=1', '?state=open', '?state=', '?gateway=Bank', '?company=', '?reference=',
    '?placed_from=2026-11-01', '?placed_from=yesterday',
    '?placed_from=2026-11-02T00:00:00Z&placed_before=2026-11-01T00:00:00Z',
    '?state=paid&state=expired', '?limit=5',
])
def test_a_bad_query_is_a_400_and_no_data(client, orders, query):
    response = get(client, query)
    assert response.status_code == 400
    assert response.json()['error']['code'] == 'invalid_body'
    assert b'records' not in response.content and 'no-store' in response['Cache-Control']
    (row,) = rows()
    assert (row.outcome, row.reason, row.object_id) == ('refused', 'query', '')


def test_no_patient_name_and_no_lines_in_the_list(client, orders):
    text = get(client).content.decode()
    assert 'patient' not in text.lower() and '"lines"' not in text
    for record in json.loads(text)['records']:
        assert set(record['data']) == set(LIST_FIELDS)


def test_a_long_list_is_truncated(client, orders, monkeypatch):
    monkeypatch.setattr('integration.remote.MAX_LIST_RECORDS', 2)
    monkeypatch.setattr('mytp_core.contracts.remote.MAX_LIST_RECORDS', 2)
    answer = get(client).json()
    assert answer['truncated'] is True and len(answer['records']) == 2
    assert len(rows()) == 2


def test_no_list_when_the_access_log_cannot_be_written(client, orders, monkeypatch):
    from integration import access_log

    def broken(*args, **kwargs):
        raise access_log.AccessLogUnavailable('down')
    monkeypatch.setattr(access_log, 'record_granted_list', broken)
    response = get(client)
    assert response.status_code == 503
    assert b'records' not in response.content


@pytest.mark.parametrize('role, regions, reason', [
    ('clinical_manager', ('eu',), 'role'),
    ('clinical_user', ('eu',), 'role'),
    ('financial_manager', ('ae',), 'region'),
    ('commercial_manager', ('ae',), 'region'),
])
def test_the_list_is_refused_without_access(client, orders, role, regions, reason):
    response = get(client, role=role, regions=regions)
    assert response.status_code == 403
    assert response.json()['error']['code'] == 'forbidden'
    (row,) = rows()
    assert (row.outcome, row.reason) == ('refused', reason)


@pytest.mark.parametrize('role', ['sysadmin', 'financial_manager', 'commercial_manager'])
def test_the_all_roles_list_every_order(client, orders, role):
    assert len(ids(get(client, role=role))) == 4


def test_another_signed_peer_and_an_unsigned_request_are_refused(client, orders):
    from integration.tests.test_remote import DEV_AE
    token = interface.sign_request('GET', URL, b'', audience='dev', issuer='dev-ae',
                                   signing_key=DEV_AE, extra=scope())
    assert client.get(URL, HTTP_AUTHORIZATION=interface.authorization_header(token)
                      ).status_code == 401
    assert client.get(URL).status_code == 401


def test_the_route_is_get_and_post_only(client, orders):
    token = interface.sign_request('PUT', URL, b'{}', audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=scope())
    response = client.generic('PUT', URL, b'{}', content_type='application/json',
                              HTTP_AUTHORIZATION=interface.authorization_header(token))
    assert response.status_code == 405


# --- The Commercial Regional Manager: the client's home region ---------------------------

@pytest.fixture
def clients_of_two_regions(orders, catalogue_loaded):
    """The fixture's doctor is an `eu` client; an `ae` client has an order placed on this
    (the eu) portal and one with no home region yet ('')."""
    ae = make_doctor('ae-client@example.com')
    ae.__class__.objects.filter(pk=ae.pk).update(home_region='ae')
    ae_order = place(new(ae), 2)
    unfilled = make_doctor('old-client@example.com')
    unfilled.__class__.objects.filter(pk=unfilled.pk).update(home_region='')
    unfilled_order = place(new(unfilled), 4)
    return ae_order, unfilled_order


def test_a_regional_manager_lists_the_orders_of_their_home_region_clients(
        client, orders, clients_of_two_regions):
    ae_order, unfilled_order = clients_of_two_regions
    eu = ids(get(client, role='commercial_regional_manager', regions=('eu',)))
    # '' is this instance's region (as the client record the admin site holds).
    assert str(ae_order.pk) not in eu and str(unfilled_order.pk) in eu
    assert set(eu) == {str(orders[n].pk) for n in ('free', 'paid', 'transfer', 'cancelled')
                       } | {str(unfilled_order.pk)}
    ae = ids(get(client, role='commercial_regional_manager', regions=('ae',)))
    assert ae == [str(ae_order.pk)]
    both = ids(get(client, role='commercial_regional_manager', regions=('eu', 'ae')))
    assert len(both) == 6


def test_a_regional_manager_is_not_refused_a_portal_outside_their_regions(
        client, orders, clients_of_two_regions):
    """Only `ae` is theirs, yet this is the eu portal: the list is granted, and holds the
    `ae` client's order placed here."""
    ae_order, _ = clients_of_two_regions
    response = get(client, role='commercial_regional_manager', regions=('ae',))
    assert response.status_code == 200 and ids(response) == [str(ae_order.pk)]
    assert [r.object_id for r in rows()] == [str(ae_order.pk)]


def test_a_regional_manager_with_no_regions_lists_nothing(client, orders):
    response = get(client, role='commercial_regional_manager', regions=())
    assert response.status_code == 200 and ids(response) == []


def test_the_filters_and_the_home_region_apply_together(client, orders, clients_of_two_regions):
    ae_order, _ = clients_of_two_regions
    response = get(client, '?state=pending_payment', role='commercial_regional_manager',
                   regions=('ae',))
    assert ids(response) == [str(ae_order.pk)]
    response = get(client, '?state=paid', role='commercial_regional_manager',
                   regions=('ae',))
    assert ids(response) == []


def test_an_order_with_no_client_is_for_the_all_roles_only(client, orders):
    Order.objects.filter(pk=orders['paid'].pk).update(user=None)
    assert str(orders['paid'].pk) in ids(get(client))
    assert str(orders['paid'].pk) not in ids(
        get(client, role='commercial_regional_manager', regions=('eu',)))
    record = next(r for r in get(client).json()['records']
                  if r['object_id'] == str(orders['paid'].pk))
    assert record['data']['client_uid'] is None and record['data']['home_region'] is None
    SaleOrderData.model_validate(record['data'])


# --- Single read ------------------------------------------------------------------------

def one(client, order, **kwargs):
    return get(client, f'?id={order.pk}', **kwargs)


def test_one_order_comes_with_its_lines_and_version(client, doctor, orders):
    order = orders['transfer']
    OrderLine.objects.filter(order=order).update(patient_code='EU-7K3QX9MD',
                                                 work_order_id=uuid.UUID(int=5))
    response = one(client, order)
    assert response.status_code == 200 and 'no-store' in response['Cache-Control']
    answer = response.json()
    RemoteRecord.model_validate(answer)
    assert (answer['object_id'], answer['version'], answer['fields']) == (
        str(order.pk), order.version, ONE_FIELDS)
    SaleOrderData.model_validate(answer['data'])
    (line,) = answer['data']['lines']
    row = order.lines.get()
    assert line == {
        'position': 1, 'code': row.code, 'name': row.name, 'quantity': row.quantity,
        'net': {'amount': str(row.net), 'currency': 'EUR'},
        'vat_percent': '0.00', 'patient_code': 'EU-7K3QX9MD',
        'work_order_id': str(uuid.UUID(int=5)), 'included_case': False}
    assert not [name for name in line if 'name' in name and name != 'name']
    (logged,) = rows()
    assert (logged.resource, logged.object_id, logged.fields, logged.outcome) == (
        'sale_order', str(order.pk), ONE_FIELDS, 'granted')


def test_the_lines_are_in_position_order(client, orders):
    order = orders['paid']
    first = order.lines.get()
    OrderLine.objects.create(
        order=order, position=2, code='X', name='Second', quantity=2, list_amount=10,
        discount_percent=0, discount_amount=0, ice=0, voucher_share=0, net=10, vat_percent=21)
    OrderLine.objects.create(
        order=order, position=3, code='Y', name='Third', quantity=1, list_amount=1,
        discount_percent=0, discount_amount=0, ice=0, voucher_share=0, net=1, vat_percent=21,
        included_case=True)
    lines = one(client, order).json()['data']['lines']
    assert [line['position'] for line in lines] == [first.position, 2, 3]
    assert lines[1]['vat_percent'] == '21.00' and lines[2]['included_case'] is True


def test_an_open_cart_and_an_unknown_order_are_not_found(client, orders):
    for target in (orders['cart'].pk, uuid.uuid4(), 'not-a-uuid', ''):
        response = get(client, f'?id={target}')
        assert response.status_code == 404
        assert response.json()['error']['code'] == 'not_found'
    assert {r.outcome for r in rows()} == {'refused'}


def test_a_regional_manager_reads_an_order_of_their_home_region_on_any_portal(
        client, orders, clients_of_two_regions):
    ae_order, unfilled_order = clients_of_two_regions
    # An `ae` client's order on the eu portal, read by the `ae` manager.
    assert one(client, ae_order, role='commercial_regional_manager',
               regions=('ae',)).status_code == 200
    assert one(client, orders['paid'], role='commercial_regional_manager',
               regions=('eu',)).status_code == 200
    assert one(client, unfilled_order, role='commercial_regional_manager',
               regions=('eu',)).status_code == 200


def test_a_regional_manager_cannot_read_an_order_of_another_home_region(
        client, orders, clients_of_two_regions):
    ae_order, _ = clients_of_two_regions
    response = one(client, ae_order, role='commercial_regional_manager', regions=('eu',))
    assert response.status_code == 403
    assert response.json()['error']['code'] == 'forbidden'
    assert b'lines' not in response.content
    (row,) = rows()
    assert (row.outcome, row.reason, row.object_id) == ('refused', 'region', str(ae_order.pk))


def test_a_read_of_an_order_with_no_client_is_refused_to_a_regional_manager(client, orders):
    Order.objects.filter(pk=orders['paid'].pk).update(user=None)
    assert one(client, orders['paid'], role='commercial_regional_manager',
               regions=('eu',)).status_code == 403
    assert one(client, orders['paid']).status_code == 200


@pytest.mark.parametrize('role, status', [
    ('sysadmin', 200), ('financial_manager', 200), ('commercial_manager', 200),
    ('clinical_manager', 403), ('clinical_user', 403)])
def test_who_reads_one(client, orders, role, status):
    assert one(client, orders['paid'], role=role, regions=('eu',)).status_code == status


def test_no_read_when_the_access_log_cannot_be_written(client, orders, monkeypatch):
    from integration import access_log

    def broken(*args, **kwargs):
        raise access_log.AccessLogUnavailable('down')
    monkeypatch.setattr(access_log, 'record_granted', broken)
    response = one(client, orders['paid'])
    assert response.status_code == 503 and b'lines' not in response.content


# --- Pending transfers follow the home region too ---------------------------------------

PENDING = '/api/v1/remote/pending-transfers'


def pending_get(client, path=PENDING, **kwargs):
    token = interface.sign_request('GET', path, b'', audience='dev', issuer='admindev',
                                   signing_key=ADMIN, extra=scope(**kwargs))
    return client.get(path, HTTP_AUTHORIZATION=interface.authorization_header(token))


def test_pending_transfers_are_listed_by_the_clients_home_region(client, doctor, bank,
                                                                  catalogue_loaded, entity):
    eu_order = start_transfer(doctor)
    ae = make_doctor('ae-client@example.com')
    ae.__class__.objects.filter(pk=ae.pk).update(home_region='ae')
    from accounts import fiscal
    from payments.tests.conftest import COMPANY
    fiscal.create(ae, dict(COMPANY))
    ae_order = start_transfer(ae)
    eu_only = pending_get(client, role='commercial_regional_manager', regions=('eu',))
    assert [r['object_id'] for r in eu_only.json()['records']] == [str(eu_order.pk)]
    ae_only = pending_get(client, role='commercial_regional_manager', regions=('ae',))
    assert [r['object_id'] for r in ae_only.json()['records']] == [str(ae_order.pk)]
    everyone = pending_get(client, role='commercial_manager', regions=('eu',))
    assert len(everyone.json()['records']) == 2
