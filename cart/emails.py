"""The order emails (epic-ordering 9.20): an order confirmation when the doctor's bank-transfer
order is approved, and a payment receipt with the invoice PDF when it is paid. Plain text in
the doctor's language, patients by code only. The hooks only write a `notifications.Message`
row (`order_message`, which queues the send after commit; nothing is sent, rendered or raised
in the hook's transaction); `notifications.send` calls `build` and sends each email once per
order and kind."""
from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation

from invoices import pdf
from invoices.models import Invoice
from notifications.service import order_message
from payments import bank_transfer
from payments.models import Order, Payment

CONFIRMATION, RECEIPT = 'order_confirmation', 'payment_receipt'
TEMPLATES = {CONFIRMATION: 'cart/email/order_confirmation', RECEIPT: 'cart/email/payment_receipt'}


def patient_lines(order):
    return list(order.lines.exclude(patient_code='').order_by('position'))


def should_email(order):
    """A service order of a doctor with at least one patient line; nothing else is emailed."""
    return (order.kind == Order.SERVICE and order.user_id is not None
            and order.lines.exclude(patient_code='').exists())


def _render(kind, order, user, url_name, url_args, **extra):
    with translation.override(pdf.language_of(user)):
        url = f"{settings.SITE_URL}{reverse(url_name, args=url_args)}"  # in the doctor's language
        context = {'order': order, 'lines': patient_lines(order), 'url': url, **extra}
        subject = ''.join(render_to_string(f'{TEMPLATES[kind]}_subject.txt', context).splitlines())
        body = render_to_string(f'{TEMPLATES[kind]}.txt', context)
    return subject.strip(), body


def build_confirmation(order, payment=None):
    """The confirmation of a bank-transfer order, with the bank details when the company has
    them (as the 7-day reminder)."""
    if payment is None:
        payment = order.payments.filter(gateway=bank_transfer.NAME).order_by('-created_at').first()
    subject, body = _render(CONFIRMATION, order, order.user, 'checkout_transfer', [order.pk],
                            details=bank_transfer.details(order, payment))
    return EmailMessage(subject, body, to=[order.user.email])


def build_receipt(order, invoice):
    """The receipt with the invoice's codes-only PDF attached."""
    subject, body = _render(RECEIPT, order, order.user, 'invoices', [], invoice=invoice)
    message = EmailMessage(subject, body, to=[order.user.email])
    message.attach(f'{invoice.number}.pdf', pdf.render_codes_only(invoice, order.user),
                   'application/pdf')
    return message


def build(kind, order):
    """The email of `kind` for `order`, or None when it is not due: not an order to email, or
    a confirmation after the order left `pending_payment` or its transfer payment closed (a
    late or re-run send for an order that moved on)."""
    if kind not in TEMPLATES or not should_email(order):
        return None
    if kind == CONFIRMATION:
        payment = order.payments.filter(gateway=bank_transfer.NAME, state=Payment.OPEN).first()
        if order.state != Order.PENDING_PAYMENT or payment is None:
            return None
        return build_confirmation(order, payment)
    return build_receipt(order, Invoice.objects.filter(order=order, kind=Invoice.ORDER).get())


def _queue(kind, order):
    if should_email(order):
        order_message(order, kind)


def on_transfer_approved(order):
    _queue(CONFIRMATION, order)


def on_paid(order):
    _queue(RECEIPT, order)
