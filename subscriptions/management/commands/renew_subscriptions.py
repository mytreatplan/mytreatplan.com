"""The daily annual renewals (epic-subscriptions 8.6) and monthly charges (8.7;
`renewsubscriptions` in deploy/jobs.conf, daily 05:00 UTC), through `subscriptions.service`:

1. `due_reminders`: queue the reminder of each annual subscription with auto-renew on that
   ends within 30 days, and of each monthly one whose commitment renews within 30 days
   (once per record and term);
2. `renew_due`: on (or after) `ends_on`, make the renewal order and charge the saved card;
   no card or a decline emails a payment link (once per record and term);
3. `charge_months_due`: each monthly subscription's month due (its own order, charged to
   the saved card; the first month after the term renews it), or a retry of a failed one on
   days 1, 3 and 7 (a payment link by email at each failure; the day-7 one failed: Basic);
4. `drop_unrenewed`: the day after `ends_on`, drop a term not renewed to Basic (a term
   whose automatic renewal was off: the "subscription ended" email, epic-subscriptions 8.9);
5. `switch_renewed_terms` (8.9): on the first day of an annual term renewed at Advanced
   (a downgrade the doctor chose), the record moves from Premium to Advanced;
6. `grant_manual_terms` (8.10): the included cases of the 12-month window that starts for a
   manual subscription (its first window is granted when staff assign it); and, in
   `drop_unrenewed`, a manual subscription whose end date has passed drops to Basic the day
   after, with the "subscription ended" email.

    python manage.py renew_subscriptions

Prints the counts only (no email, name or card). Running it again the same day sends,
orders, charges and drops nothing more. A failure for one record is logged by its UUID and
never stops the run.
"""
from django.core.management.base import BaseCommand

from catalogue import resolver
from subscriptions import service


class Command(BaseCommand):
    help = ('Remind, renew and end the annual subscriptions that are due, and charge the '
            'monthly ones.')

    def handle(self, *args, **options):
        day = resolver.today()
        reminders = service.due_reminders(day)
        renewed = service.renew_due(day)
        months = service.charge_months_due(day)
        dropped = service.drop_unrenewed(day)
        switched = service.switch_renewed_terms(day)
        granted = service.grant_manual_terms(day)
        outcomes = ', '.join(f'{name} {count}' for name, count in sorted(renewed.items()))
        charged = ', '.join(f'{name} {count}' for name, count in sorted(months.items()))
        self.stdout.write(f'renew_subscriptions: {reminders} reminder(s) queued; '
                          f'renewals: {outcomes or "none"}; months: {charged or "none"}; '
                          f'{dropped} dropped to Basic; {switched} moved to a lower level; '
                          f'{granted} manual grant(s)')
