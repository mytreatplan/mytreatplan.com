"""Fill the call allowance of the work orders that were paid before it was recorded
(epic-appointments 12.3).

    python manage.py fill_call_allowance

A work order that has left `pending_payment` (and is not cancelled) and whose allowance was
never recorded (`call_allowance_at` empty) gets `calls`, `call_minutes` and `call_premium`: the
product's calls plus the call extras of the doctor's subscription on the payment day (the
order's `paid_at` in the site zone, else the row's creation). The doctor's level that day is
rebuilt from the subscription change log (`subscriptions.service.tier_at`), falling back to
their level on that day when there is no log; the catalogue is today's (best effort). Each
row is filled in its own transaction under its lock; a row whose allowance was recorded (also
with no calls) is never touched, so a second run fills none. Prints the counts only: no code and no
name.
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from catalogue import resolver
from mytp_core import stages
from patients import service
from patients.models import Patient, WorkOrder
from payments.models import Order
from subscriptions import service as subscriptions


class Command(BaseCommand):
    help = 'Fill the call allowance of the paid work orders that have none.'

    def handle(self, **options):
        filled = skipped = 0
        todo = (WorkOrder.objects.filter(call_allowance_at__isnull=True)
                .exclude(stage__in=[stages.PENDING_PAYMENT, stages.CANCELLED])
                .exclude(product_id__isnull=True).order_by('created_at', 'id')
                .values_list('pk', flat=True))
        for pk in list(todo):
            if self._fill(pk):
                filled += 1
            else:
                skipped += 1
        self.stdout.write(f'fill_call_allowance: {filled} filled, {skipped} without calls or '
                          f'a doctor')

    def _fill(self, pk):
        with transaction.atomic():
            row = (WorkOrder.objects.select_for_update().filter(pk=pk, call_allowance_at__isnull=True)
                   .first())
            if row is None:
                return False
            product = resolver.product(row.product_id)
            if product is None:
                return False
            patient = Patient.objects.select_related('doctor').filter(
                pk=row.patient_id).first()
            if patient is None or patient.doctor is None:
                return False
            doctor = patient.doctor
            paid_at = (Order.objects.filter(pk=row.order_id).values_list('paid_at', flat=True)
                       .first() if row.order_id else None) or row.created_at
            tier, subscription = subscriptions.tier_at(doctor, paid_at)
            calls, minutes, premium = service.allowance(product, tier, subscription)
            row.calls, row.call_minutes, row.call_premium = calls, minutes, premium
            row.call_allowance_at = timezone.now()
            row.save(update_fields=['calls', 'call_minutes', 'call_premium',
                                    'call_allowance_at'])
            return calls is not None
