---
title: 'Recorded appointment on the case page'
type: 'feature'
ticket: '1'
created: '2026-12-03'
status: 'done'
baseline_revision: 'f882a9c68a54575f64bcb66785e17c262b2adc7b'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/epic-appointments.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/coordination.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Specialists arrange calls with doctors by WhatsApp or email. Today nothing records those calls, and the doctor can't see them on the case.

**Approach:** Tracer for epic 12, crossing core, region and admin.
- The region gets an `Appointment` model.
- mytp-core (0.54.0) adds an `appointment` resource with a read and a staff `record` write, keyed on the work order, plus `appointment.recorded` events without patient data.
- The admin site keeps its own copy, `AppointmentEntry`, for the later calendars.
- The work-order file gains an Appointments card that lists the case's appointments, read from the region, and records new ones.
- The doctor's patient file shows them in the appointments slot, in the doctor's time zone, only from Assigned through Approved.

## Boundaries & Constraints

**Always:**
- **Who records:** Sysadmin and Clinical Manager on every case, the Clinical User on assigned cases only. Everyone else gets 403 before any region call.
- **Stages:** recording is allowed from `assigned` through `approved` (core `REASSIGN_STAGES | {APPROVED}`), the same window in which the doctor sees the block. Any other stage gets 409 `refused` with a message.
- **The appointment** stores:
  - the work order;
  - the specialist (admin UUID);
  - start and end in UTC;
  - the specialist's zone (from the admin directory) and the doctor's zone (from `Profile.time_zone`, else the site zone), both taken when it is recorded;
  - the meeting link (https only, at most 500 characters, optional);
  - origin `recorded` and state `confirmed`;
  - who recorded it and when;
  - its own version.
- **Length:** staff choose it, from 15 to 60 minutes on 5-minute steps. The cap is 60 when the doctor's current tier is Premium, otherwise 30. This is a temporary seam that 12.3 replaces with the allowance recorded at payment; mark it so in the code.
- **Events:** `appointment.recorded` carries appointment id, work-order id, specialist, start, end, state, origin and version. Never the link, the patient or any names (AD-23). It is written to the outbox in the same transaction as the write.
- **Doctor view:** upcoming appointments (soonest first) with the date, time, length and link, then past ones (latest first) without the link. The specialist is never named (decision 7b). Nothing is shown outside the stage window.
- **Admin audit:** UUIDs, the outcome and the change code only. Never the link.

**Never:**
- Doctor booking, holds, reschedule, cancel or messages: those are 12.2 and 12.5–12.7.
- Calls left.
- Changing the `request_appointment` move, the `pending_appointment` stage, `work_order.*` events or `WorkloadEntry`.
- An appointment resync command. It is deferred, and the copy is only read from 12.8 on.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Record | assigned CU, `assigned` case, Mon 10:00 Madrid, 30 min, https link | appointment `confirmed`; the card lists it; the doctor sees it in their zone with the link; the admin gets the event and an `AppointmentEntry` | — |
| Premium long call | doctor on Premium, 60 min | recorded | — |
| Over the cap | non-Premium, 45 min | nothing recorded | 409 + message |
| Bad link | `http://…` or `javascript:` | nothing recorded | form error; region 400/409 |
| Stage | case in `pending_assignment` or `closed` | nothing recorded; the doctor sees no block | 409 + message |
| Roles | other CU / Commercial Manager | — | 403 before any call |
| Retry | same idempotency key twice | one appointment | stored answer |
| Past call | start in the past | recorded; listed under past calls without the link | — |
| Doctor zone | Profile zone `Asia/Dubai` on the EU site | times shown in Dubai time | blank zone → site zone |
| Event | the outbox payload | no link, no patient code, no names | — |

## Decisions

- Decision (user, 2026-12-03, 1a): the appointment's specialist is always the case's assigned specialist (`assignee_uuid` when recorded), whoever records it. A case with no assignee is refused with 409 and a message.
- Decision (user, 2026-12-03, 2a): staff may record a call in the past or the future. A past call goes straight to the past list and will count toward the calls used once 12.4 exists.
- Decision (2026-12-03): mytp-core 0.54.0, reserved in `coordination.md`.
- Delegation (user, 2026-12-03, 3): full delegation, as for 11.14. That covers:
  - pushing and opening PRs (core, then admin, then portal);
  - the `coordination.md` pre-merge checks;
  - merging when green;
  - the core tag and re-vendoring;
  - the staging checks and the completion commit.
  It is built after 11.15.

</frozen-after-approval>

## Code Map

- **Core (`../mytp-core`; fetch first; branch from master after v0.52.0):**
  - `access.py`: copy the `CASE_FILE` block (~:208, rules ~:351-361) as `APPOINTMENT`. ALL for Sysadmin and Clinical Manager, ASSIGNED for the Clinical User.
  - `contracts/remote.py`: add `AppointmentChanges` (a `record` with start, minutes, link), `AppointmentData` (the list, plus `appointment_id` in a write answer) and an `HttpsUrl` type that 11.4 can reuse. Register them in `RESOURCE_WRITERS` (~:1020) and `RESOURCE_READERS` (~:631), with JSON schemas.
  - New `contracts/appointments.py`: the `appointment.recorded` payload, registered in `contracts/payloads.py` (as `contracts/work_orders.py`).
  - Version 0.54.0, reserved in `coordination.md`. Bump the version in pyproject, `__init__` and the README, and in both apps' `test_vendored_core.py` and the admin's `layout/tests/test_deploy.py`.
- **Portal:**
  - New app `appointments`: model, service and the slot context.
    - Write path: `record` → `Refused` / `InvalidChange` → `integration/outbox.py:137 record(...)` inside the atomic block.
    - Adapter `integration/appointments.py`, modelled on `integration/case_files.py`. `load` = the work order, `assignee` = `assignee_uuid`. The version is fixed at 1 with the idempotency key, as in `integration/patient_work_orders.py:41,108-109`. The answer carries `appointment_id`.
    - View and route as `integration/views.py:347-382` and `integration/urls.py`.
  - Slot: `slots.register(slots.APPOINTMENTS, ...)` from `appointments/apps.py ready()` (pattern: `case_files/apps.py`). Context `(request, patient)` → `patients.service.current_work_order` (:476). The template renders nothing outside the window.
  - Time zone: factor `accounts/profile.py:308 notice_time`'s fallback into a helper (doctor zone, else `settings.TIME_ZONE`). The specialist's zone comes from `integration/models.py:195 AdminDirectoryEntry.time_zone`.
  - Temporary cap: `subscriptions/service.py:550 effective(doctor).tier == PREMIUM` (:265).
- **Admin:**
  - `work_orders/views.py`: `detail` :246 gets an Appointments card (remote read). Model the views on the 11.14 card (from :581), with `_entry` :121 for scope, an `_audit_appointment` modelled on `_audit_case_file`, and the form built with `calendars/forms.py:73 NaiveDateTimeField`. The wall clock is in the recording user's zone.
  - New URLs in `work_orders/urls.py`, the POST names in `audit/registry.py AUDITED_VIEWS`, and the template `_appointments_card.html`.
  - Events: an `appointment.*` applier in `interface/events.py:210 appliers()`, modelled on `work_orders/events.py` (dedup, version, region check), upserting `calendars.models.AppointmentEntry` (uid, region, work_order_uid, specialist_uuid, start, end, state, origin, version, updated_at), with a migration. Add the test paths if needed.
- **Don't change:** `stages`/`moves`, `Message` uniqueness, `free_slots`, `sample_availability`.

## Tasks & Acceptance

**Execution:**
- [ ] Core: resource, contracts, `HttpsUrl`, event payload, tests, 0.54.0. Merge, wait for the tag, re-vendor both apps.
- [ ] Portal `appointments`: model, migration, service, adapter, route, slot, template (EN/ES strings), zone helper, tests for every matrix row.
- [ ] Admin: card, form, views, audit, applier, `AppointmentEntry`, tests (roles, 403 before call, audit has no link, event applied once, stale version ignored).

**Acceptance Criteria:**
- Given a Clinical User assigned to a dev case in `assigned`, when they record a 30-minute appointment with an https link on admindev, then the doctor sees it on dev in their own zone with the link, and admindev has its `AppointmentEntry`.
- Given the same case moved to `pending_assignment` or another stage outside the window, then the doctor's patient file shows no appointments block.

## Design Notes

- The record is the work order (scope and assignee checks for free), and `expected_version` is fixed at 1 with the idempotency key, as in 11.8. A work order's version moves with stage changes, so a create needs no version race.
- The link never leaves the region except to staff through the remote read: never in events, the admin copy or the audit.

## Implementation Notes

- Repos and branches: `feat/12-1-recorded-appointment` in this repo (baseline f882a9c6), `../mytp-core` (baseline 21cad885, core master is 0.53.0 from 11.15) and `../mytp-admin` (baseline 849e1fdf). Commit in each repo on that branch; do not push. For the vendored wheel, tag core locally `v0.54.0` and run `MYTP_CORE_REPO=<abs path to ../mytp-core> bash scripts/vendor-mytp-core.sh v0.54.0` in both apps (local tag only).
- The 11.14/11.15 `case_file` resource (core `contracts/remote.py`, portal `case_files/` + `integration/case_files.py`, admin `work_orders/views.py` case-file cards) is the closest model for the resource, the adapter and the admin card.
- Any new admin test path must be listed in the admin `pytest.ini` testpaths; new Spanish strings need `compilemessages -l es` before the portal suite. Portal suite runs serially (no xdist). Admin suite env: see `docs`/CI workflow env (`SECRET_KEY`, `DEBUG=False`, `SECURE_SSL_REDIRECT=False`, `ALLOWED_HOSTS=localhost,127.0.0.1,testserver`, a sqlite `DATABASE_URL`, the test FIELD/BLIND keys from the CI workflow, `ALLOW_FAKE_VERIFICATION=True`).
- Sandbox: heredocs fail (write files instead); use `uv run --no-cache`.

## Verification

**Commands:**
- core, portal and admin suites: all pass. `makemigrations --check` is clean in both apps.

**Manual checks:**
- On staging, the acceptance criteria above. In addition, the outbox payload has no link and no patient data.

## Review Triage Log

Quick lens (Opus), 2026-12-04.

| # | Finding | Verdict | Route | Evidence |
|---|---|---|---|---|
| 1 | An `HTTPS://` link passes `HttpsUrl` (urlsplit lowercases the scheme) but the doctor view's `startswith('https://')` drops it | medium | patch | `appointments/service.py:139` is case-sensitive; the form and the contract both accept upper case. Check made case-insensitive, with a test. |
| 2 | An empty `data-slot="appointments"` wrapper renders outside the window | low | reject | The wrapper is the shared slot pattern (`case_actions` is the same); it holds no text and no height, so the doctor sees no block. Suppressing it means changing `patients.slots` for every slot. |
| 3 | No cap on appointments: past 200 the admin read fails `MAX_APPOINTMENTS` | low | reject | Needs 200 calls on one case; the fix adds a refusal branch and a message. |
| 4 | A form error on the admin card redirects with a flash, losing what was typed | low | reject | The error is shown (flash) and nothing is recorded; re-rendering a bound form changes the redirect flow of the card views. |

Verification (2026-12-04, after the patch): core 2384 passed, 4 skipped; admin 2382 passed, 12 skipped; portal 5814 passed, 17 skipped, plus the 11 known local WeasyPrint PDF failures in `invoices/tests`. Commits: core 121e9fb (merged #22, tag v0.54.0), admin 728b49e, portal 653d81a + d264217.

## Staging

- Merged on 2026-12-03/04:
  - core #22 → 8769060 (tag v0.54.0);
  - admin #70 → b9a4734;
  - portal #190 → da0da3d.
  CI was green on each. Deployed to dev, dev-ae and admindev.
- Checks on 2026-12-04, run from admindev with a temporary Clinical Manager and Clinical User (rolled back) on work order 3abe4788 (approved), Mon 2026-12-07 10:00 Madrid, 30 minutes, an https test link:
  1. The Appointments card shows the record form; the call was recorded (region answered "applied, version 1"); a retry with the same key answered the same version and recorded nothing new; the card lists it with the link.
  2. A 45-minute call was refused by the region; an `http://` link was refused on admin and never sent.
  3. An unassigned Clinical User got 403.
  4. The admin audit held 3 rows, with no link.
- On dev:
  1. One row: confirmed, recorded, 30 minutes, start 09:00 UTC, specialist = the case's assignee, both zones Europe/Madrid.
  2. The `appointment.recorded` payload holds ids, specialist, times, state, origin and version only: no link and no patient code.
  3. The doctor's file shows the block with the link at 10:00 in the doctor's zone, and hides it at `pending_assignment`. The test patient has 8 cases, none live, so the file shows the newest; this check made 3abe4788 the newest inside a rolled-back transaction.
- On admindev, 90 s later: one `AppointmentEntry` for the case, confirmed, recorded, version 1, start 09:00 UTC, with no link field.
