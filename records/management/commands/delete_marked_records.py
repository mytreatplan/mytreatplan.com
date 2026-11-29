"""Delete the records files staff marked uploaded to the maker at least 7 days ago
(epic-case-lifecycle 10.6, AD-19; records.service.delete_due).

    python manage.py delete_marked_records

Run hourly by the `deleterecords` job in deploy/jobs.conf. Each file is deleted through
storage.service.delete as the system, with the patient's code in the DeletionTrace; the
records row keeps the mark and records `deleted_at`. A rerun deletes nothing more. Prints
a count only.
"""
from django.core.management.base import BaseCommand

from records.service import delete_due


class Command(BaseCommand):
    help = 'Delete the records files marked uploaded to the maker at least 7 days ago.'

    def handle(self, **options):
        deleted = delete_due()
        self.stdout.write(f'delete_marked_records: {deleted} records files deleted')
