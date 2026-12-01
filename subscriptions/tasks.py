"""The subscription purchase's confirmation email task (epic-subscriptions entry 5), as the
order emails were before 10.12 moved them onto `notifications.Message` rows: one try; a failure is logged by order UUID and exception
type only, nothing is marked sent, and neither the order nor the record is changed, so
staff can run it again by hand. No automatic retry.

The annual renewal emails (epic-subscriptions 8.6) work the same way: the reminder and the
payment link once per record and term (`run_once`, period: the term's `ends_on`), the
receipt once per renewal order; each checks again that it is still due
(`service.renewal_notice`, `service.purchase_values`). So do the monthly emails
(epic-subscriptions 8.7): a failed attempt once per charge and attempt, a month's receipt
once per order (`service.month_notice`, `service.month_receipt`). And the upgrade emails
(epic-subscriptions 8.8): the annual receipt once per order, the monthly confirmation once
per upgrade (`service.upgrade_notice`). And the "subscription ended" email (8.9) once per
record and term (`service.ended_notice`), which also tells a manual subscription that reached
its end date (8.10). And the assignment email of a manual subscription (8.10) once per
assignment (`service.manual_assigned_notice`). And the refund of an annual renewal paid but
refused by the record (`refund_renewal`, user decision 2026-12-01): queued after commit by
`service._renew`, it refunds the order in full as the system and emails the doctor once."""
import logging
import uuid
from datetime import date

from django.tasks import task

from invoices.models import Invoice
from mytp_core.tasks import run_once
from payments import refunds
from payments import service as payments
from payments.models import Order, Refund

from . import emails, service

logger = logging.getLogger(__name__)

RENEWAL_REFUNDED_EFFECT = 'subscription_renewal_refunded'


def _attempt(what, subject, work):
    """`work()`, the one try of an email task: a failure is logged by UUID and exception
    type only (`what` and `subject` name the email and its record), nothing is marked sent,
    and the result is None."""
    try:
        return work()
    except Exception as failure:  # noqa: BLE001 - logged by UUID; no mark was kept
        logger.error('%s not sent: %s (%s)', what, subject, type(failure).__name__)
        return None


def _send_with_invoice(order, build):
    """Send `build(invoice)` with the order's invoice (the email attaches its PDF)."""
    invoice = Invoice.objects.filter(order=order, kind=Invoice.ORDER).get()
    build(invoice).send()


def _paid_with_values(order_id):
    """(order, the record's values right after it) of the paid subscription order
    `order_id`, or None when it is not due (not a paid subscription order, or one that
    changed no record)."""
    order = Order.objects.select_related('user').get(pk=uuid.UUID(str(order_id)))
    if (order.kind != Order.SUBSCRIPTION or order.state != Order.PAID
            or order.user_id is None):
        return None
    after = service.purchase_values(order)
    return None if after is None else (order, after)


@task
def send_purchase_email(order_id):
    """Send the confirmation of the paid subscription order `order_id`, once. Returns True
    when it was sent now, False when it had been sent or is not due (not a paid
    subscription order, or one that changed no record), None on a failure."""
    def work():
        found = _paid_with_values(order_id)
        if found is None:
            return False
        order, after = found
        return run_once(emails.PURCHASE, order.pk, lambda: _send_with_invoice(
            order, lambda invoice: emails.build_confirmation(order, after, invoice)))
    return _attempt('subscription purchase email', f'order {order_id}', work)


def _renewal_email(effect, record_id, term_ends_on, build, reminder):
    def work():
        ends_on = date.fromisoformat(str(term_ends_on))
        notice = service.renewal_notice(uuid.UUID(str(record_id)), ends_on,
                                        reminder=reminder)
        if notice is None:
            return False
        return run_once(effect, record_id, lambda: build(notice).send(),
                        period=ends_on.isoformat())
    return _attempt('subscription renewal email', f'{effect}, record {record_id}', work)


@task
def send_renewal_reminder(record_id, term_ends_on):
    """Send the renewal reminder of the record `record_id`'s term ending `term_ends_on`
    (ISO date), once. True when sent now, False when sent before or not due, None on a
    failure."""
    return _renewal_email(service.REMINDER_EFFECT, record_id, term_ends_on,
                          emails.build_reminder, reminder=True)


@task
def send_renewal_link(record_id, term_ends_on):
    """Send the payment link (or the not-sold notice) of the record `record_id`'s term
    ending `term_ends_on`, once. As `send_renewal_reminder`."""
    return _renewal_email(service.LINK_EFFECT, record_id, term_ends_on,
                          emails.build_payment_link, reminder=False)


@task
def send_renewal_receipt(order_id):
    """Send the receipt of the paid renewal order `order_id`, once. True when sent now,
    False when sent before or not due, None on a failure."""
    def work():
        found = _paid_with_values(order_id)
        if found is None:
            return False
        order, after = found
        return run_once(service.RECEIPT_EFFECT, order.pk, lambda: _send_with_invoice(
            order, lambda invoice: emails.build_renewal_receipt(order, after, invoice)))
    return _attempt('subscription renewal receipt', f'order {order_id}', work)


@task
def send_month_failed(charge_id, attempt):
    """Send the failed-attempt email (the order's payment link and the next retry, or the
    drop to Basic) of attempt `attempt` of the month charge `charge_id` (epic-subscriptions
    8.7), once (`run_once`, period: the due date and the attempt). True when sent now, False
    when sent before or not due any more (paid, another attempt since), None on a failure."""
    def work():
        notice = service.month_notice(uuid.UUID(str(charge_id)), int(attempt))
        if notice is None:
            return False
        return run_once(service.MONTH_FAILED_EFFECT, charge_id,
                        lambda: emails.build_month_failed(notice).send(),
                        period=f'{notice.due_on.isoformat()}#{int(attempt)}')
    return _attempt('subscription month email', f'charge {charge_id}', work)


@task
def send_month_receipt(order_id):
    """Send the receipt of the paid month order `order_id` (epic-subscriptions 8.7), once.
    True when sent now, False when sent before or not due, None on a failure."""
    def work():
        notice = service.month_receipt(uuid.UUID(str(order_id)))
        if notice is None:
            return False
        return run_once(service.MONTH_RECEIPT_EFFECT, notice.order.pk,
                        lambda: _send_with_invoice(
                            notice.order,
                            lambda invoice: emails.build_month_receipt(notice, invoice)))
    return _attempt('subscription month receipt', f'order {order_id}', work)


@task
def send_month_ended(record_id, term_ends_on):
    """Send the "subscription has ended" email of the record `record_id`'s monthly commitment
    ending `term_ends_on` (ISO date), not renewed because its level is no longer sold
    (epic-subscriptions 8.7), once. True when sent now, False when sent before or not due,
    None on a failure."""
    def work():
        ends_on = date.fromisoformat(str(term_ends_on))
        notice = service.month_ended_notice(uuid.UUID(str(record_id)), ends_on)
        if notice is None:
            return False
        return run_once(service.MONTH_ENDED_EFFECT, record_id,
                        lambda: emails.build_month_ended(notice).send(),
                        period=ends_on.isoformat())
    return _attempt('subscription month ended email', f'record {record_id}', work)


@task
def send_subscription_ended(record_id, term_ends_on):
    """Send the "subscription ended" email of the record `record_id`'s term ending
    `term_ends_on` (ISO date), dropped to Basic after automatic renewal was turned off
    (epic-subscriptions 8.9, annual or monthly), once per record and term. True when sent
    now, False when sent before or not due, None on a failure."""
    def work():
        ends_on = date.fromisoformat(str(term_ends_on))
        notice = service.ended_notice(uuid.UUID(str(record_id)), ends_on)
        if notice is None:
            return False
        return run_once(service.SUBSCRIPTION_ENDED_EFFECT, record_id,
                        lambda: emails.build_subscription_ended(notice).send(),
                        period=ends_on.isoformat())
    return _attempt('subscription ended email', f'record {record_id}', work)


@task
def send_upgrade_receipt(order_id):
    """Send the receipt of the paid upgrade order `order_id` of an annual record
    (epic-subscriptions 8.8), with its invoice attached, once. True when sent now, False when
    sent before or not due (not applied: a stale payment), None on a failure."""
    def work():
        notice = service.upgrade_notice(order_id=uuid.UUID(str(order_id)))
        if notice is None:
            return False
        return run_once(service.UPGRADE_RECEIPT_EFFECT, notice.order.pk,
                        lambda: _send_with_invoice(
                            notice.order,
                            lambda invoice: emails.build_upgrade_receipt(notice, invoice)))
    return _attempt('subscription upgrade receipt', f'order {order_id}', work)


@task
def send_upgrade_confirmation(upgrade_id):
    """Send the confirmation of the mid-term upgrade `upgrade_id` of a monthly record
    (epic-subscriptions 8.8: Premium now, its monthly fee from the next charge), once. True
    when sent now, False when sent before or not due, None on a failure."""
    def work():
        notice = service.upgrade_notice(upgrade_id=uuid.UUID(str(upgrade_id)))
        if notice is None:
            return False
        return run_once(service.UPGRADE_CONFIRMATION_EFFECT, upgrade_id,
                        lambda: emails.build_upgrade_confirmation(notice).send())
    return _attempt('subscription upgrade confirmation', f'upgrade {upgrade_id}', work)


@task
def send_manual_assigned(record_id, version):
    """Send the email of a manual subscription assigned by staff (epic-subscriptions 8.10:
    "Your subscription is now X", until Y when it has an end date) to the doctor, once per
    assignment (`run_once`, period: the record's version the assignment made). True when sent
    now, False when sent before or not due, None on a failure."""
    def work():
        notice = service.manual_assigned_notice(uuid.UUID(str(record_id)), int(version))
        if notice is None:
            return False
        return run_once(service.MANUAL_ASSIGNED_EFFECT, record_id,
                        lambda: emails.build_manual_assigned(notice).send(),
                        period=str(int(version)))
    return _attempt('subscription assignment email', f'record {record_id}', work)


@task
def refund_renewal(order_id):
    """Refund in full the paid annual renewal order `order_id` that `service._renew` refused
    (user decision 2026-12-01), as the system (reason `error`, credit note), then email the
    doctor once that the renewal could not be applied and was refunded. It runs after the
    payment committed, never inside its transaction. True when refunded now, False when the
    order is no longer paid (refunded before: a replay does nothing) or the gateway gave no
    usable answer (the refund is `needs_attention`, reported to Sentry by `payments.refunds`, no email), None on a
    failure (logged by UUID; the record is never touched)."""
    try:
        order = Order.objects.select_related('user').get(pk=uuid.UUID(str(order_id)))
        if order.state != Order.PAID or order.user_id is None:
            return False
        done = refunds.refund(order, expected_version=order.version,
                              actor=payments.SYSTEM_ACTOR, reason='error')
        if done.state != Refund.DONE:  # `refunds.refund` reported it to Sentry (error)
            return False
    except Exception as failure:  # noqa: BLE001 - logged by UUID; the record is untouched
        logger.error('subscription renewal refund failed: order %s (%s)', order_id,
                     type(failure).__name__)
        return None
    # The money is back: a failing email is only an email not sent (the refund stays done).
    _attempt('subscription renewal refund email', f'order {order_id}',
             lambda: run_once(RENEWAL_REFUNDED_EFFECT, order.pk,
                              lambda: emails.build_renewal_refunded(order, done).send()))
    return True
