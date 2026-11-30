"""The message row (epic-case-lifecycle 10.2): what is to be told to whom about which version
of a work order, over which channel, and how it went. No patient data: the work order is a
plain UUID and the patient is reached through it only when a message is rendered. Written
only by `notifications.service`."""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class Message(models.Model):
    PENDING_APPOINTMENT = 'case_pending_appointment'
    PENDING_REVIEW = 'case_pending_review'
    PENDING_APPROVAL = 'case_pending_approval'
    ASSIGNED = 'case_assigned'
    KINDS = [(ASSIGNED, 'Case assigned'),
             (PENDING_APPOINTMENT, 'Case pending appointment'),
             (PENDING_REVIEW, 'Case pending review'),
             (PENDING_APPROVAL, 'Case pending approval')]

    EMAIL = 'email'
    SMS = 'sms'
    CHANNELS = [(EMAIL, 'Email'), (SMS, 'SMS')]

    PENDING, SENT, FAILED = 'pending', 'sent', 'failed'
    STATES = [(PENDING, 'Pending'), (SENT, 'Sent'), (FAILED, 'Failed')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=40, choices=KINDS)
    channel = models.CharField(max_length=10, choices=CHANNELS, default=EMAIL)
    # Plain UUID, no database link (as the other work order references); with the version it
    # makes the row once per real arrival at a stage.
    work_order_id = models.UUIDField()
    work_order_version = models.PositiveIntegerField()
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
            name='notifications_one_message_per_version_and_channel')]
