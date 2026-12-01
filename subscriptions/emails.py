"""The confirmation email of a subscription purchase (epic-subscriptions entry 5, user
decision 2026-11-26), modelled on the order emails (`cart.emails`): plain text in the
doctor's language, the level, the billing (monthly with a 12-month commitment, or a year
upfront), the amount paid, the end of the term (monthly: the next charge date), whether
the card is saved for the renewals, how to cancel (turn automatic renewal off on the upgrade
screen, since epic-subscriptions 8.9), and the invoice's codes-only PDF attached. `service.activate` queues
`subscriptions.tasks.send_purchase_email` after commit; the task sends it once per order.

The annual renewal emails (epic-subscriptions 8.6, user decisions 2026-11-27), plain text in
the doctor's language, sent once by `subscriptions.tasks`:

- `build_reminder`: 30 days before the end of the term with auto-renew on: the renewal
  date, the held subscription's upfront price that day (+ VAT where applicable), the saved
  card's last 4 digits or "payment link", and how to turn auto-renew off (the upgrade
  screen).
- `build_renewal_receipt`: a paid renewal: the level, the amount paid, the new end of the
  term, the order, and the invoice's codes-only PDF attached (as the purchase email).
- `build_payment_link`: no saved card or a declined charge: the renewal order's checkout
  (absolute, login required) to pay within a day, the level kept until the end of the
  term and Basic after it until paid; or, when the subscription is no longer sold, that it
  ends with the term (no link).

The monthly emails (epic-subscriptions 8.7, user decisions 2026-11-28):

- `build_reminder` also serves a monthly record, 30 days before its commitment renews: the
  renewal date (the first day after the term), the monthly price, the card.
- `build_month_failed`: each failed attempt of a month: the order's checkout as a payment
  link (open 24 hours; "contact us" when no order could be made), the level kept meanwhile,
  the next retry date and the last one; after the last, that the account is on Basic.
- `build_month_receipt`: a paid month (or the month that renewed the commitment): the level,
  the amount paid, the next charge date, the end of the commitment, the order, and the
  invoice's codes-only PDF attached.
- `build_month_ended`: a commitment not renewed because its level is no longer sold (user
  decision 2026-11-29): the subscription has ended, Basic from the day after its end.
- `build_subscription_ended` (epic-subscriptions 8.9, user decision 2026-11-30): a term
  (annual or monthly) dropped to Basic after automatic renewal was turned off: the
  subscription has ended, Basic from the day of the drop.

- `build_manual_assigned` (epic-subscriptions 8.10, user decision 2026-11-30): staff assigned a
  manual subscription: "Your subscription is now X" (+ "until Y" when it has an end date).

- `build_renewal_refunded` (user decision 2026-12-01): an annual renewal paid but refused by the
  record: it could not be applied and was refunded in full (the amount, the order).

The 30-day reminder of a Premium subscription renewing as Advanced (8.9) names the next level
and its price. The renewal receipt names the level of the order (the new term's).

The upgrade emails (epic-subscriptions 8.8, user decisions 2026-11-29):

- `build_upgrade_receipt`: an annual record's paid upgrade to Premium: the level, the amount
  paid for the remaining months, the end of the term (unchanged), the order, and the
  invoice's codes-only PDF attached (as the renewal receipt).
- `build_upgrade_confirmation`: a monthly record on Premium at once: the new monthly fee
  (+ VAT where applicable) from the next charge, its date, and the end of the commitment."""
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation

from invoices import pdf
from payments import repeat

from . import service
from .levels import level_name

PURCHASE = 'subscription_purchase'
TEMPLATE = 'subscriptions/email/purchase_confirmation'
REMINDER_TEMPLATE = 'subscriptions/email/renewal_reminder'
RECEIPT_TEMPLATE = 'subscriptions/email/renewal_receipt'
LINK_TEMPLATE = 'subscriptions/email/renewal_payment_link'
MONTH_FAILED_TEMPLATE = 'subscriptions/email/month_payment_failed'
MONTH_RECEIPT_TEMPLATE = 'subscriptions/email/month_receipt'
MONTH_ENDED_TEMPLATE = 'subscriptions/email/month_ended'
ENDED_TEMPLATE = 'subscriptions/email/subscription_ended'
MANUAL_ASSIGNED_TEMPLATE = 'subscriptions/email/manual_assigned'
UPGRADE_RECEIPT_TEMPLATE = 'subscriptions/email/upgrade_receipt'
UPGRADE_CONFIRMATION_TEMPLATE = 'subscriptions/email/upgrade_confirmation'
RENEWAL_REFUNDED_TEMPLATE = 'subscriptions/email/renewal_refunded'
MONTH = relativedelta(months=1)
DAY = timedelta(days=1)


def build_confirmation(order, after, invoice):
    """The confirmation email of the paid subscription `order`, from the record's values
    right after it (`service.purchase_values`), with the invoice's codes-only PDF
    attached."""
    user = order.user
    monthly = after['billing_period'] == service.MONTHLY
    started_on = date.fromisoformat(after['started_on'])
    ends_on = date.fromisoformat(after['ends_on'])
    card_saved = bool(order.save_card and order.gateway
                      and repeat.saved_card(user, order.gateway) is not None)

    def build(language):
        return {
            'order': order, 'invoice': invoice, 'monthly': monthly,
            'level': level_name(service.subscription_named(after['subscription_id']),
                                after['tier'], language),
            'ends_on': ends_on,
            'next_charge': started_on + MONTH if monthly else None,
            'card_saved': card_saved,
            'upgrade_url': _url('upgrade'), 'invoices_url': _url('invoices'),
        }
    subject, body = _render(TEMPLATE, user, build)
    return _with_invoice(EmailMessage(subject, body, to=[user.email]), invoice, user)


def _render(template, user, build):
    """(subject, body) of `template` in the doctor's language; `build(language)` gives the
    context (its URLs reversed in that language)."""
    language = pdf.language_of(user)
    with translation.override(language):
        context = build(language)
        subject = ''.join(render_to_string(f'{template}_subject.txt', context).splitlines())
        body = render_to_string(f'{template}.txt', context)
    return subject.strip(), body


def _url(name, *args):
    return f"{settings.SITE_URL}{reverse(name, args=args)}"


def _with_invoice(message, invoice, user):
    """`message` with the invoice's codes-only PDF attached."""
    message.attach(f'{invoice.number}.pdf', pdf.render_codes_only(invoice, user),
                   'application/pdf')
    return message


def build_reminder(notice):
    """The renewal reminder of `notice` (a `service.RenewalNotice`)."""
    def build(language):
        return {
            'level': level_name(notice.subscription, notice.tier, language),
            'ends_on': notice.ends_on, 'renews_on': notice.renews_on or notice.ends_on,
            'monthly': notice.monthly,
            'next_level': (level_name(notice.next_subscription, notice.next_tier, language)
                           if notice.next_tier else ''),
            'price': notice.price, 'card_last4': notice.card_last4,
            'upgrade_url': _url('upgrade'), 'support_url': _url('support'),
        }
    subject, body = _render(REMINDER_TEMPLATE, notice.user, build)
    return EmailMessage(subject, body, to=[notice.user.email])


def build_payment_link(notice):
    """The payment link (or, not sold, the end of the subscription) of `notice`."""
    def build(language):
        order = notice.order
        return {
            'level': level_name(notice.subscription, notice.tier, language),
            'ends_on': notice.ends_on, 'basic_from': notice.ends_on + DAY,
            'declined': notice.outcome == service.DECLINED,
            'link': _url('checkout', order.pk) if order is not None else '',
            'order': order,
            'upgrade_url': _url('upgrade'), 'support_url': _url('support'),
        }
    subject, body = _render(LINK_TEMPLATE, notice.user, build)
    return EmailMessage(subject, body, to=[notice.user.email])


def build_renewal_receipt(order, after, invoice):
    """The receipt of the paid renewal `order`, from the record's values right after it
    (`service.purchase_values`), with the invoice's codes-only PDF attached."""
    user = order.user
    # The new term's level is the order's (8.9: a downgrade paid before the term starts
    # leaves the record on Premium until then).
    line = order.lines.order_by('position').first()
    # Epic-subscriptions 8.14: a row gone from the catalogue is named by its held copy.
    row = service.subscription_named(line.subscription_id if line is not None
                                     else after['subscription_id'])

    def build(language):
        return {
            'order': order, 'invoice': invoice,
            'level': level_name(row, row.tier if row is not None else after['tier'],
                                language),
            'started_on': date.fromisoformat(after['started_on']),
            'ends_on': date.fromisoformat(after['ends_on']),
            'invoices_url': _url('invoices'), 'upgrade_url': _url('upgrade'),
        }
    subject, body = _render(RECEIPT_TEMPLATE, user, build)
    return _with_invoice(EmailMessage(subject, body, to=[user.email]), invoice, user)


def build_month_failed(notice):
    """The failed-attempt email of a month (`notice`: a `service.MonthNotice`)."""
    def build(language):
        order = notice.order
        return {
            'level': level_name(notice.subscription, notice.tier, language),
            'due_on': notice.due_on, 'next_try_on': notice.next_try_on,
            'last_try_on': notice.last_try_on, 'dropped': notice.dropped,
            'link': _url('checkout', order.pk) if order is not None else '',
            'order': order,
            'upgrade_url': _url('upgrade'), 'support_url': _url('support'),
        }
    subject, body = _render(MONTH_FAILED_TEMPLATE, notice.user, build)
    return EmailMessage(subject, body, to=[notice.user.email])


def build_month_receipt(notice, invoice):
    """The receipt of a paid month (`notice`: a `service.MonthNotice`), with the invoice's
    codes-only PDF attached."""
    user = notice.user

    def build(language):
        return {
            'order': notice.order, 'invoice': invoice, 'renewed': notice.renewed,
            'level': level_name(notice.subscription, notice.tier, language),
            'due_on': notice.due_on, 'ends_on': notice.ends_on,
            'next_charge': notice.next_charge_on,
            'invoices_url': _url('invoices'), 'upgrade_url': _url('upgrade'),
        }
    subject, body = _render(MONTH_RECEIPT_TEMPLATE, user, build)
    return _with_invoice(EmailMessage(subject, body, to=[user.email]), invoice, user)


def build_month_ended(notice):
    """The "subscription has ended" email of a monthly commitment not renewed (`notice`: a
    `service.MonthNotice` from `service.month_ended_notice`)."""
    def build(language):
        return {
            'level': level_name(notice.subscription, notice.tier, language),
            'ends_on': notice.ends_on, 'basic_from': notice.due_on,
            'upgrade_url': _url('upgrade'), 'support_url': _url('support'),
        }
    subject, body = _render(MONTH_ENDED_TEMPLATE, notice.user, build)
    return EmailMessage(subject, body, to=[notice.user.email])


def build_subscription_ended(notice):
    """The "subscription ended" email of a term dropped to Basic after automatic renewal was
    turned off (`notice`: a `service.MonthNotice` from `service.ended_notice`)."""
    def build(language):
        return {
            'level': level_name(notice.subscription, notice.tier, language),
            'ends_on': notice.ends_on, 'basic_from': notice.due_on,
            'upgrade_url': _url('upgrade'), 'support_url': _url('support'),
        }
    subject, body = _render(ENDED_TEMPLATE, notice.user, build)
    return EmailMessage(subject, body, to=[notice.user.email])


def build_manual_assigned(notice):
    """The email of a manual subscription assigned by staff (`notice`: a
    `service.ManualNotice`): the level now, until its end date when it has one."""
    def build(language):
        return {
            'level': level_name(notice.subscription, notice.tier, language),
            'ends_on': notice.ends_on,
            'upgrade_url': _url('upgrade'), 'support_url': _url('support'),
        }
    subject, body = _render(MANUAL_ASSIGNED_TEMPLATE, notice.user, build)
    return EmailMessage(subject, body, to=[notice.user.email])


def build_upgrade_receipt(notice, invoice):
    """The receipt of an annual record's paid upgrade (`notice`: a `service.UpgradeNotice`),
    with the invoice's codes-only PDF attached."""
    user = notice.user

    def build(language):
        return {
            'order': notice.order, 'invoice': invoice,
            'level': level_name(notice.subscription, service.PREMIUM, language),
            'ends_on': notice.ends_on, 'months': notice.remaining_months,
            'invoices_url': _url('invoices'), 'upgrade_url': _url('upgrade'),
        }
    subject, body = _render(UPGRADE_RECEIPT_TEMPLATE, user, build)
    return _with_invoice(EmailMessage(subject, body, to=[user.email]), invoice, user)


def build_upgrade_confirmation(notice):
    """The confirmation of a monthly record's upgrade (`notice`: a `service.UpgradeNotice`):
    Premium now, its monthly fee from the next charge."""
    def build(language):
        return {
            'level': level_name(notice.subscription, service.PREMIUM, language),
            'fee': notice.fee, 'next_charge': notice.next_charge_on,
            'ends_on': notice.ends_on,
            'upgrade_url': _url('upgrade'), 'support_url': _url('support'),
        }
    subject, body = _render(UPGRADE_CONFIRMATION_TEMPLATE, notice.user, build)
    return EmailMessage(subject, body, to=[notice.user.email])


def build_renewal_refunded(order, refund):
    """The email of an annual renewal that was paid but could not be applied to the record
    (`order`) and was refunded in full (`refund`, `done`)."""
    line = order.lines.order_by('position').first()
    row = service.subscription_named(line.subscription_id) if line is not None else None

    def build(language):
        return {
            # A row gone from the catalogue is named by the order line's own copy.
            'level': ((row.name_in(language) if row is not None else '')
                      or (line.name if line is not None else '')),
            'order': order, 'refund': refund,
            'upgrade_url': _url('upgrade'), 'support_url': _url('support'),
        }
    subject, body = _render(RENEWAL_REFUNDED_TEMPLATE, order.user, build)
    return EmailMessage(subject, body, to=[order.user.email])
