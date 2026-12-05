---
title: 'The specialist confirms or declines'
type: 'feature'
ticket: '7'
created: '2026-12-04'
status: 'done'
baseline_revision: 'c280a03'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/epic-appointments.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-change-and-cancel-an-appointment-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-slot-holds-and-the-availability-lookup-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-the-doctor-books-an-appointment-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** After 12.6, a doctor's request stays `requested` with a firm hold. Nobody can confirm it or turn it down, and nothing frees the slot if the specialist never answers.

**Approach:** Confirm and Decline are added to the admin work-order file for a requested appointment. They are new `confirm` and `decline` writes on core's `appointment` resource, mirroring 12.2's cancel end to end: admin view, core write, portal service, `appointment.confirmed` / `appointment.declined` event, admin copy, hold, and the doctor's email and SMS. An admin job runs every 15 minutes and declines each request that 24 working hours from now would reach its start. It writes as a configured actor, and the region tells the doctor. Core release **0.60.0**.

## Boundaries & Constraints

**Always:**
- Working time means the specialist's own 11.2 calendar. Each working day counts 24 hours in their zone, and a day with no working interval, or one wholly covered by absences, is skipped (12.5 decision 1a; this settles entry 7's `unknown`). Expiry: decline when `holds.add_working_time(specialist, now, 24) >= start`. No new helper.
- Only a `requested` appointment can be confirmed or declined. Confirming one whose start has passed is refused. The job still declines it.
- Who may act: the same rule as record/change/cancel. Sysadmin and Clinical Manager on any case; Clinical User on assigned cases only (decision 2a).
- Both writes refuse outside Assigned through Approved, like cancel. The job leaves such cases alone.
- Decline releases the hold before the write, with the undo used by cancel; `holds.sync` releases it again on the event. Confirm leaves the hold firm.
- The job reads the admin copy (`AppointmentEntry`, state `requested`, future or just-past start). It writes with the copy's version, treats `stale_version` as skipped (the specialist acted first), and logs ids only. With no actor configured it reports "off" and does nothing, as `propose_pending` does.
- Doctor messages: new kinds `appointment_confirmed` and `appointment_declined` through 12.2's `appointment_message`, sent only for an upcoming call. They carry no specialist, no names and no free text (AD-23, 12.2 Never). The confirmed message includes nothing beyond the 12.2 fields; the link is on the patient file.
- The patient file: a confirmed row becomes a normal row with the link; a declined row shows "Declined" like a cancelled one and no longer counts (12.4's `COUNTED`).
- Settle entry 7's `unknown` in `tickets.toml`, pointing at 12.5 decision 1a.

**Never:**
- A list of all requests, or calendars (12.8, 12.9). The Inbox alert from 12.6 links to the file, where the buttons are.
- Free-text decline reasons.
- The doctor cancelling their own request.

**Decisions (user, 2026-12-04):**
- Decline texts (1a): declined by staff: "Your specialist cannot make this time. Please book another."; declined automatically: "Your request was not confirmed in time. Please book another." Both link to the patient file. Two message kinds, `appointment_declined` and `appointment_expired`, or one kind with the `automatic` flag (the implementer's choice; both texts are fixed).
- Who acts (2a): the same rule as record/change/cancel: the assigned Clinical User, any Clinical Manager, Sysadmin. `access.py` rules unchanged.
- Job actor (3a): the "Proposals made as" user (`CalendarSettings.proposer`). No new setting.
- No working week (4a): a specialist with no working interval at all falls back to 24 calendar hours for the expiry.
- mytp-core **0.60.0** (reserved in `coordination.md`).
- Delegation (user, 2026-12-04): full, for 12.4, 12.6 and 12.7. Push, PR, merge when green after the branch checks of `coordination.md` §3, staging checks on dev, completion commit. Built in order 12.4 → 12.6 → 12.7; the session is cleared after 12.6.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Confirm | requested, upcoming | confirmed, link shown, doctor message, hold stays firm | — |
| Decline | requested | declined, hold released, doctor message, call freed, slot offered again | — |
| Confirm twice / stale | already confirmed, or the version moved | refused with a reload warning, no retry | — |
| Confirm a past request | start has passed | refused | — |
| Not requested | confirmed or recorded row | no buttons; a write is refused | — |
| Clinical User, not assigned | another specialist's case | 403, audited | — |
| Job, inside the window | Fri 10:00, start Mon 09:00, Mon–Fri week | declined (24 working hours reach Mon 10:00) | — |
| Job, outside the window | Fri 10:00, start Tue 12:00 | left alone | — |
| Job vs confirm race | confirmed just before the job writes | `stale_version` → skipped | — |
| Job, no actor | proposer unset | "off", no writes | — |
| No working week | specialist with no working interval | expiry falls back to 24 calendar hours before the start | — |
| Case left the window | stage delivered | job skips; buttons hidden | — |

</frozen-after-approval>

## Code Map

- **Core (0.60.0)**
  - `contracts/remote.py:1038`: add `AppointmentConfirm` and `AppointmentDecline` (id, `expected_version`, and on decline `automatic: bool = False`) next to `AppointmentCancel`. Extend the exactly-one validator of `AppointmentChanges` (:1047-1056) and the writers map (:1213).
  - `access.py:218` `_APPOINTMENT_WRITABLE` gains `confirm` and `decline`. Its rules (:372-381) change only for Q2b.
  - `contracts/appointments.py`: `appointment.confirmed` and `appointment.declined` reader/writer models, added to `APPOINTMENT_READERS`.
  - Schemas, the version bump (pyproject, `__init__`, README) and tests.
- **Portal**
  - `appointments/service.py`: `confirm` and `decline`, modelled on `cancel` (:226) and using `_lock` (:159). Each enforces the requested-only guard, bumps the version, emits its event and sends its message.
  - `doctor_view` and `_entry` handle the confirmed and declined states.
  - `integration/appointments.py`: `WRITE_NAMES` (:47) and the branches in `update` (:99).
  - `notifications/models.py:29-48`: the new kinds, with a choices-only migration 0008. Templates go in `notifications/templates/notifications/{email,sms}/appointment_<kind>*.txt`, with the Spanish strings.
- **Admin**
  - `work_orders/views.py`: `appointments_confirm` and `appointments_decline` through `_appointment_change` (:1087). Generalise its hard-coded change/cancel success text and hold step.
  - `_appointments_card` (:905) gets `confirm_form`/`decline_form`, shown only on requested rows. Fix `live = state != 'cancelled'` so that a declined row is not live.
  - Add the forms (next to `forms.py:206`), `urls.py`, `audit/registry.py` `AUDITED_VIEWS` and the template buttons.
  - `calendars/events.py`: `apply_confirmed` and `apply_declined` through `_store`, registered in `interface/events.py:223-234`.
  - Job:
    - `work_orders/management/commands/decline_expired_requests.py`, following `propose_pending`.
    - Add `declinerequests | decline_expired_requests | *-*-* *:00/15:00 UTC` to `deploy/jobs.conf`.
    - Update `layout/tests/test_deploy.py:88-99`.
  - Re-vendor core.
- **Tickets:** close entry 7's `unknown` in `tickets.toml`.

## Tasks & Acceptance

**Execution:**
- [ ] Core 0.60.0: writes, events, schemas, version.
- [ ] Portal: services, adapter, messages, file display, re-vendor.
- [ ] Admin: buttons, views, appliers, job, jobs.conf, re-vendor.
- [ ] Tests for every row in the matrix.

**Acceptance Criteria:**
- On staging, the specialist confirms one dev request and declines another, and the doctor gets both messages.
- An unconfirmed request whose 24 working hours have passed is declined by the job, and its slot is offered again.

## Verification

**Commands:**
- Core, admin and portal suites pass. `makemigrations --check` is clean in both apps.

## Implementation Notes

- Decision 1a: two message kinds, `appointment_declined` (by staff) and `appointment_expired` (automatic), picked by the core `decline` write's `automatic` flag; `appointment_confirmed` carries only the 12.2 fields. Notifications migration 0008 (choices only).
- "Just-past start" for the job: up to 7 days after the start (`work_orders/expiry.py` `JUST_PAST`).
- The job leaves a case alone when its admin copy's stage is outside the window or the proposer cannot read its region.
- Edit and Cancel stay on requested rows (since 12.6); a declined row is no longer live, so it offers nothing.

## Review Triage Log

Quick lens with a security focus (opus), 2026-12-04: 3 medium, 2 low; all patched (admin 94750e8, portal bc7cf61).

| # | Finding | Verdict |
|---|---|---|
| 1 | Medium: a Clinical User's 403 on another specialist's case was not audited (the scope check ran before the audit); inherited from 12.2's change and cancel | Patched: `_appointment_change` audits `forbidden` (ids only) and re-raises; covers change, cancel, confirm, decline |
| 2 | Medium: portal `change`/`cancel` accepted a declined appointment (misleading moved/cancelled messages, hold re-firmed) | Patched: declined is final; change refused, cancel returns the row as a second cancel does |
| 3 | Medium: a losing write's undo (`holds.restore` on `stale_version`) re-firmed a hold that the winning decline or cancel had released, blocking the slot for good | Patched: `holds.restore` does nothing when the admin copy is cancelled or declined; race tests for job vs staff and staff vs job |
| 4 | Low: a region refusal was retried every 15 minutes for 7 days with an audit row each time | Patched: refused counts as skipped, no audit row, hold put back |
| 5 | Low: an unexpected exception after the release left the hold released | Patched: restore in `finally` on every unsuccessful path |

## Staging

- Merged 2026-12-04: core #27 (f5a458d, auto-tag v0.60.0), admin #79 (4d09fed), portal #197 (2f1e831); both apps re-vendored from the tag. Master CI and the deploys (dev, dev-ae, admindev) green. Local suites: core 2460, admin 2625, portal 6004 passed (11 known WeasyPrint failures; one order-dependent public-site test, see deferred-work).
- Check (one script, run from the main session at the user's request, 2026-12-05): on dev case 059b37c0 with a temporary Mon–Fri week, the doctor booked three requests (the third with the last-call tick box). On admindev the specialist's file showed Confirm and Decline; A was confirmed (hold firm) and B declined (hold released) through the admin views; C was not due now and due an hour before its start, and the job's `decline` declined it (hold released); the command itself ran ("nothing to decline"). On dev: A confirmed / B declined / C declined with kinds `appointment_confirmed`, `appointment_declined`, `appointment_expired` (emails sent; SMS failed on the known unverified Twilio sender), only A counted (used 1 of 3), the file shows two declined rows and no request waiting, and B's slot is offered again. Cleanup: A cancelled without messages, three alerts and the temporary week removed. ALL PASS.

