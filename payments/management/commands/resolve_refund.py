"""Resolve a refund left `needs_attention`, as the system actor (epic-sales-finance), for staff
and staging until the admin site's button (13.4) exists. No gateway is called: check the
gateway's console first and record what you found.

    python manage.py resolve_refund <reference> --done --note "Redsys console: refunded on 2 Dec" [--gateway-refund-id ID]
    python manage.py resolve_refund <reference> --failed --note "Redsys console: no refund was made"

`--done` settles the refund as a normal refund settles (credit note, order `refunded`);
`--failed` closes it with no money moved and the order is refundable again. The note is
required. Prints the refund's state and the credit note's number.
"""
from django.core.management.base import BaseCommand, CommandError

from invoices.service import InvoiceError
from payments import refunds, service
from payments.models import Order, Refund


class Command(BaseCommand):
    help = 'Resolve the needs_attention refund of an order (--done or --failed, with --note).'

    def add_arguments(self, parser):
        parser.add_argument('reference')
        outcome = parser.add_mutually_exclusive_group(required=True)
        outcome.add_argument('--done', dest='outcome', action='store_const', const=Refund.DONE)
        outcome.add_argument('--failed', dest='outcome', action='store_const',
                             const=Refund.FAILED)
        parser.add_argument('--note', required=True)
        parser.add_argument('--gateway-refund-id', default='')

    def handle(self, *args, **options):
        order = Order.objects.filter(reference=options['reference']).first()
        if order is None:
            raise CommandError('no such order')
        refund = order.refunds.filter(state=Refund.NEEDS_ATTENTION).first()
        if refund is None:
            raise CommandError('the order has no refund that needs attention')
        try:
            resolved = refunds.resolve(
                refund, outcome=options['outcome'], actor=service.SYSTEM_ACTOR,
                note=options['note'], gateway_refund_id=options['gateway_refund_id'])
        except (service.OrderError, InvoiceError) as failure:
            raise CommandError(f'{type(failure).__name__}: {failure}') from None
        number = resolved.credit_note.number if resolved.credit_note_id else '-'
        self.stdout.write(f'refund {resolved.state} for order {order.reference}: '
                          f'credit note {number}')
