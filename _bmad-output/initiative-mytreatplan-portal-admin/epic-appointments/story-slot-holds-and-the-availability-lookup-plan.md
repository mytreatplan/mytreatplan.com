---
title: 'Slot holds and the availability lookup'
type: 'feature'
ticket: '5'
created: '2026-12-03'
status: 'done'
baseline_revision: '1c1fc7c552748643b771f0f7dc2f87b416b55115'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/epic-appointments.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-recorded-appointment-on-the-case-page-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-change-and-cancel-an-appointment-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/coordination.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A specialist can serve two regions, and only the admin site sees all their appointments (AD-21). Before a doctor can book (12.6), the region needs the specialist's free slots and a way to hold one so that no two regions, and no staff recording, book the same time.

**Approach:**
- The admin site gets a `SlotHold` model: specialist, start, end, appointment UUID, work-order UUID, region, state `pending` / `firm` / `released`, and an expiry for `pending`. No patient data.
- mytp-core (0.56.0) replaces the staging `sample_availability` lookup with three hub calls from a region:
  - `free_slots`: a signed GET with the work order, the length in minutes, a start date and a limit;
  - `place_hold` and `release_hold`: signed POSTs, keyed on the appointment UUID the region generates, so a retry is harmless.
- Free slots are 11.2's `free_slots` for the case's assignee, with every `pending` or `firm` hold as busy and the lead counted as 72 working hours.
- A hold placed by a region is `pending` for 15 minutes. It becomes `firm` when the admin applies that appointment's `appointment.recorded` event, and lapses otherwise.
- Staff recording on the admin card (12.1) and moving or cancelling (12.2) place, move or release the hold on the admin site directly, before the region write. The hold is released if that write fails.

## Boundaries & Constraints

**Always:**
- **Lead:** a slot starts no earlier than 72 working hours from now. Working time counts 24 hours for each working day, in the specialist's zone; non-working days don't count (Friday booking → Wednesday, decision 10a). The helper is reused by 12.7's 24-hour expiry.
- **No overlap:** two `pending` or `firm` holds of one specialist never overlap. The check runs under a row lock on the specialist (`select_for_update` on the `User` row), and losing a race gives 409 `slot_taken`.
- **Scope:** the region asks only about its own work orders. The admin checks that `WorkloadEntry(uid)` is live, belongs to the caller's region and has an assignee; otherwise 404 or 409.
- **Length:** 15–60 minutes in 5-minute steps; the region sends the case's recorded minutes (12.3).
- **Admin down:** the region gets `unavailable`, `timeout` or `busy` from `integration/hub.py` and shows booking as unavailable. Nothing is retried in the background.
- **Past calls:** a staff-recorded call in the past places no hold.
- The `sample_availability` lookup, its contract, schema, setting, check and tests are removed in all three repos.

**Never:**
- The doctor's booking screen, confirmation, decline or expiry (12.6, 12.7).
- Patient data, names or links in a hold, a lookup or a log line.
- PostgreSQL-only constraints (tests run on SQLite).

**Decisions (2026-12-04):**
- Non-working days (1a): the specialist's own 11.2 calendar. A day with no working interval in their week, or wholly covered by an absence, is non-working; public holidays are entered as absences by the specialist or the Clinical Manager. This also settles 12.7's 24-hour expiry.
- Staff call over a hold (2a): refused with 409 and "this time is already booked for the specialist"; staff change the time.
- Delegation (3): full, as for 12.1 (push, PRs core → admin → portal, merge when green, tag and re-vendor, staging checks, completion commit). Built after 12.2 and 12.3; core 0.56.0 reserved.
- Size: one story, not split.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Free slots | dev case, assignee with a Mon–Fri week, 30 min, asked on Friday | slots from Wednesday on, none overlapping a hold | — |
| Two regions | a dev hold on Wed 10:00; dev-ae asks for the same specialist | Wed 10:00 not offered | — |
| Place twice | same appointment UUID | one hold | same answer |
| Race | two places on overlapping times | one `pending`, the other refused | 409 `slot_taken` |
| Firm | the `appointment.recorded` event for that UUID | hold `firm` | — |
| Lapse | no event within 15 min | hold no longer busy | — |
| Release | `release_hold` or a 12.2 cancel | hold `released`, the slot offered again | — |
| Move (12.2) | staff move a call | the hold moves under the same lock | 409 if the new time is taken |
| Other region | dev-ae asks about a dev work order | — | 404 |
| No assignee | case without a specialist | — | 409 + message |
| Admin stopped | lookup from dev | booking unavailable | `unavailable`, no traceback |

</frozen-after-approval>

## Code Map

- **Core (branch from master after 12.2's 0.55.0):**
  - `contracts/hub.py`: remove `SAMPLE_AVAILABILITY`/`_PATH` (:50-54), `SampleSlot` (:68), `SampleAvailability` (:82), `sample_availability()` (:134) and the `LOOKUP_READERS` entry (:158). Add `FreeSlots` (slots ≤ `MAX_SLOTS`), `HoldRequest` (appointment, work order, start, minutes) and `HoldAnswer`, with JSON schemas, registered in `contracts/__init__.py` (:135-136, :208, `__all__` :298/:305). Error code `slot_taken` in `contracts/errors.py` (`hub_lookup_error`, :149).
  - Remove `schemas/hub_sample_availability.json`; update `tests/test_hub.py` and the README. Version 0.56.0.
- **Admin:**
  - `calendars/models.py`: `SlotHold`; migration `calendars/0003`.
  - New `calendars/holds.py`: `place`, `firm`, `release`, `move`, `busy_for(user)` (pending unexpired + firm) and `add_working_time(user, start, hours)`. Lock: `select_for_update()` on the specialist's `User` inside `transaction.atomic` (pattern: `interface/service.py:34`).
  - `calendars/availability.py:89` `free_slots(user, *, after, duration, limit, busy, lead)`: lead is wall-clock today (:101, `earliest = after + lead`). Pass `lead=timedelta(0)` and `after=add_working_time(user, now, 72)` rather than changing its meaning for 11.3's `earliest_slot` (:130).
  - `interface/hub.py`: replace the sample view (:122) with `free_slots` (GET) and `place_hold`/`release_hold` (`require_POST` + `signed_endpoint`, `interface/calls.py:78`), each checking `caller_region()` (:96) against `WorkloadEntry.region` (`work_orders/models.py:19`). Routes `interface/urls.py:12-15`. Remove `INTERFACE_SAMPLE_LOOKUPS` (`mytp_admin/settings.py:88-94`), the `interface/checks.py` E001 check and its tests, and the sample tests in `interface/tests/test_hub.py`.
  - The 12.1 applier for `appointment.recorded` (in `interface/events.py` `appliers()`) also firms the hold with that appointment UUID; the 12.2 appliers release it on `cancelled` and update its times on `changed`.
  - The 12.1/12.2 card views place, move or release the hold before the remote write, and release a placed one when the write fails.
- **Portal:**
  - `integration/hub.py`: `lookup()` is GET-only. Add `post(path, body, reader)` with the same timeout, `MAX_RUNNING` and outcome handling.
  - New thin client `appointments/availability.py`: `free_slots(work_order, after, limit)`, `place_hold(appointment_id, work_order, start, minutes)` and `release_hold(appointment_id)`, used by 12.6.
  - `integration/management/commands/hub_lookup.py`: replace the `sample` entry (:8-22) with `free_slots` for staging checks. Remove the sample tests (`integration/tests/test_hub.py` :26-73, ~:134) and the `SampleAvailability` import in `integration/tests/test_vendored_core.py:97`.
- **Don't change:** 11.3's `earliest_slot` behaviour, `WorkingInterval`/`Absence`, the event ingest's signing.

## Tasks & Acceptance

**Execution:**
- [ ] Core: contracts, schemas, error code, removal, tests, 0.56.0; tag, then re-vendor both apps.
- [ ] Admin: `SlotHold`, `holds.py`, the three hub views, the appliers and card views wired to holds, removal of the sample, tests for every matrix row (the race test with two threads is skipped on SQLite; the lock path is still unit-tested).
- [ ] Portal: `hub.post`, `appointments/availability.py`, the command, removal of the sample, tests (timeouts and outcomes with the admin faked).

**Acceptance Criteria:**
- Given admindev running, when `hub_lookup free_slots` runs on dev for a dev case and a hold is placed on the first slot, then the same lookup from dev-ae for a case of the same specialist no longer offers that slot.
- Given admindev stopped, when the lookup runs on dev, then it reports `unavailable` with no traceback.

## Design Notes

- The hold is keyed on the region's appointment UUID, so placing is idempotent and the later `appointment.recorded` event finds it without any new field in 12.1's event.
- `pending` with a 15-minute expiry covers a region that places a hold and then fails before recording: nothing is left blocking the slot.
- Staff writes go through the admin site already, so they take the lock locally instead of calling the hub on themselves.

## Implementation Notes

- Repos and branches: `feat/12-5-slot-holds` in this repo (baseline 1c1fc7c5, after 12.1–12.3), `../mytp-core` (baseline 7d4a6c53, core master is 0.55.0) and `../mytp-admin` (baseline ddf1d663). Commit in each repo on that branch; do not push. Core version **0.56.0** (reserved in `../coordination.md`): tag core locally `v0.56.0` (delete any stale local one first) and run `MYTP_CORE_REPO=<abs path to ../mytp-core> bash scripts/vendor-mytp-core.sh v0.56.0` in both apps (local tag only); reinstall the wheel into `../.venv` (portal) and `/private/tmp/claude-501/admin-venv` (admin).
- The Code Map was written before 12.1/12.2 were built; line numbers may have moved. As built:
  - the admin `AppointmentEntry` is `calendars/models.py`, migration `calendars/0003_appointmententry`, so `SlotHold` takes **`calendars/0004`**;
  - the `appointment.recorded/changed/cancelled` appliers are in `calendars/events.py` (registered from `interface/events.py appliers()`), so firming/moving/releasing a hold goes there;
  - the admin card write views are `work_orders/views.py` `appointments_record`, `appointments_change`, `appointments_cancel`;
  - 12.3's recorded minutes are `WorkOrder.call_minutes` on the portal.
- Any new admin test path must be listed in the admin `pytest.ini` testpaths; new Spanish strings need `compilemessages -l es`. Portal suite runs serially (no xdist); the 11 local WeasyPrint PDF failures in `invoices/tests` are known. Admin suite env: the CI workflow env (`SECRET_KEY=ci-only-not-a-secret`, `DEBUG=False`, `SECURE_SSL_REDIRECT=False`, `ALLOWED_HOSTS=localhost,127.0.0.1,testserver`, sqlite `DATABASE_URL`, the test FIELD/BLIND keys, `ALLOW_FAKE_VERIFICATION=True`), run serially.
- Sandbox: heredocs fail (write files instead); use `uv run --no-cache`; the sibling repos need the sandbox off.

## Verification

**Commands:**
- core, admin and portal suites pass; `makemigrations --check` is clean in both apps.

**Manual checks:**
- On staging: the acceptance criteria above, and one admin log line per hold call with UUIDs only.

## Review Triage Log

Quick lens (Opus), 2026-12-04.

| # | Finding | Verdict | Route | Evidence |
|---|---|---|---|---|
| 1 | `place_hold` accepts any time: past, inside the 72-working-hour lead, outside working hours | medium | patch | The lead is checked only in `holds.available`; the hub path checks shape, scope and overlap only. Now refused unless the slot is one `available` would offer. |
| 2 | A region can release or move a `firm` hold through `release_hold` / `place_hold` | medium | patch | `release` ignores the state and `place` keeps `firm` while moving; the hold then no longer matches the recorded appointment until the next event. Refused on the hub path. |
| 3 | `snapshot`/`restore` drop `work_order_uid` | low | patch | `move`→`place` overwrites it; a failed region write restored only the times. Added to the snapshot. |
| 4 | `rekey` collides when the `recorded` event is applied first (IntegrityError logged, a duplicate pending hold left) | medium | patch | `sync` creates the firm hold under the real id; `rekey` now drops the temporary hold in that case. |
| 5 | A daylight-saving day counts 23 h or 25 h, not 24 h | low | reject | One hour off on two days a year at the lead's edge; making each working day count 24 h changes the helper's walk for a negligible gap. |
| 6 | 404 message names a work order also for an unknown appointment | low | patch | `HUB_LOOKUP_MESSAGES[NOT_FOUND]` reworded to cover both. |
| 7 | Stale "sample lookup" wording in core `pyproject.toml`, `__init__.py`, the admin README and `interface/hub.py` docstring | low | patch | The plan removes the sample in all three repos; docs aligned. |

Verification (2026-12-04, after the patches): core CI green (merged #24, tag v0.56.0); admin 2530 passed, 13 skipped (the two-thread race is PostgreSQL-only); portal 5911 passed, 17 skipped, plus the 11 known local WeasyPrint PDF failures in `invoices/tests`; `makemigrations --check` clean in both apps. Commits: core 707e801 + adf5304, admin 17b79da + 202a93a, portal ea37335 + 6b04fad.

## Staging

- Merged on 2026-12-04:
  - core #24 → 58d2156 (tag v0.56.0);
  - admin #73 → 13b9439 (the first CI run failed the PostgreSQL-only race test, whose flush had emptied the region seed; fixed in the test and re-run green);
  - portal #193 → db8c60c.
  Deployed to dev, dev-ae and admindev.
- Checks on 2026-12-04 (Fri, 09:29 Madrid), with `hub_lookup` on dev:
  1. Work order 3abe4788 was refused 409 `no_specialist`: its assignee is not an admin user. Of the live cases in the stage window, only 059b37c0 (pending_registers_upload, dev) has an active Clinical User as assignee; it was used.
  2. That specialist had no working week, so `free_slots` answered an empty list (correct). For the check, Mon-Fri 09:00-17:00 Madrid was added on admindev, and removed at the end (5 intervals removed, 0 left).
  3. `free_slots` (30 minutes) offered Wed 2026-12-09 from 09:30 Madrid (08:30 UTC): 72 working hours from Friday 09:29, Saturday and Sunday not counted.
  4. `place_hold` at 09:00 UTC answered `pending`, expiring 15 minutes later; placing the same appointment again answered the same hold; another appointment on the same time was refused 409 `slot_taken`.
  5. `free_slots` no longer offered 09:00 UTC. dev-ae has no case of this specialist, so the second lookup ran from dev too.
  6. `release_hold` answered `released`; `free_slots` offered 09:00 UTC again.
  7. The admindev log held one line per call, with the issuer and key id only.
- Owed by hand: with admindev stopped, `hub_lookup free_slots` from dev answers `unavailable` without a traceback.
