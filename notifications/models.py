"""The message row (epic-case-lifecycle 10.2): what is to be told to whom about which version
of a work order, over which channel, and how it went. No patient data: the work order is a
plain UUID and the patient is reached through it only when a message is rendered. Since 10.12
a row can instead be an order email (epic-ordering 9.20): `order_id` set, no work order, one
per order and kind. Written only by `notifications.service`."""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class Message(models.Model):
    PENDING_APPOINTMENT = 'case_pending_appointment'
    PENDING_REVIEW = 'case_pending_review'
    PENDING_APPROVAL = 'case_pending_approval'
    ASSIGNED = 'case_assigned'
    PENDING_PAYMENT = 'case_pending_payment'
    KINDS = [(ASSIGNED, 'Case assigned'),
             (PENDING_APPOINTMENT, 'Case pending appointment'),
             (PENDING_REVIEW, 'Case pending review'),
             (PENDING_APPROVAL, 'Case pending approval'),
             (PENDING_PAYMENT, 'Case pending payment')]
    ORDER_CONFIRMATION = 'order_confirmation'
    PAYMENT_RECEIPT = 'payment_receipt'
    ORDER_KINDS = [(ORDER_CONFIRMATION, 'Order confirmation'),
                   (PAYMENT_RECEIPT, 'Payment receipt')]

    # Appointment messages (epic-appointments 12.2): to the case's doctor, by email and by SMS,
    # both written up front. Keyed by `appointment_id` + `appointment_version`.
    APPOINTMENT_NEW = 'appointment_new'
    APPOINTMENT_MOVED = 'appointment_moved'
    APPOINTMENT_UPDATED = 'appointment_updated'
    APPOINTMENT_CANCELLED = 'appointment_cancelled'
    # 12.7: the specialist confirmed or declined a request; `expired` is the automatic decline.
    APPOINTMENT_CONFIRMED = 'appointment_confirmed'
    APPOINTMENT_DECLINED = 'appointment_declined'
    APPOINTMENT_EXPIRED = 'appointment_expired'
    APPOINTMENT_KINDS = [(APPOINTMENT_NEW, 'Appointment new'),
                         (APPOINTMENT_MOVED, 'Appointment moved'),
                         (APPOINTMENT_UPDATED, 'Appointment updated'),
                         (APPOINTMENT_CANCELLED, 'Appointment cancelled'),
                         (APPOINTMENT_CONFIRMED, 'Appointment confirmed'),
                         (APPOINTMENT_DECLINED, 'Appointment declined'),
                         (APPOINTMENT_EXPIRED, 'Appointment expired')]

    EMAIL = 'email'
    SMS = 'sms'
    CHANNELS = [(EMAIL, 'Email'), (SMS, 'SMS')]

    PENDING, SENT, FAILED = 'pending', 'sent', 'failed'
    STATES = [(PENDING, 'Pending'), (SENT, 'Sent'), (FAILED, 'Failed')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=40, choices=KINDS + ORDER_KINDS + APPOINTMENT_KINDS)
    channel = models.CharField(max_length=10, choices=CHANNELS, default=EMAIL)
    # Plain UUID, no database link (as the other work order references); with the version it
    # makes the row once per real arrival at a stage.
    work_order_id = models.UUIDField(null=True, blank=True)
    work_order_version = models.PositiveIntegerField(null=True, blank=True)
    # Order emails only: the order's UUID, a plain reference too.
    order_id = models.UUIDField(null=True, blank=True, db_index=True)
    # Appointment messages only (12.2): the appointment's UUID and the version it announces
    # (plain references too); with the channel they make the row once per appointment version.
    appointment_id = models.UUIDField(null=True, blank=True)
    appointment_version = models.PositiveIntegerField(null=True, blank=True)
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                  related_name='+')
    state = models.CharField(max_length=10, choices=STATES, default=PENDING)
    # A failed send's reason: `no_address` (email), `no_mobile` (SMS), `twilio <code>` (SMS
    # refused by Twilio) or the exception type.
    reason = models.CharField(max_length=100, blank=True)
    # SMS only (10.13): Twilio's message SID kept when the send is accepted, and the last
    # delivery status its callback reported (`delivered`, `undelivered`, `failed`, ...). A late
    # failure turns `state` to `failed` but keeps `sent_at`: the hand-over time to Twilio.
    provider_id = models.CharField(max_length=64, blank=True, db_index=True)
    delivery_status = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['created_at']
        constraints = [models.UniqueConstraint(
            fields=('work_order_id', 'work_order_version', 'channel'),
            name='notifications_one_message_per_version_and_channel'),
            models.UniqueConstraint(
                fields=('order_id', 'kind'), condition=models.Q(order_id__isnull=False),
                name='notifications_one_message_per_order_and_kind'),
            models.UniqueConstraint(
                fields=('appointment_id', 'appointment_version', 'channel'),
                condition=models.Q(appointment_id__isnull=False),
                name='notifications_one_message_per_appointment_version_and_channel'),
            models.CheckConstraint(
                condition=(models.Q(work_order_id__isnull=False, order_id__isnull=True,
                                    appointment_id__isnull=True)
                           | models.Q(work_order_id__isnull=True, order_id__isnull=False,
                                      appointment_id__isnull=True)
                           | models.Q(work_order_id__isnull=True, order_id__isnull=True,
                                      appointment_id__isnull=False)),
                name='notifications_work_order_xor_order')]
