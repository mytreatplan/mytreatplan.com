---
title: 'Change and cancel an appointment'
type: 'feature'
ticket: '2'
created: '2026-12-03'
status: 'built'
baseline_revision: 'c5a997f2d2cbcef8f88a97fad6b484fbf24e91e8'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-recorded-appointment-on-the-case-page-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/coordination.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** After 12.1, staff can record a call but can't fix its link, move it or cancel it, and the doctor isn't told about any of it.

**Approach:**
- mytp-core (0.55.0) adds `change` (new start and/or length, and/or link) and `cancel` to the `appointment` write. Each change is made against the appointment's own version, and is written as `appointment.changed` / `appointment.cancelled` events, which the admin applies to `AppointmentEntry`.
- The admin Appointments card gains Edit and Cancel on each row (Cancel asks for confirmation).
- The region sends the doctor a message for each new (12.1's record), moved or cancelled appointment, keyed on (appointment, version, channel), so that a retry never sends twice.

## Boundaries & Constraints

**Always:**
- **Roles** are those of 12.1's record: Sysadmin and Clinical Manager on every case, the assigned Clinical User on their own cases, 403 before any region call otherwise.
- **The change rules** of 12.1 hold:
  - https link;
  - length 15–60 in 5-minute steps, with the temporary cap of 60 on Premium and 30 otherwise;
  - the stage window from `assigned` through `approved`.
- A cancelled appointment can't be changed again. A second cancel changes nothing.
- **Messages** are new kinds on `notifications.Message` (`appointment_new`, `appointment_moved`, `appointment_updated`, `appointment_cancelled`). They are keyed by new columns `appointment_id` + `appointment_version`, with a partial unique on (appointment_id, appointment_version, channel). The xor check is widened so a message has exactly one key.
  - They are written in the write's transaction and sent on commit with the existing `send_message` task.
  - The doctor's language comes from `pdf.language_of`. Times are shown in the appointment's stored doctor zone.
  - AD-23: the content is the patient code, the date, time and length, and the patient-file link. Never names, never the specialist (decision 7b).
- **Past appointments:** a cancel of a past appointment (a correction) sends no message, and no past appointment can be moved.

**Never:**
- Changing how messages for the existing case kinds and order messages are keyed or sent.
- Doctor-side changes, holds or calls left.
- Free-text reasons sent to the doctor.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Record (12.1) | staff record a future call | `appointment_new` to the doctor by email and SMS | — |
| Move | new start, same version | version +1, event `changed`, `appointment_moved` sent once | — |
| Link only | new https link | version +1, event `changed`; `appointment_updated` ("details changed") sent by email and SMS | — |
| Cancel | upcoming appointment | state `cancelled`, event, `appointment_cancelled` sent; the doctor sees it marked cancelled | — |
| Stale | an old version | nothing changes | 409 `stale_version`; the card says to reload |
| Retry | same idempotency key | one change, one message | stored answer |
| Past | cancel a past call | cancelled, no message | — |
| Past move | move a past call | — | 409 + message |
| Cancelled | change a cancelled one | — | 409 + message |
| Content | any message | code, time in the doctor's zone, patient-file link; no names, no specialist, no meeting link | — |

## Decisions

- Decision (user, 2026-12-03, 1a): appointment messages go by email and by SMS every time, with both rows written up front. The existing case kinds keep the SMS-only-on-failed-email fallback.
- Decision (user, 2026-12-03, 2a): a change of the link only sends `appointment_updated`, a short "your appointment details changed" message pointing to the patient file.
- Decision (user, 2026-12-03, 3a): messages never contain the meeting link, only the patient-file link. The current link lives on the patient file.
- Decision (2026-12-03): mytp-core 0.55.0, reserved in `coordination.md`.
- Delegation (user, 2026-12-03, 4): full delegation, as for 12.1. It is built after 12.1.

</frozen-after-approval>

## Code Map

- **Core (fetch first; branch from master after the 12.1 release):**
  - `contracts/remote.py`: `AppointmentChanges` gains `change` and `cancel`, still a closed model with exactly one change. The model for a closed named change is the sale-order refund change.
  - `contracts/appointments.py`: add the `appointment.changed` and `appointment.cancelled` payloads (no link, no patient data).
  - Version 0.55.0: reserve it in `coordination.md` at approval.
- **Portal:**
  - `appointments` service (12.1): `change` and `cancel` with the appointment's own lock and version.
  - `integration/appointments.py`: dispatch `change` and `cancel`. The record is still the work order for scope, and the version checked is the appointment's: the change carries `appointment_id` and `expected_version`. Model on `integration/sale_orders.py` `cancel_with_refund` (:232) and its `StaleVersion` mapping (:266-269).
  - `notifications/models.py`: the new kinds, the columns, the partial unique, and the xor check widened. The migration follows `0006`'s pattern plus the columns and constraints.
  - `notifications/service.py`:
    - add `appointment_message(appointment, kind)`, modelled on `case_message` (:45-63);
    - `render`/`render_sms` (:91-121) and `_send_email`/`_send_sms` (:137-158) need a branch for appointment rows (appointment → work order → patient);
    - both channels are written up front for appointment kinds (no fallback).
  - Templates: `notifications/templates/notifications/email/appointment_*.txt` plus `_subject.txt` and `sms/appointment_*.txt`, modelled on `case_pending_appointment`, with ES strings in `locale`. Time formatting is modelled on `invoices/pdf.py:166-176`.
  - Slot template: cancelled appointments are shown struck through, without the link.
- **Admin:**
  - The 12.1 card gains Edit (a form with start, length and link) and Cancel per row. Model them on `_case_files_list.html:19-21` (hx-post, hx-confirm, hx-target) and on `work_orders/views.py` `_files_guard` (:693), `_card_response` (:705) and `_audit_*`.
  - Send the appointment's version from the read, with no retry on stale: show "changed meanwhile, reload".
  - `AUDITED_VIEWS` gets the new POST names.
  - The applier updates `AppointmentEntry` for `changed`/`cancelled` (version check, stale ignored).
- **Don't change:** `case_message`, `_queue_sms` for case kinds, `receivers.py`, the order messages, or `send_message`'s signature.

## Tasks & Acceptance

**Execution:**
- [ ] Core: changes, payloads and tests; 0.55.0; tag, then re-vendor.
- [ ] Portal: service, adapter, the notifications model and migration, service branches, templates EN/ES, the slot's cancelled display, and tests for every matrix row (including "one message per version and channel" and the content check).
- [ ] Admin: Edit and Cancel, views, audit, the applier for the new events, tests.

**Acceptance Criteria:**
- Given a recorded upcoming dev appointment, when a Clinical Manager moves it and then cancels it on admindev, then the doctor receives one message for each, the patient file shows the new time and then the cancellation, and admindev's `AppointmentEntry` ends `cancelled`.

## Design Notes

- **Keys:** a message is keyed on (appointment, appointment version, channel), mirroring the per-work-order-version key, so the same machinery deduplicates retries and the Twilio callbacks keep working.
- **Versions:** the work order stays the record for the access checks (scope and assignee), but the version raced is the appointment's. A stage move must not make a link edit stale.

## Implementation Notes

- Repos and branches: `feat/12-2-change-cancel-appointment` in this repo (baseline c5a997f2), `../mytp-core` (baseline 87690602, core master is 0.54.0 from 12.1) and `../mytp-admin` (baseline eda435cf). Commit in each repo on that branch; do not push. For the vendored wheel, tag core locally `v0.55.0` (delete any stale local one first) and run `MYTP_CORE_REPO=<abs path to ../mytp-core> bash scripts/vendor-mytp-core.sh v0.55.0` in both apps (local tag only); reinstall the wheel into `../.venv` for the portal suite.
- 12.1 is merged: the `appointments` app, `integration/appointments.py`, core `contracts/appointments.py` and the admin card/`calendars/events.py` applier are the code to extend. 12.1's record must now also queue `appointment_new` (matrix row 1).
- Any new admin test path must be listed in the admin `pytest.ini` testpaths; new Spanish strings need `compilemessages -l es` before the portal suite. Portal suite runs serially (no xdist); the 11 local WeasyPrint PDF failures in `invoices/tests` are known. Admin suite venv: `/private/tmp/claude-501/admin-venv` with the CI workflow env.
- Sandbox: heredocs fail (write files instead); use `uv run --no-cache`; the sibling repos need the sandbox off.

## Verification

**Commands:**
- core, portal and admin suites pass; `makemigrations --check` is clean.

**Manual checks:**
- On staging: the acceptance criterion, plus each message's text reviewed for names and the specialist.

## Review Triage Log

Quick lens (Opus), 2026-12-04.

| # | Finding | Verdict | Route | Evidence |
|---|---|---|---|---|
| 1 | An appointment message renders the live appointment, not its keyed version (a `new` delivered after a cancel shows a cancelled call; a v2 move after v3 shows v3) | medium | patch | `notifications/service.py` loads the current `Appointment` with no version check; the order emails end such rows `not_due`. Now a version mismatch ends the row `not_due`. |
| 2 | A call can be moved to a start already in the past (the check is on the new end) | medium | patch | `appointments/service.py change()` tested `new_end <= now`; now `new_start <= now` when the start changes. |
| 3 | A minutes-only change can shorten a running call so it has ended, and messages the doctor | low | patch | The end check ran only when the start changed; a direct correction. |
| 4 | Cancel's confirm text says the doctor will be told, also for a past call (no message) | low | patch | `_appointments_card.html` offers Cancel on past live rows; text split by `upcoming`. |
| 5 | Cancel form has no `hx-target`; a 403 is swallowed silently | low | reject | Cancel is shown only to roles that may write; a 403 needs a forged post. Success and region errors redirect. |
| 6 | The cancelled SMS has no zone after the time | low | patch | Every other appointment text shows `({{ zone }})`. |
| 7 | ES "Cancelled" on a call reuses the stage msgid ("Cancelado") | low | patch | A call is feminine ("cita"); translated with a context. |
| 8 | Core README/docstring say only a move of a past appointment is refused; the region refuses any change | low | patch | Docs aligned with the behaviour (any change of a past appointment refused; cancel allowed). |
| 9 | `AppointmentCancelled` does not require `state == 'cancelled'` | low | reject | The region always sends `cancelled` (tested); constraining the payload adds a model branch for a case the only writer never produces. |

Verification (2026-12-04, after the patches): core CI green (merged #23, tag v0.55.0); admin 2431 passed, 12 skipped; portal 5853 passed, 17 skipped, plus the 11 known local WeasyPrint PDF failures in `invoices/tests`. Commits: core c57c37e + 34ff867, admin 4317705 + ca6a293, portal b5f202f + f362a1c.
