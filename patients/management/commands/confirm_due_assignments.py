"""Firm the proposed case assignments 24 hours old (epic-case-lifecycle 10.10;
patients.service.confirm_due).

    python manage.py confirm_due_assignments

Run every 15 minutes by the `confirmassignments` job in deploy/jobs.conf. Each case still
pending assignment whose proposal is 24 hours old gets the `assign` move to the proposed
assignee as the system (stage `assigned`, history row, `work_order.stage_changed`, the
doctor's `case_assigned` message). A rerun does nothing more. Prints counts only, never a
patient's name or code.
"""
from django.core.management.base import BaseCommand

from patients.service import confirm_due


class Command(BaseCommand):
    help = 'Firm the proposed case assignments that are 24 hours old.'

    def handle(self, **options):
        stats = {}
        confirmed = confirm_due(stats=stats)
        self.stdout.write(f'confirm_due_assignments: {confirmed} cases assigned')
        if stats.get('failed'):
            self.stdout.write(f"{stats['failed']} case(s) kept for the next run (see Sentry)")
        if stats.get('skipped'):
            self.stdout.write(f"{stats['skipped']} case(s) skipped")
