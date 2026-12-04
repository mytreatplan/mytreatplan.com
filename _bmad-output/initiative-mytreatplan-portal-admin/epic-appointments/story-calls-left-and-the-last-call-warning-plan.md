---
title: 'Calls left and the last-call warning'
type: 'feature'
ticket: '4'
created: '2026-12-04'
status: 'done'
baseline_revision: '65b3290'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/epic-appointments.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-call-allowance-recorded-at-payment-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-recorded-appointment-on-the-case-page-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** 12.3 records each paid case's calls, but nothing counts them. The doctor cannot see how many calls are left, entry 6 has no rule to block a booking at zero, and staff cannot tell when a call they record goes beyond what was paid for.

**Approach:** The portal gets one counting function in `appointments/service.py`. It compares the work order's recorded `calls` with its counted appointments and returns calls / used / left / can_book / last_call. The patient file's appointments block shows the calls left. A call recorded by staff when nothing is left is stored as over the allowance and marked on the admin card.

## Boundaries & Constraints

**Always:**
- Counted appointments are those in state `requested` or `confirmed`, past ones included. A call that has happened is used. Cancelled and declined appointments do not count. The states are one tuple, `COUNTED`, so 12.6 and 12.7 add nothing.
- "Held" has no region-side meaning. The doctor's booking writes a `requested` row in the same request that places the hold (12.6), so the row is what counts.
- Calls left is never negative. A work order with no allowance (`calls` null: no calls, or not paid or backfilled) has no limit and shows no calls-left line.
- `over_allowance` is decided once, when the appointment is recorded, under the work-order lock that `record` already takes. It is set when the counted calls before this one are at least `calls`. Later cancellations do not clear it.
- Staff can always record (decision 4a). The flag never refuses a record.
- No patient data or names in anything sent to the admin site (AD-23).

**Never:**
- The booking screen, the booking-time warning dialog or the contact message at zero: those are 12.6. 12.4 only supplies the function and the calls-left line.
- Any catalogue or subscription maths. Read `WorkOrder.calls` only; `calls_under` / `resolver.calls` are for payment time.
- An `over_allowance` field on the `appointment.*` events (nothing reads it until the calendars; an optional field can be added later).

**Decisions (user, 2026-12-04):**
- Over the allowance (1a): stored on the portal appointment and shown as a badge on the admin card, through an optional `over_allowance: bool = False` on core `AppointmentItem`. mytp-core **0.57.0** (reserved in `coordination.md`). The doctor sees the call as normal, with calls left at 0.
- Zero calls (2a): the block says "No calls left"; 12.6 adds the contact message where the Book button would be.
- Delegation (user, 2026-12-04): full, for 12.4, 12.6 and 12.7. Push, PR, merge when green after the branch checks of `coordination.md` §3, staging checks on dev, completion commit. Built in order 12.4 → 12.6 → 12.7; the session is cleared after 12.6.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Two calls, none used | `calls=2`, no rows | left 2, can_book, not last_call | — |
| One recorded | one confirmed row | left 1, can_book, last_call | — |
| Two recorded | two confirmed rows (one past) | left 0, cannot book | — |
| Third by staff | `record` at 0 left | recorded, `over_allowance=True`, admin card marks it | — |
| Cancelled call | one confirmed + one cancelled | left 1 | — |
| No allowance | `calls` null | no limit, can_book, no calls-left line | — |
| Block, no rows | in window, `calls=2`, no rows | block shows "2 calls left" | — |
| Block, no allowance, no rows | `calls` null | no block (current behaviour) | — |
| Outside window | stage pending assignment | no block | — |

</frozen-after-approval>

## Code Map

- **Allowance:** `patients/models.py:179-188` `WorkOrder.calls`, `call_minutes`, `call_premium`, `call_allowance_at` (12.3).
- **Model:** `appointments/models.py` — add `REQUESTED`, `DECLINED` constants (core already has them; choices only) and `over_allowance = BooleanField(default=False)`. Migration.
- **Service:** `appointments/service.py` — `COUNTED`, `calls_status(work_order) -> CallsStatus | None` (dataclass: calls, used, left, can_book, last_call), thin `can_book(wo)` for 12.6. `record` (~:122-156) sets `over_allowance` under its existing lock (`select_for_update` on the work order). `doctor_view` (~:276) gains a `calls` entry and no longer returns None when the case has an allowance in the window.
- **Template:** `appointments/templates/appointments/_appointments.html` — calls-left line with `{% blocktranslate count %}`, a "No calls left" line; `data-appointments-calls-left`. ES strings + `compilemessages -l es`.
- **Staff read:** `integration/appointments.py` `_item` (~:70) passes `over_allowance`.
- **Core:** `mytp_core/contracts/remote.py:408` `AppointmentItem` gains `over_allowance: bool = False`; regenerate `schemas/remote_appointment*.json`; version 0.57.0 in pyproject, `__init__`, README; core tests.
- **Admin:** `work_orders/views.py:905` `_appointments_card` and `_appointments_card.html` show an "Over the allowance" badge; re-vendor; `interface/tests/test_vendored_core.py`, `layout/tests/test_deploy.py`.
- **Tests constraining names:** `appointments/tests/test_appointments.py:74` `test_no_block_without_appointments` (fixture has no allowance, so still holds), the window tests; `integration/tests/test_remote_appointments.py:136` asserts the event payload exactly (unchanged: no event field).

## Tasks & Acceptance

**Execution:**
- [ ] Core 0.57.0: `AppointmentItem.over_allowance`, schema, version bump, tests; local tag for vendoring.
- [ ] Portal: model + migration, `calls_status` / `can_book`, `record` sets the flag, `doctor_view` + template, `_item`, re-vendor, ES strings.
- [ ] Admin: re-vendor, badge on the card.
- [ ] Tests for every matrix row.

**Acceptance Criteria:**
- Given a dev case with two calls, when staff record one, then the patient file shows "1 call left"; after a second, "No calls left" and `can_book` is False; a third recorded by staff shows "Over the allowance" on the admindev card.

## Design Notes

- A stored flag rather than computing it on read: a computed flag would move to another call when an earlier one is cancelled, and staff would see the mark jump.
- Counting past calls: decision 2a of 12.1 says a past call "will count toward the calls used once 12.4 exists".

## Implementation Notes

- Repos and branches: `feat/12-4-calls-left` in this repo (baseline 65b3290, master with 12.1–12.3 and 12.5 merged), `../mytp-core` (baseline 58d2156, core master is 0.56.0) and `../mytp-admin` (baseline 723fbed, includes the holds-test clock fix #75). Commit in each repo on that branch; do not push. Core version **0.57.0** (reserved in `../coordination.md`): bump pyproject, `__init__` and README; tag core locally `v0.57.0` (delete any stale local one first) and run `MYTP_CORE_REPO=<abs path to ../mytp-core> bash scripts/vendor-mytp-core.sh v0.57.0` in both apps (local tag only); update both apps' `test_vendored_core.py` and the admin's `layout/tests/test_deploy.py`; reinstall the wheel into `../.venv` (portal) and `/private/tmp/claude-501/admin-venv` (admin).
- Order: core first (the `AppointmentItem` field, schema regeneration, tests), then the portal (model + migration, `calls_status`/`can_book`, `record` flag, `doctor_view`, template, `_item`), then the admin card badge.
- As built by 12.1–12.5: the portal appointment service is `appointments/service.py` (`record`, `change`, `cancel`, `doctor_view`, `_entry`, `event_payload`); the staff read item is built in `integration/appointments.py` `_item`; the admin card is `work_orders/views.py` `_appointments_card` + `work_orders/templates/work_orders/_appointments_card.html`. `integration/tests/test_remote_appointments.py` asserts the event payload exactly: leave the events unchanged.
- Any new admin test path must be listed in the admin `pytest.ini` testpaths; new Spanish strings need `compilemessages -l es`. Portal suite runs serially (no xdist); the 11 local WeasyPrint PDF failures in `invoices/tests` are known. Admin suite env: the CI workflow env (`SECRET_KEY=ci-only-not-a-secret`, `DEBUG=False`, `SECURE_SSL_REDIRECT=False`, `ALLOWED_HOSTS=localhost,127.0.0.1,testserver`, sqlite `DATABASE_URL`, the test FIELD/BLIND keys from `.github/workflows/ci.yml`, `ALLOW_FAKE_VERIFICATION=True`), run serially.
- Tests with times: pass a fixed `now` to every clock-dependent call, never mix a fixed time with the real clock (the 12.5 holds test broke on 2026-12-04 that way).
- Sandbox: heredocs fail (write files instead); use `uv run --no-cache`; the sibling repos need the sandbox off.

## Verification

**Commands:**
- Core suite, admin suite, portal suite: all pass; `makemigrations --check` clean in both apps.
- Core: 2444 passed, 4 skipped (PostgreSQL only). Admin: 2532 passed, 13 skipped. Portal: 5929 passed, 17 skipped, 11 failed (the known local WeasyPrint PDF tests). `makemigrations --check` clean in both apps. (2026-12-04, run by the main session after the patch.)

## Review Triage Log

### Pass 1 (quick lens, opus, 2026-12-04): high 0, medium 0, low 2

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `doctor_view` lists confirmed and cancelled rows while `COUNTED` includes requested: once 12.6 writes requested rows the doctor would see "1 call left" with no row listed | low | defer to 12.6 | Not reachable in 12.4 (`record` writes only confirmed). The 12.6 plan already shows `REQUESTED` rows as "Waiting for confirmation". |
| 2 | `test_the_flag_stays_when_an_earlier_call_is_cancelled` cancels with a raw `.update()` instead of `service.cancel` | low | patch | Fixed in portal a0febed: cancels through `service.cancel`; asserts the later call keeps `over_allowance` and `used` drops 2 → 1. |

Suspicions the reviewer checked and found false: counting rule, flag under the work-order lock and never refusing, null allowance, `doctor_view` with no rows (stage window still first), the optional core field in both directions (`extra='ignore'`, `item.get`), no patient data to admin, Spanish plurals (`nplurals=3`), the migration, and the test clock.

Commits: core 145c4ce (local tag v0.57.0), admin c0c3144, portal 6e0db54 + a0febed.

## Staging

- Merged 2026-12-04: core #25 (5f1c070, auto-tag v0.57.0), admin #76 (fffb38d), portal #194 (505ab1e); both apps re-vendored from the tag. Master merged into the admin branch first (13.11, #74); admin suite after that 2564 passed. Master CI and the staging deploys (dev, dev-ae, admindev) green.
- Check (script run by the user, rolled back, nothing kept or sent): on dev case f006d45a (assigned, 4 calls of 25 min) five staff calls gave left 3 → 2 → 1 (last_call) → 0 → 0, the block read "3 calls left" … "No calls left", can_book false at 0, only the fifth call `over_allowance`, and the staff read item marks only that one. ALL PASS.
- dev-ae had no live case in the window with an allowance and an assignee: not checked there (same code).
- The admindev badge itself is covered by the admin tests; a by-eye look is optional.
