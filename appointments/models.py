"""The appointments of a work order (epic-appointments 12.1), written only by
`appointments.service`."""
import uuid

from django.db import models
from django.utils import timezone

from accounts.crypto import EncryptedCharField
from patients.models import WorkOrder

LINK_MAX_LENGTH = 500
RECORDED = 'recorded'
# A call the doctor booked on the site (12.6): it starts `requested`.
BOOKED = 'booked'
ORIGINS = (RECORDED, BOOKED)
REQUESTED = 'requested'
CONFIRMED = 'confirmed'
DECLINED = 'declined'
CANCELLED = 'cancelled'
STATES = (REQUESTED, CONFIRMED, DECLINED, CANCELLED)


class Appointment(models.Model):
    """A call between a specialist and a case's doctor, recorded by staff after they arranged
    it outside the site (origin `recorded`, state `confirmed`).

    Both zones are kept as they were when it was recorded: the specialist's from the admin
    directory and the doctor's from their profile (else the site's). The start and end are UTC.
    The meeting link is https only, field-encrypted and stays in the region: staff read it
    through the remote resource and the doctor sees it on the case page; it is never in an
    event, the admin site's copy or an audit entry (AD-23). The row goes with its work order."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    work_order = models.ForeignKey(WorkOrder, on_delete=models.CASCADE,
                                   related_name='appointments')
    # The case's assigned specialist when it was recorded (an admin user's UUID, no link).
    specialist_uuid = models.UUIDField()
    start = models.DateTimeField()
    end = models.DateTimeField()
    specialist_zone = models.CharField(max_length=64)
    doctor_zone = models.CharField(max_length=64)
    link = EncryptedCharField(max_length=LINK_MAX_LENGTH, blank=True, default='')
    origin = models.CharField(max_length=16, default=RECORDED)
    state = models.CharField(max_length=16, default=CONFIRMED)
    recorded_by_uuid = models.UUIDField(null=True, blank=True)
    recorded_by_role = models.CharField(max_length=40, blank=True, default='')
    recorded_at = models.DateTimeField(default=timezone.now)
    version = models.PositiveIntegerField(default=1)
    # Recorded by staff when the case had no calls left (12.4): decided once, under the work
    # order's lock, and kept when an earlier call is cancelled later.
    over_allowance = models.BooleanField(default=False)

    class Meta:
        ordering = ['start', 'id']

    def __str__(self):
        return f'Appointment {self.pk}'
