"""Expiry (epic-subscriptions 8.9, the plan's matrix row "Expiry, paid case"): an Advanced
doctor whose subscription ends (automatic renewal off, `service.drop_unrenewed` the day after
`ends_on`) is on Basic. A case already paid keeps what was paid: its order lines (the
subscription discount and the VirtuaOrtho products included) and its work orders are never
read again (AD-6). New carts no longer offer VirtuaOrtho (the resolver gates products by the
subscription's links) and are priced without the subscription discount. On the cart's fixtures
(cart/tests/test_checkout.py: the VirtuaOrtho catalogue, a fiscal entity, an address, two
patients) and the fake gateway."""
from datetime import timedelta
from decimal import Decimal

import pytest
from dateutil.relativedelta import relativedelta

from cart import service as cart
from cart.tests.test_checkout import (finish, pay, ready, third_patient,  # noqa: F401
                                      tps, twin)
from catalogue import resolver
from patients.models import WorkOrder
from patients.tests.conftest import *  # noqa: F401,F403  (the cart's fixtures)
from patients.tests.conftest import BRANDED, VO_TWIN
from payments.models import Order
from subscriptions import service

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls')]

DAY = timedelta(days=1)


def snapshot(order):
    """Everything a paid order says: its totals and each line's snapshot."""
    order = Order.objects.get(pk=order.pk)
    return ((order.state, order.net_total, order.vat_total, order.total, order.currency),
            list(order.lines.order_by('position').values()))


def tps_priced(user, day):
    line = resolver.OrderLine(resolver.product(BRANDED['medium']))
    return service.price_order_for(user, [line], vies=resolver.VIES_NOT_APPLICABLE,
                                   day=day).lines[0]


def test_an_expired_advanced_doctor_keeps_a_paid_case_and_loses_virtuaortho_and_discount(
        ready, patient):
    today = resolver.today()
    found = service.record_of(ready)
    service.change(ready, expected_version=found.version, actor=service.SYSTEM_ACTOR,
                   reason='test', billing_period='upfront', auto_renew=False,
                   started_on=today - relativedelta(months=12) + DAY, ends_on=today)
    # Advanced: a TPS branded case at the subscription discount and a VirtuaOrtho case, paid.
    tps(ready, patient)
    twin(ready, ready.second)
    order = pay(finish(ready), ready)
    before = snapshot(order)
    assert before[0][0] == 'paid'
    lines = {line['product_id']: line for line in before[1]}
    assert str(VO_TWIN['medium']) in {str(key) for key in lines}
    branded = next(line for key, line in lines.items() if str(key) == BRANDED['medium'])
    assert branded['discount_percent'] > 0 and branded['discount_amount'] > 0
    work_orders = list(WorkOrder.objects.order_by('id').values())
    assert len(work_orders) == 2  # the running cases of the paid lines
    assert [variant for variant, *_rest in cart.virtuaortho_lines(ready)]
    discounted = tps_priced(ready, today)
    assert discounted.discount_percent == branded['discount_percent']

    # The term ends: still Advanced on its last day, Basic the day after.
    assert service.drop_unrenewed(today) == 0
    assert service.drop_unrenewed(today + DAY) == 1
    day = today + DAY
    found = service.record_of(ready)
    assert (found.tier, found.subscription_id, found.billing_period) == ('basic', None, '')
    assert service.effective(ready, day).tier == 'basic'

    # The paid case keeps what was paid: its order lines and its work orders.
    assert snapshot(order) == before
    assert list(WorkOrder.objects.order_by('id').values()) == work_orders

    # New carts: no VirtuaOrtho, no subscription discount.
    assert cart.offered_virtuaortho(ready, day) == []
    assert cart.virtuaortho_lines(ready) == []
    with pytest.raises(cart.CartRefused) as refused:
        cart.add_virtuaortho(ready, third_patient(ready), variant='digitaltwin',
                             choice='case', size='medium',
                             address_id=str(ready.address.pk))
    assert refused.value.code == cart.NOT_OFFERED
    undiscounted = tps_priced(ready, day)
    assert undiscounted.discount_percent == Decimal('0')
    assert undiscounted.discount.amount == Decimal('0')
    assert undiscounted.list_amount == discounted.list_amount
    assert undiscounted.net.amount > discounted.net.amount
