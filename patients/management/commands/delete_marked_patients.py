"""Delete the patients marked for deletion at least 48 hours ago (epic-case-lifecycle 10.7,
AD-19; patients.service.delete_due).

    python manage.py delete_marked_patients

Run hourly by the `deletepatients` job in deploy/jobs.conf (through `manage.py runjob`). For
each patient whose mark is due it writes and verifies the patient's write-once archive
object (archive.service.write_patient), deletes its files, sends `work_order.deleted` for
each work order and deletes the work orders and the patient, keeping the trace
(`PatientDeletion`). A rerun deletes nothing more. It prints counts only, never a patient's
name or code, and refuses (non-zero exit) while an ARCHIVE_* setting is unset.
"""
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from patients.service import delete_due


class Command(BaseCommand):
    help = 'Archive, then delete, the patients marked for deletion 48 hours ago.'

    def handle(self, **options):
        stats = {}
        try:
            deleted = delete_due(stats=stats)
        except ImproperlyConfigured as error:
            raise CommandError(f'deletion refused: {error}') from None
        self.stdout.write(f'delete_marked_patients: {deleted} patients deleted')
        if stats.get('failed'):
            self.stdout.write(f"{stats['failed']} patient(s) kept for the next run: archive "
                              'or bucket failed (see Sentry)')
        if stats.get('skipped'):
            self.stdout.write(f"{stats['skipped']} patient(s) skipped (see the log)")
