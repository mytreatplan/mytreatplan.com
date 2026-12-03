"""Included cases and a late bank transfer (epic-sales-finance 13.2): a cancelled or expired
transfer order is reopened and paid, so the included cases its cancellation released are taken
back (`included.retake`, `payments.service.reopen_and_pay`), or the reopen is refused with
`included_taken` and nothing moves. The fixtures are those of `test_included_cases`."""
import uuid

import pytest
from django.utils import timezone

from invoices.models import Invoice
from payments import service as payments
from payments.models import Order, Payment
from subscriptions import included
from subscriptions.tests.test_included_cases import (actor, advanced, fresh,  # noqa: F401
                                                     included_lines, loaded, new, uses)
from subscriptions.tests.test_purchase import (browser, capture, fake_pdf,  # noqa: F401
                                               pay_on_fake)
from payments.tests.conftest import fake_on  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls')]
STAFF = payments.admin_actor(uuid.uuid4())


def cancelled_transfer(user, lines=1, how='cancel'):
    """An order of `lines` included cases that waited for a bank transfer (its attempt closed)
    and was cancelled (or expired, as before 9.17)."""
    order = new(user, lines=lines)
    Order.objects.filter(pk=order.pk).update(
        gateway='bank_transfer', state=Order.PENDING_PAYMENT, pending_at=timezone.now())
    Payment.objects.create(order=order, gateway='bank_transfer', amount=order.total,
                           currency=order.currency, state=Payment.CLOSED)
    order = fresh(order)
    move = payments.cancel if how == 'cancel' else payments.expire
    return move(order, expected_version=order.version, actor=STAFF)


def reopen(order):
    return payments.reopen_and_pay(order, expected_version=order.version, actor=STAFF)


def test_the_included_cases_are_taken_back_and_consumed(advanced, included_lines):
    order = cancelled_transfer(advanced, lines=2)
    assert uses(order) == ['released', 'released']
    before = included.available(advanced)
    assert payments.reopen_block(order) is None
    paid = reopen(order)
    assert paid.state == 'paid' and uses(order) == ['consumed', 'consumed']
    assert included.available(advanced) == before - 2
    assert Invoice.objects.filter(order=order).count() == 1
    assert payments.reopen_block(paid) == 'not_reopenable'


def test_an_expired_order_takes_its_included_case_back_too(advanced, included_lines):
    order = cancelled_transfer(advanced, how='expire')
    assert order.state == 'expired'
    assert reopen(order).state == 'paid' and uses(order) == ['consumed']


def test_a_spent_allowance_refuses_and_nothing_moves(advanced, included_lines):
    order = cancelled_transfer(advanced)
    left = included.available(advanced)
    new(advanced, lines=left)  # another order takes the whole allowance
    assert included.available(advanced) == 0
    assert payments.reopen_block(order) == 'included_taken'
    with pytest.raises(payments.ReopenRefused) as caught:
        reopen(order)
    assert caught.value.reason == 'included_taken'
    assert uses(order) == ['released'] and fresh(order).state == 'cancelled'
    assert not Invoice.objects.filter(order=order).exists()
    assert not order.changes.filter(event='reopened').exists()


def test_a_line_is_never_taken_back_in_part(advanced, included_lines):
    """Two lines, one case left: the retake finds the first and not the second; the caller's
    transaction rolls the first back (no partial re-take)."""
    order = cancelled_transfer(advanced, lines=2)
    left = included.available(advanced)
    new(advanced, lines=left - 1)
    assert included.available(advanced) == 1
    assert payments.reopen_block(order) == 'included_taken'
    with pytest.raises(payments.ReopenRefused):
        reopen(order)
    assert uses(order) == ['released', 'released']
    assert included.available(advanced) == 1


def test_the_retake_is_idempotent_and_a_live_use_stays(advanced, included_lines):
    order = cancelled_transfer(advanced, lines=2)
    assert len(included.retake(order)) == 2 and uses(order) == ['reserved', 'reserved']
    assert included.retake(order) == [] and uses(order) == ['reserved', 'reserved']


def test_a_term_that_is_over_refuses(advanced, included_lines):
    order = cancelled_transfer(advanced)
    from subscriptions.models import CaseGrant
    from datetime import timedelta
    from catalogue import resolver
    over = resolver.today() - timedelta(days=1)
    CaseGrant.objects.update(starts_on=over - timedelta(days=30), ends_on=over)
    assert payments.reopen_block(order) == 'included_taken'
    with pytest.raises(payments.ReopenRefused):
        reopen(order)
    assert uses(order) == ['released']
