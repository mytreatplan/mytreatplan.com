"""Case messages (epic-case-lifecycle 10.2). `case_message` runs in the move's transaction
(get-or-create of the row, one per work order, version and channel, then the send queued on
commit); `send` runs in the task, once per row (the state is the once-only mark; a crash
between sending and marking can still send twice, as the order emails). When the email ends
`failed`, `send` writes the SMS row of the same work order and version (10.3) and queues it;
the SMS row is sent by the same task, one try, no retry. Order emails (10.12) are rows too:
`order_message` writes one per order and kind in the payment's transaction; `send` builds them
through `cart.emails.build`, keeps `sent`/`failed` on the row and never writes an SMS for
them. To send one again by hand, set its row back to `pending`, then run
`send_message(<row uuid>)`. Appointment messages (12.2) are rows too: `appointment_message`
writes the email row and the SMS row together, keyed on (appointment, version, channel); a
failed email queues no SMS for them."""
import logging
import uuid
import zoneinfo

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format

from invoices import pdf
from mytp_core import stages
from mytp_core.tasks import enqueue_on_commit
from appointments.models import Appointment
from patients.models import WorkOrder
from patients.stages import stage_label

from . import sms
from .models import Message

logger = logging.getLogger(__name__)

NO_ADDRESS = 'no_address'
NO_MOBILE = 'no_mobile'
# The stage each kind announces: the label never follows the work order's live stage.
STAGES = {Message.ASSIGNED: stages.ASSIGNED,
          Message.PENDING_APPOINTMENT: stages.PENDING_APPOINTMENT,
          Message.PENDING_REVIEW: stages.PENDING_REVIEW,
          Message.PENDING_APPROVAL: stages.PENDING_APPROVAL,
          Message.PENDING_PAYMENT: stages.PENDING_PAYMENT}
NOT_DUE = 'not_due'
TEMPLATES = {kind: f'notifications/email/{kind}' for kind, _label in Message.KINDS}
SMS_TEMPLATES = {kind: f'notifications/sms/{kind}.txt' for kind, _label in Message.KINDS}


APPOINTMENT_KINDS = tuple(kind for kind, _label in Message.APPOINTMENT_KINDS)
APPOINTMENT_TEMPLATES = {kind: f'notifications/email/{kind}' for kind in APPOINTMENT_KINDS}
APPOINTMENT_SMS_TEMPLATES = {kind: f'notifications/sms/{kind}.txt' for kind in APPOINTMENT_KINDS}


def case_message(work_order, kind):
    """Write the email row for `work_order` (the locked, just-moved row) at its version, and
    queue its send after commit. Replaying the same version finds the row and does nothing.
    Returns the row."""
    from .tasks import send_message
    try:
        # Its own savepoint: a message that cannot be written never fails the move.
        with transaction.atomic():
            message, created = Message.objects.get_or_create(
                work_order_id=work_order.pk, work_order_version=work_order.version,
                channel=Message.EMAIL,
                defaults={'kind': kind, 'recipient_id': work_order.patient.doctor_id})
            if created:
                enqueue_on_commit(send_message, str(message.pk))
    except Exception as failure:  # noqa: BLE001 - logged by UUID and type only
        logger.error('message not written: kind %s work order %s (%s)', kind, work_order.pk,
                     type(failure).__name__)
        return None
    return message


def appointment_message(appointment, kind):
    """Write the email row AND the SMS row of `appointment` at its version (epic-appointments
    12.2, decision 1a: both every time, no fallback) and queue both sends after commit. The
    rows are keyed on (appointment, version, channel): a replay finds them and queues nothing.
    The recipient is the case's doctor; the content is the patient code, the date, time and
    length in the appointment's own doctor zone, and the patient-file link (never a name, the
    specialist or the meeting link). Runs in the write's transaction under its own savepoint;
    never raises. Returns the rows (email, sms) or None."""
    from .tasks import send_message
    try:
        with transaction.atomic():
            doctor_id = appointment.work_order.patient.doctor_id
            rows = []
            for channel in (Message.EMAIL, Message.SMS):
                message, created = Message.objects.get_or_create(
                    appointment_id=appointment.pk, appointment_version=appointment.version,
                    channel=channel, defaults={'kind': kind, 'recipient_id': doctor_id})
                if created:
                    enqueue_on_commit(send_message, str(message.pk))
                rows.append(message)
    except Exception as failure:  # noqa: BLE001 - logged by UUID and type only
        logger.error('message not written: kind %s appointment %s (%s)', kind, appointment.pk,
                     type(failure).__name__)
        return None
    return tuple(rows)


def order_message(order, kind):
    """Write the email row of `order` and `kind` (once: a replay finds it) and queue its send
    after commit. A row that ended `not_due` (e.g. the doctor switched to card before the
    confirmation went out) is due again and goes back to `pending`, as the old `run_once`
    path spent no mark on it. Runs in the payment's transaction under its own savepoint;
    never raises. Returns the row."""
    from .tasks import send_message
    try:
        with transaction.atomic():
            message, created = Message.objects.select_for_update().get_or_create(
                order_id=order.pk, kind=kind, defaults={'recipient_id': order.user_id})
            again = (not created and message.state == Message.FAILED
                     and message.reason == NOT_DUE)
            if again:
                message.state, message.reason = Message.PENDING, ''
                message.save(update_fields=['state', 'reason'])
            if created or again:
                enqueue_on_commit(send_message, str(message.pk))
    except Exception as failure:  # noqa: BLE001 - logged by UUID and type only
        logger.error('message not written: kind %s order %s (%s)', kind, order.pk,
                     type(failure).__name__)
        return None
    return message


def render(message, work_order):
    """(subject, body) in the recipient's language: the patient by code only."""
    patient = work_order.patient
    with translation.override(pdf.language_of(message.recipient)):
        url = f"{settings.SITE_URL}{reverse('patient', args=[patient.code])}"
        context = {'code': patient.code, 'stage': stage_label(STAGES[message.kind]), 'url': url,
                   'home_url': f"{settings.SITE_URL}{reverse('home')}"}
        template = TEMPLATES[message.kind]
        subject = ''.join(render_to_string(f'{template}_subject.txt', context).splitlines())
        body = render_to_string(f'{template}.txt', context)
    return subject.strip(), body


def _appointment_context(message, appointment):
    """The words of an appointment message: code, date, times, zone, length, patient link."""
    patient = appointment.work_order.patient
    try:
        zone = zoneinfo.ZoneInfo(appointment.doctor_zone)
        zone_name = appointment.doctor_zone
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        zone, zone_name = zoneinfo.ZoneInfo(settings.TIME_ZONE), settings.TIME_ZONE
    start, end = appointment.start.astimezone(zone), appointment.end.astimezone(zone)
    return {'code': patient.code, 'date': date_format(start, 'l j F Y'),
            'time': date_format(start, 'H:i'), 'end_time': date_format(end, 'H:i'),
            'zone': zone_name,
            'minutes': int((appointment.end - appointment.start).total_seconds() // 60),
            'url': f"{settings.SITE_URL}{reverse('patient', args=[patient.code])}",
            'home_url': f"{settings.SITE_URL}{reverse('home')}"}


def render_appointment(message, appointment):
    """(subject, body) of an appointment email in the doctor's language, with the
    appointment's current times in its stored doctor zone."""
    with translation.override(pdf.language_of(message.recipient)):
        context = _appointment_context(message, appointment)
        template = APPOINTMENT_TEMPLATES[message.kind]
        subject = ''.join(render_to_string(f'{template}_subject.txt', context).splitlines())
        body = render_to_string(f'{template}.txt', context)
    return subject.strip(), body


def render_appointment_sms(message, appointment):
    """The SMS text of an appointment message in the doctor's language."""
    with translation.override(pdf.language_of(message.recipient)):
        context = _appointment_context(message, appointment)
        return render_to_string(APPOINTMENT_SMS_TEMPLATES[message.kind], context).strip()


def _appointment_of(message):
    return Appointment.objects.select_related('work_order__patient').get(
        pk=message.appointment_id)


def _outcome(message, state, reason='', provider_id=''):
    message.state, message.reason = state, reason
    message.sent_at = timezone.now() if state == Message.SENT else None
    message.provider_id = provider_id
    message.save(update_fields=['state', 'reason', 'sent_at', 'provider_id'])
    logger.info('message %s kind %s outcome %s%s', message.pk, message.kind, state,
                f' ({reason})' if reason else '')


def render_sms(message, work_order):
    """The SMS text in the recipient's language: "MyTreatPlan:", the patient code, the
    stage and the patient page link; no name."""
    patient = work_order.patient
    with translation.override(pdf.language_of(message.recipient)):
        url = f"{settings.SITE_URL}{reverse('patient', args=[patient.code])}"
        context = {'code': patient.code, 'stage': stage_label(STAGES[message.kind]), 'url': url,
                   'home_url': f"{settings.SITE_URL}{reverse('home')}"}
        return render_to_string(SMS_TEMPLATES[message.kind], context).strip()


def _send_order_email(message):
    from cart import emails  # cart imports this module's `order_message`
    from payments.models import Order
    order = Order.objects.select_related('user').get(pk=message.order_id)
    email = emails.build(message.kind, order)
    if email is None:
        _outcome(message, Message.FAILED, NOT_DUE)
        return Message.FAILED
    email.send()
    _outcome(message, Message.SENT)
    return Message.SENT


def _send_email(message):
    if not message.recipient.email:
        _outcome(message, Message.FAILED, NO_ADDRESS)
        return Message.FAILED
    if message.order_id:
        return _send_order_email(message)
    if message.appointment_id:
        appointment = _appointment_of(message)
        if appointment.version != message.appointment_version:
            # The appointment moved on since: this message would show the wrong content.
            _outcome(message, Message.FAILED, NOT_DUE)
            return Message.FAILED
        subject, body = render_appointment(message, appointment)
        EmailMessage(subject, body, to=[message.recipient.email]).send()
        _outcome(message, Message.SENT)
        return Message.SENT
    work_order = WorkOrder.objects.select_related('patient').get(pk=message.work_order_id)
    subject, body = render(message, work_order)
    EmailMessage(subject, body, to=[message.recipient.email]).send()
    _outcome(message, Message.SENT)
    return Message.SENT


def _send_sms(message):
    if not message.recipient.phone:
        _outcome(message, Message.FAILED, NO_MOBILE)
        return Message.FAILED
    if message.appointment_id:
        appointment = _appointment_of(message)
        if appointment.version != message.appointment_version:
            _outcome(message, Message.FAILED, NOT_DUE)
            return Message.FAILED
        body = render_appointment_sms(message, appointment)
    else:
        work_order = WorkOrder.objects.select_related('patient').get(pk=message.work_order_id)
        body = render_sms(message, work_order)
    sid = sms.get_sender().send(message.recipient.phone, body, reference=str(message.pk))
    _outcome(message, Message.SENT, provider_id=sid if isinstance(sid, str) else '')
    return Message.SENT


def _queue_sms(email):
    """The email ended `failed`: write the SMS row of the same work order, version and kind
    (once: a replay finds it) and queue its send after commit. Never fails the caller."""
    from .tasks import send_message
    try:
        with transaction.atomic():
            message, created = Message.objects.get_or_create(
                work_order_id=email.work_order_id, work_order_version=email.work_order_version,
                channel=Message.SMS,
                defaults={'kind': email.kind, 'recipient_id': email.recipient_id})
            if created:
                enqueue_on_commit(send_message, str(message.pk))
    except Exception as failure:  # noqa: BLE001 - logged by UUID and type only
        logger.error('sms message not written for message %s (%s)', email.pk,
                     type(failure).__name__)


def send(message_id):
    """Send the row's email or SMS once, and keep the outcome on it: `sent` with the time, or
    `failed` with the reason (`no_address`, `no_mobile`, `twilio <code>` or the exception
    type). One try, no retry. A `failed` case email queues the SMS row; a `failed` order
    email has no SMS and is logged as an error (Sentry), so staff can send it again by hand.
    Returns the state it was set to, or None when the row was not `pending`."""
    with transaction.atomic():
        message = (Message.objects.select_for_update().select_related('recipient')
                   .get(pk=uuid.UUID(str(message_id))))
        if message.state != Message.PENDING:
            return None
        try:
            # A savepoint, so a database error here leaves the outer transaction usable
            # for the outcome below.
            with transaction.atomic():
                state = (_send_sms if message.channel == Message.SMS else _send_email)(message)
        except sms.SmsFailed as failure:
            _outcome(message, Message.FAILED, failure.detail)
            state = Message.FAILED
        except Exception as failure:  # noqa: BLE001 - kept on the row by type only
            _outcome(message, Message.FAILED, type(failure).__name__)
            state = Message.FAILED
        if state == Message.FAILED and message.order_id and message.reason != NOT_DUE:
            logger.error('order email not sent: %s order %s (%s)', message.kind,
                         message.order_id, message.reason)
        elif (state == Message.FAILED and message.channel == Message.EMAIL
              and not message.appointment_id):
            # An appointment email has its SMS row already (written up front).
            _queue_sms(message)
        return state
