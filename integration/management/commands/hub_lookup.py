"""Run a hub call against the admin site and print its answer (epic-admin-interface entry 7;
epic-appointments 12.5).

    python manage.py hub_lookup free_slots --work-order <uuid> [--minutes 30] [--after 2026-12-14]
                                           [--limit 10]
    python manage.py hub_lookup place_hold --work-order <uuid> --appointment <uuid>
                                           --start 2026-12-14T09:00:00Z [--minutes 30]
    python manage.py hub_lookup release_hold --appointment <uuid>
    python manage.py hub_lookup invoice-series

`free_slots` is the free slots of the work order's assignee (GET /api/v1/hub/free-slots; the
staging checks of 12.5 run it on dev and dev-ae). `place_hold` and `release_hold` place and
release a slot hold for a made-up appointment id, to check that the other region no longer is
offered the slot. `invoice-series` is the highest invoice and credit-note number per series of
this region (served by the admin site on every deploy; the restore runbook's
`resume_invoice_numbering` uses it). The answer is printed as JSON and stored nowhere. A failure
prints one line, ``hub_lookup free_slots: unavailable (network)`` or ``refused
(http_404_not_found)``, and exits non-zero, without a traceback.
"""
import json
import re
from datetime import datetime

from django.core.management.base import BaseCommand, CommandError

from integration.hub import HubLookupFailed, lookup, post
from mytp_core.contracts import FreeSlots, HoldAnswer, InvoiceSeriesHighestAnswer
from mytp_core.contracts.hub import (FREE_SLOTS_PATH, INVOICE_SERIES_HIGHEST_PATH,
                                     MAX_MINUTES, MAX_SLOTS, MIN_MINUTES, MINUTES_STEP,
                                     PLACE_HOLD_PATH, RELEASE_HOLD_PATH)

NAMES = ('free_slots', 'place_hold', 'release_hold', 'invoice-series')
_UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


class Command(BaseCommand):
    help = 'Run a hub call against the admin site and print its answer.'

    def add_arguments(self, parser):
        parser.add_argument('name', choices=sorted(NAMES), help='The call to run.')
        parser.add_argument('--work-order', help='The work order id (free_slots, place_hold).')
        parser.add_argument('--appointment', help='The appointment id (place_hold, '
                                                  'release_hold).')
        parser.add_argument('--minutes', type=int, default=30,
                            help='The call length, 15 to 60 in steps of 5 (default 30).')
        parser.add_argument('--after', help='free_slots: the first date, YYYY-MM-DD.')
        parser.add_argument('--limit', type=int, default=10, help='free_slots: at most this many.')
        parser.add_argument('--start', help='place_hold: the start, UTC, YYYY-MM-DDTHH:MM:SSZ.')

    def handle(self, *args, name, **options):
        try:
            answer = self._run(name, options)
        except HubLookupFailed as exc:
            raise CommandError(f'hub_lookup {name}: {exc}') from None
        self.stdout.write(json.dumps(answer.model_dump(mode='json'), sort_keys=True))

    def _run(self, name, options):
        if name == 'invoice-series':
            return lookup(INVOICE_SERIES_HIGHEST_PATH, InvoiceSeriesHighestAnswer)
        if name == 'release_hold':
            return post(RELEASE_HOLD_PATH, {'appointment': self._uuid(options, 'appointment')},
                        HoldAnswer)
        minutes = options['minutes']
        if not MIN_MINUTES <= minutes <= MAX_MINUTES or minutes % MINUTES_STEP:
            raise CommandError(f'--minutes is {MIN_MINUTES} to {MAX_MINUTES} in steps of '
                               f'{MINUTES_STEP}.')
        work_order = self._uuid(options, 'work_order')
        if name == 'place_hold':
            start = options['start'] or ''
            try:
                datetime.strptime(start, '%Y-%m-%dT%H:%M:%SZ')
            except ValueError:
                raise CommandError('--start is YYYY-MM-DDTHH:MM:SSZ (UTC).') from None
            return post(PLACE_HOLD_PATH, {
                'appointment': self._uuid(options, 'appointment'), 'work_order': work_order,
                'start': start, 'minutes': minutes}, HoldAnswer)
        if not 1 <= options['limit'] <= MAX_SLOTS:
            raise CommandError(f'--limit is 1 to {MAX_SLOTS}.')
        query = {'work_order': work_order, 'minutes': minutes, 'limit': options['limit']}
        if options['after']:
            query['after'] = options['after']
        return lookup(FREE_SLOTS_PATH, FreeSlots, query)

    @staticmethod
    def _uuid(options, key):
        value = options[key] or ''
        if not _UUID_RE.fullmatch(value):
            raise CommandError(f'--{key.replace("_", "-")} is a UUID (lower case, with hyphens).')
        return value
