"""Send the live work orders' current state to the admin site (epic-clinical-ops 11.1): the
backfill after mytp-core 0.43.0 added the assignee, the patient code and the doctor's client
uid to the work-order events, or a manual re-send.

    python manage.py sync_work_orders --all
    python manage.py sync_work_orders <uuid> [<uuid> ...]

Each work order, in its own transaction under its row lock, gets its next version (no stage
change, no history row) and a `work_order.stage_changed` event with its current stage and the
new fields (the same event as `patients.service.sync_work_order`). `--all` takes every live
work order (`mytp_core.stages.LIVE_STAGES`). The outbox delivers them (the nudge task, or the
`dispatchoutbox` job within a minute). Prints the counts; an unknown uuid is printed and
skipped; a work order whose event the contract refuses fails the command once the others
are sent. Work-order ids only: no patient name or code is printed (AD-23).
"""
import uuid

from django.core.management.base import BaseCommand, CommandError

from integration import outbox
from mytp_core import stages
from patients import service
from patients.models import WorkOrder


class Command(BaseCommand):
    help = "Send work orders' current state to the admin site (work_order.stage_changed)."

    def add_arguments(self, parser):
        parser.add_argument('uuids', nargs='*', help='Work order ids.')
        parser.add_argument('--all', action='store_true', help='Every live work order.')

    def handle(self, *args, uuids, all, **options):
        if all == bool(uuids):
            raise CommandError('sync_work_orders: give --all or one or more ids (not both).')
        unknown, failed, sent = [], [], 0
        if all:
            targets = list(WorkOrder.objects.filter(stage__in=sorted(stages.LIVE_STAGES))
                           .order_by('created_at', 'id').values_list('pk', flat=True))
        else:
            targets = []
            for text in uuids:
                try:
                    targets.append(uuid.UUID(text))
                except ValueError:
                    unknown.append(text)
        for pk in targets:
            try:
                found = service.sync_work_order(pk)
            except (ValueError, outbox.OutboxError) as exc:
                failed.append(str(pk))
                self.stderr.write(f'sync_work_orders: {pk} failed: {type(exc).__name__}: {exc}')
                continue
            if found:
                sent += 1
            else:
                unknown.append(str(pk))
        self.stdout.write(f'sync_work_orders: {sent} work_order.stage_changed sent')
        for item in unknown:
            self.stderr.write(f'sync_work_orders: unknown work order {item} (skipped)')
        if failed:
            raise CommandError(f'sync_work_orders: failed: {", ".join(failed)}')
