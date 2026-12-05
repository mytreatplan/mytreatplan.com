"""Sweep the file bucket (storage.sweep): forget expired pending uploads, delete
`quarantine/` objects with no StoredObject row (older than a day, or over their limit),
enqueue again the deletions still pending and the scans that never finished, and delete
the uploads a purpose never claimed (`unclaimed_after`).

    python manage.py sweep_storage

Run hourly by the `sweepstorage` job in deploy/jobs.conf. Prints counts only. On a site
without the STORAGE_* bucket settings the bucket step is skipped.
"""
from django.core.management.base import BaseCommand

from storage.sweep import sweep


class Command(BaseCommand):
    help = ('Delete row-less quarantine objects and expired pending uploads; retry pending '
            'deletions and unfinished scans.')

    def handle(self, **options):
        counts = sweep()
        orphans = ('skipped (bucket not configured)' if counts['orphans'] is None
                   else f"{counts['orphans']} deleted")
        self.stdout.write(f"sweep_storage: {counts['pending']} pending uploads forgotten, "
                          f"orphan objects {orphans}, {counts['redeletes']} deletions enqueued again, "
                          f"{counts['rescans']} scans enqueued again, "
                          f"{counts['stale_scans']} waiting for a scan over 6 hours, "
                          f"{counts['unclaimed']} unclaimed objects deleted, "
                          f"{counts['refinished']} STL or case file completions enqueued again, "
                          f"{counts['finish_failed']} given up")
