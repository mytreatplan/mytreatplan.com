"""The `resend_invoices` command (mytp-core 0.59.0, epic-sales-finance 13.8): every invoice is
recorded again on the outbox with a higher aggregate version and the line costs."""
import io
from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command
from mytp_core.contracts import INVOICE_ISSUED

from integration.models import OutboxEvent
from invoices import feed
from invoices import service as invoices
from invoices.models import Invoice
from invoices.tests.test_feed import BUYER, do_refund, paid_fake
from payments import service
from payments.models import OrderLine
from payments.tests.conftest import *  # noqa: F401,F403

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('clear_cache', 'portal_urls')]


@pytest.fixture(autouse=True)
def fake_gateway(fake_on):
    return fake_on


def run(*args):
    out = io.StringIO()
    call_command('resend_invoices', *args, stdout=out)
    return out.getvalue()


def sent():
    return list(OutboxEvent.objects.filter(type=INVOICE_ISSUED).order_by('id'))


@pytest.fixture
def issued(doctor, entity):
    """An order invoice, its credit note and a manual invoice, each sent once (version 1)."""
    order = paid_fake(doctor)
    do_refund(order, reason='goodwill')
    invoices.issue_manual('ES', BUYER, [{'name': 'Setup', 'net': '100.00',
                                         'vat_percent': '21.00'}], 'EUR',
                          service.SYSTEM_ACTOR)
    assert len(sent()) == 3
    OrderLine.objects.filter(order=order).update(provider_cost=Decimal('40.00'))
    return order


def test_a_dry_run_counts_and_sends_nothing(issued):
    assert run('--dry-run') == '3 invoice(s) would be sent again (dry run)\n'
    assert len(sent()) == 3


def test_every_invoice_is_sent_again_with_a_higher_version_and_its_costs(issued):
    before = len(sent())
    assert run() == '3 invoice(s) sent again, 0 failed\n'
    again = sent()[before:]
    assert len(again) == 3
    assert [e.aggregate_version for e in again] == [2, 2, 2]
    assert {e.aggregate_id for e in again} == set(Invoice.objects.values_list('pk', flat=True))
    by_kind = {e.payload['kind']: e.payload for e in again}
    order_line = issued.lines.get()
    assert order_line.provider_cost == Decimal('40.00')
    assert by_kind['order']['lines'][0]['provider_cost']['amount'] == '40.00'
    assert by_kind['credit_note']['lines'][0]['provider_cost']['amount'] == '-40.00'
    assert by_kind['manual']['lines'][0]['provider_cost'] == {
        'amount': '0.00', 'currency': 'EUR'}
    assert by_kind['manual']['lines'][0]['cost_complete'] is False
    # In issue order.
    issued_at = [(e.payload['issued_at'], e.payload['number']) for e in again]
    assert issued_at == sorted(issued_at)


def test_running_it_again_sends_higher_versions_with_the_same_content(issued):
    run()
    first = sent()[3:]
    run()
    second = sent()[6:]
    assert [e.aggregate_version for e in second] == [3, 3, 3]
    assert [e.payload for e in second] == [e.payload for e in first]


def test_a_failing_invoice_is_reported_and_the_rest_are_sent(issued, monkeypatch):
    real = feed.resend_invoice
    victim = Invoice.objects.order_by('issued_at', 'number', 'pk').first()

    def flaky(invoice):
        if invoice.pk == victim.pk:
            raise ValueError('buyer secret must not be printed')
        return real(invoice)

    monkeypatch.setattr(feed, 'resend_invoice', flaky)
    out, err = io.StringIO(), io.StringIO()
    with pytest.raises(CommandError, match='1 invoice'):
        call_command('resend_invoices', stdout=out, stderr=err)
    assert out.getvalue() == '2 invoice(s) sent again, 1 failed\n'
    assert err.getvalue() == f'invoice {victim.number}: not sent (ValueError)\n'
    assert len(sent()) == 5


def test_a_small_batch_size_sends_the_same(issued):
    assert run('--batch-size', '1') == '3 invoice(s) sent again, 0 failed\n'
    with pytest.raises(CommandError):
        run('--batch-size', '0')


def test_with_no_invoices_nothing_is_sent(db):
    assert run() == '0 invoice(s) sent again, 0 failed\n'
