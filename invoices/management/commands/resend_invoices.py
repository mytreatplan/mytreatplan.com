"""Send every invoice and credit note to the admin site again, with its line costs (mytp-core
0.59.0, epic-sales-finance 13.8).

    python manage.py resend_invoices --dry-run   # count only, sends nothing
    python manage.py resend_invoices             # record `invoice.issued` again for each

The admin site's accounting copy accepts each invoice once, so the invoices it already holds
cannot gain their provider costs any other way. Each invoice, in issue order (`issued_at`, then
`number`), is recorded again on the outbox with an aggregate version above every earlier send
(`invoices.feed.resend_invoice`); the admin site then fills in only the line costs of the copy
it holds, and stores an invoice it never had. The invoices are read in batches (which
only limit the rows read at a time), and each invoice is sent in its own transaction. A failure on one invoice is reported (its number only) and does not stop
the others; the command then exits non-zero. Running it again is harmless: it sends higher
versions and leaves the admin copy the same.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from invoices import feed
from invoices.models import Invoice

BATCH = 200


class Command(BaseCommand):
    help = 'Send every invoice to the admin site again, with its line costs.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='Only count the invoices; send nothing.')
        parser.add_argument('--batch-size', type=int, default=BATCH,
                            help=f'Invoices read at a time (default {BATCH}).')

    def handle(self, *args, dry_run=False, batch_size=BATCH, **options):
        if batch_size < 1:
            raise CommandError('--batch-size must be at least 1')
        ordered = Invoice.objects.order_by('issued_at', 'number', 'pk')
        if dry_run:
            self.stdout.write(f'{ordered.count()} invoice(s) would be sent again (dry run)')
            return
        ids = list(ordered.values_list('pk', flat=True))
        sent = failed = 0
        for start in range(0, len(ids), batch_size):
            batch = ids[start:start + batch_size]
            by_id = {invoice.pk: invoice for invoice in
                     Invoice.objects.filter(pk__in=batch).select_related('order', 'original')}
            for pk in batch:
                invoice = by_id[pk]
                try:
                    with transaction.atomic():
                        feed.resend_invoice(invoice)
                except Exception as failure:  # noqa: BLE001 - one invoice never stops the rest
                    failed += 1
                    self.stderr.write(f'invoice {invoice.number}: not sent '
                                      f'({type(failure).__name__})')
                else:
                    sent += 1
        self.stdout.write(f'{sent} invoice(s) sent again, {failed} failed')
        if failed:
            raise CommandError(f'resend_invoices: {failed} invoice(s) not sent')
