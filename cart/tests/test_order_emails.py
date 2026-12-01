"""Order emails (epic-ordering 9.20, moved onto `notifications.Message` rows in 10.12): one
test per row of the plans' matrices. The hooks write the row and queue `send_message` after
commit; the tests run the task by hand. The invoice PDF is mocked where WeasyPrint is not
needed."""
import logging

import pytest
from django.core import mail
from django.core.mail import EmailMessage
from django_tasks_db.models import DBTaskResult

from accounts.models import Profile
from cart import emails
from cart.tests.test_checkout import (BANK, actor, bank, by_transfer, finish, pay,  # noqa: F401
                                      ready, tps, two_items)
from invoices import pdf
from invoices.models import Invoice
from notifications.models import Message
from notifications.tasks import send_message
from payments import service as payments
from payments.models import Order

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('portal_urls')]


@pytest.fixture(autouse=True)
def fake_pdf(monkeypatch):
    calls = []

    def render(invoice, user, build=pdf.context):
        calls.append(build)
        return b'%PDF-fake'
    monkeypatch.setattr(pdf, 'render', render)
    return calls


@pytest.fixture
def capture(django_capture_on_commit_callbacks):
    def run(fn):
        with django_capture_on_commit_callbacks(execute=True):
            return fn()
    return run


def rows(order):
    return {m.kind: m for m in Message.objects.filter(order_id=order.pk)}


def queued():
    """The kinds of the queued sends (each task's argument is the row's UUID)."""
    ids = [row.args_kwargs['args'][0] for row in DBTaskResult.objects.all()]
    return sorted(Message.objects.get(pk=i).kind for i in ids)


def send(kind, order):
    """Run the row's task; True when sent now, False when it ended `failed`, None when the row
    was not pending."""
    row = rows(order)[kind]
    state = send_message.call(str(row.pk))
    return None if state is None else state == Message.SENT


def transfer_order(user, patient, capture):
    tps(user, patient)
    order = finish(user)
    return capture(lambda: by_transfer(order, user))


def test_transfer_approved_sends_one_confirmation(bank, patient, capture):
    order = transfer_order(bank, patient, capture)
    assert queued() == ['order_confirmation']
    assert send('order_confirmation', order) is True
    assert rows(order)['order_confirmation'].state == Message.SENT
    message = mail.outbox[0]
    assert len(mail.outbox) == 1 and message.to == [bank.email]
    assert order.reference in message.subject and order.reference in message.body
    assert patient.code in message.body and f'{order.total} {order.currency}' in message.body
    assert BANK['iban'][:4] in message.body and 'ES91 2100' in message.body
    assert f'/en/checkout/{order.pk}/transfer/' in message.body


def test_choosing_the_transfer_again_sends_no_second_confirmation(bank, patient, capture):
    order = transfer_order(bank, patient, capture)
    send('order_confirmation', order)
    order.refresh_from_db()
    order = capture(lambda: payments.start_payment(
        order, 'fake', expected_version=order.version, actor=actor(bank)))
    order = capture(lambda: by_transfer(order, bank))
    assert queued() == ['order_confirmation']  # the row exists: no second send is queued
    assert Message.objects.filter(order_id=order.pk).count() == 1
    assert send('order_confirmation', order) is None
    assert len(mail.outbox) == 1


def test_a_company_without_bank_details_still_gets_the_confirmation(bank, patient, capture):
    order = transfer_order(bank, patient, capture)
    from catalogue.models import BillingCompany
    from integration.tests.snapshot_rows import snapshot_writes
    with snapshot_writes():
        BillingCompany.objects.update(iban='')
    send('order_confirmation', order)
    body = mail.outbox[0].body
    assert order.reference in body and 'IBAN' not in body and patient.code in body


def test_a_paid_transfer_sends_one_receipt_with_the_invoice(bank, patient, capture, fake_pdf):
    order = transfer_order(bank, patient, capture)
    order = capture(lambda: payments.mark_transfer_paid(
        order, order.total, expected_version=order.version, actor=payments.SYSTEM_ACTOR))
    assert queued() == ['order_confirmation', 'payment_receipt']
    assert send('payment_receipt', order) is True
    invoice = Invoice.objects.get(order=order)
    message = mail.outbox[0]
    assert len(message.attachments) == 1 and message.attachments[0][0] == f'{invoice.number}.pdf'
    assert message.attachments[0][2] == 'application/pdf'
    assert fake_pdf == [pdf.codes_only_context]
    assert order.reference in message.body and patient.code in message.body
    assert send('payment_receipt', order) is None and len(mail.outbox) == 1
    assert rows(order)['payment_receipt'].state == Message.SENT
    assert not Message.objects.filter(channel=Message.SMS).exists()


def test_a_card_order_gets_the_receipt_only(ready, patient, capture):
    tps(ready, patient)
    order = capture(lambda: pay(finish(ready), ready))
    assert queued() == ['payment_receipt']
    assert send('payment_receipt', order) is True
    assert len(mail.outbox) == 1 and len(mail.outbox[0].attachments) == 1
    assert mail.outbox[0].attachments[0][2] == 'application/pdf'


def test_a_free_order_gets_the_receipt_only(ready, patient, capture):
    two_items(ready, patient)
    from cart.tests.test_checkout import BIG_CODE
    order = capture(lambda: finish(ready, BIG_CODE))
    assert order.total == 0 and queued() == ['payment_receipt']
    assert send('payment_receipt', order) is True


def test_other_orders_send_nothing(ready, patient, capture):
    tps(ready, patient)
    order = finish(ready)
    assert emails.should_email(order)
    Order.objects.filter(pk=order.pk).update(kind=Order.SUBSCRIPTION)
    order.refresh_from_db()
    assert not emails.should_email(order)
    Order.objects.filter(pk=order.pk).update(kind=Order.SERVICE)
    order.lines.update(patient_code='')
    assert not emails.should_email(order)
    order.lines.update(patient_code=patient.code)
    Order.objects.filter(pk=order.pk).update(user=None)
    order.refresh_from_db()
    assert not emails.should_email(order)
    capture(lambda: emails.on_paid(order))
    assert queued() == [] and not Message.objects.exists() and not mail.outbox


def test_a_failed_send_is_kept_on_the_row_and_changes_nothing_else(bank, patient, capture,
                                                                   monkeypatch, caplog):
    order = transfer_order(bank, patient, capture)

    def broken(self, *args, **kwargs):
        raise OSError(f'refused {self.to[0]} {BANK["iban"]}')
    monkeypatch.setattr(EmailMessage, 'send', broken)
    with caplog.at_level(logging.DEBUG):
        assert send('order_confirmation', order) is False
    log = caplog.text
    row = rows(order)['order_confirmation']
    assert row.state == Message.FAILED and row.reason == 'OSError' and row.sent_at is None
    assert f'order email not sent: order_confirmation order {order.pk} (OSError)' in log
    assert bank.email not in log and BANK['iban'] not in log
    assert not Message.objects.filter(channel=Message.SMS).exists()  # no SMS for an order
    assert not DBTaskResult.objects.filter(args_kwargs__args=[str(row.pk)]).exclude(
        pk=DBTaskResult.objects.first().pk).exists()  # no retry queued
    assert Order.objects.get(pk=order.pk).version == order.version
    monkeypatch.undo()
    Message.objects.filter(pk=row.pk).update(state=Message.PENDING)  # by hand, as documented
    assert send('order_confirmation', order) is True


def test_a_row_that_cannot_be_written_never_fails_the_payment(bank, patient, capture,
                                                             monkeypatch, caplog):
    tps(bank, patient)
    order = finish(bank)

    def broken(*args, **kwargs):
        raise OSError(f'insert failed {bank.email}')
    monkeypatch.setattr(Message.objects, 'select_for_update', broken)
    with caplog.at_level(logging.DEBUG):
        order = capture(lambda: by_transfer(order, bank))
    assert Order.objects.get(pk=order.pk).state == Order.PENDING_PAYMENT
    assert (f'message not written: kind order_confirmation order {order.pk} (OSError)'
            in caplog.text)
    assert bank.email not in caplog.text
    assert not Message.objects.exists() and queued() == []


def test_a_rollback_queues_nothing(bank, patient, django_capture_on_commit_callbacks):
    tps(bank, patient)
    order = finish(bank)
    hook = payments.hooks
    hook.register('transfer_approved', 'zz_raises', lambda o: 1 / 0)
    try:
        with django_capture_on_commit_callbacks(execute=True):
            with pytest.raises(payments.HookFailed):
                by_transfer(order, bank)
    finally:
        hook._registry['transfer_approved'].pop('zz_raises')
    assert queued() == [] and not Message.objects.exists()


def test_a_spanish_doctor_gets_spanish_emails(bank, patient, capture):
    Profile.objects.create(user=bank, language='es')
    order = transfer_order(bank, patient, capture)
    send('order_confirmation', order)
    message = mail.outbox[0]
    assert 'pago por transferencia bancaria' in message.subject
    assert 'Titular de la cuenta' in message.body and 'Pedido:' in message.body
    order = capture(lambda: payments.mark_transfer_paid(
        order, order.total, expected_version=order.version, actor=payments.SYSTEM_ACTOR))
    send('payment_receipt', order)
    assert 'Pago recibido' in mail.outbox[1].subject and 'Adjuntamos su factura' in mail.outbox[1].body


def test_no_patient_name_in_the_messages_or_the_codes_only_pdf(bank, patient, capture):
    order = transfer_order(bank, patient, capture)
    send('order_confirmation', order)
    order = capture(lambda: payments.mark_transfer_paid(
        order, order.total, expected_version=order.version, actor=payments.SYSTEM_ACTOR))
    send('payment_receipt', order)
    for message in mail.outbox:
        assert 'Ana' not in message.body and 'Pérez' not in message.body
        assert 'Ana' not in message.subject
    invoice = Invoice.objects.get(order=order)
    named = pdf.render_html(invoice, bank)
    codes = pdf.render_html(invoice, bank, build=pdf.codes_only_context)
    assert 'Ana Pérez' in named and patient.code in named
    assert 'Ana' not in codes and 'Pérez' not in codes and patient.code in codes


def test_a_confirmation_after_switching_to_card_is_not_sent_and_the_row_fails(
        bank, patient, capture):
    order = transfer_order(bank, patient, capture)
    order.refresh_from_db()
    order = capture(lambda: payments.start_payment(
        order, 'fake', expected_version=order.version, actor=actor(bank)))
    assert send('order_confirmation', order) is False
    row = rows(order)['order_confirmation']
    assert not mail.outbox and row.state == Message.FAILED and row.reason == 'not_due'
    assert not Message.objects.filter(channel=Message.SMS).exists()
    order = capture(lambda: by_transfer(order, bank))  # the transfer again: due again
    assert Message.objects.filter(order_id=order.pk).count() == 1
    assert send('order_confirmation', order) is True and len(mail.outbox) == 1


def test_a_failed_pdf_render_fails_the_row_and_changes_nothing(bank, patient, capture,
                                                               monkeypatch):
    order = transfer_order(bank, patient, capture)
    order = capture(lambda: payments.mark_transfer_paid(
        order, order.total, expected_version=order.version, actor=payments.SYSTEM_ACTOR))

    def broken(invoice, user, build=pdf.context):
        raise RuntimeError('render failed')
    monkeypatch.setattr(pdf, 'render', broken)
    assert send('payment_receipt', order) is False
    row = rows(order)['payment_receipt']
    assert row.state == Message.FAILED and row.reason == 'RuntimeError'
    assert not mail.outbox and not Message.objects.filter(channel=Message.SMS).exists()
    assert Order.objects.get(pk=order.pk).version == order.version


def test_an_approved_and_paid_order_has_two_sent_rows(bank, patient, capture):
    order = transfer_order(bank, patient, capture)
    assert send('order_confirmation', order) is True  # the task runs after the approval commits
    order = capture(lambda: payments.mark_transfer_paid(
        order, order.total, expected_version=order.version, actor=payments.SYSTEM_ACTOR))
    assert queued() == ['order_confirmation', 'payment_receipt']
    assert send('payment_receipt', order) is True
    assert len(mail.outbox) == 2
    assert {m.state for m in rows(order).values()} == {Message.SENT}
    assert all(m.recipient_id == bank.pk and m.work_order_id is None for m in rows(order).values())


def test_a_confirmation_replayed_makes_one_row_and_one_email(bank, patient, capture):
    order = transfer_order(bank, patient, capture)
    capture(lambda: emails.on_transfer_approved(order))
    assert Message.objects.filter(order_id=order.pk).count() == 1
    send('order_confirmation', order)
    assert len(mail.outbox) == 1
