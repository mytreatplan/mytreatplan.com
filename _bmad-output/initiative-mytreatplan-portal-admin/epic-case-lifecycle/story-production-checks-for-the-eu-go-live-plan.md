---
title: 'Production checks for the EU go-live (epic-case-lifecycle)'
type: 'chore'
ticket: '11'
created: '2026-11-30'
status: 'built'
baseline_revision: '23eb92b3ee9b8990b4564c58f8e79357b3673fba'
route: 'oneshot'
route_source: 'auto'
risk: 'low'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** epic-eu-golive's Done when 3 has no production checks for epic-case-lifecycle: stage moves and the patient file, records upload and their 7-day deletion, patient deletion after 48 h, approval and STL, assignment and the case messages (email, SMS fallback, delivery status).

**Approach:** Add a sub-list "epic-case-lifecycle (entry 11)" under Done when 3 of `epic-eu-golive/epic-eu-golive.md`, after epic-regions', in the same form (header, Before, lettered checks from 3am, After), one runnable check per epic-case-lifecycle Done when item (DW1–DW5), on production portal-eu and admin. Add one Decision line to epic-eu-golive's Notes and one Notes line to epic-case-lifecycle. Docs only.

**Decisions (user, 2026-11-30):**
- 1a: a "PRODUCTION CHECK" patient of the test doctor of 3k; manual work orders from a portal-eu shell; staff actions as signed calls from the admin shell (no staff screens yet); the patient-deletion check is the clean-up, before 3x's erasure.
- 2a: a real ~1 GB archive uploaded in a browser with a Wi-Fi cut mid-upload.
- 3a: one email forced to fail in a portal-eu shell; a real SMS to the test doctor's mobile, `delivered` through Twilio's callback (10.13).
- 4a: the 24 h, 7-day and 48 h waits moved back in a shell; each job started with `systemctl start`.
- 5 yes: one docs commit on master with this plan inside, pushed directly, no PR.

</frozen-after-approval>

## Code Map

- `epic-eu-golive/epic-eu-golive.md`: Done when 3 sub-lists per epic; epic-regions' (entry 8) is the last, checks up to 3al, then its After line; Notes' last Decision line at the end. Next label 3am. 3x holds the test doctor's erasure and must also wait for these checks.
- `epic-case-lifecycle/epic-case-lifecycle.md`: Done when 1–5 (DW1 patient list/file: 10.4, 10.1; DW2 records upload: 10.5, 10.6; DW3 deletions: 10.7, 10.6; DW4 approval and STL: 10.8, 10.9; DW5 messages: 10.2, 10.3, 10.10, 10.13).
- Facts for the checks, from the plans' `## Staging` sections (read, not changed): the admin site has no staff screens for these yet, so staff actions are signed calls from the admin shell (`mytp_core.interface.signed_post` to portal-eu's `/api/v1/remote/work-orders` and `/remote/patients`, scope `sub`/`role`/`regions`); manual work orders by `patients.service.create_manual_work_order` + `move_work_order(..., 'pending_assignment', SYSTEM_ACTOR)`; jobs `deleterecords` (hourly :50), `deletepatients` (hourly :40, refuses without `ARCHIVE_*`), `confirmassignments` (every 15 min from :05), `sweepstorage` (:20); time travel on `CaseRecords.marked_at`, `PatientDeletion` mark time, `WorkOrder.proposed_at`; the email failure forced in a shell by patching `notifications.service.EmailMessage`; 10.13's route `/notifications/twilio/status/<uuid>/` and `TWILIO_AUTH_TOKEN`; mytp-core ≥ 0.40.0 on both sites.
- Model plan: `epic-regions/story-production-checks-for-the-eu-go-live-plan.md` (entry 8).

## Implementation Notes

- Oneshot: docs only (~15 lines in two epic files).
- `epic-eu-golive/epic-eu-golive.md`: sub-list "epic-case-lifecycle (entry 11)" after epic-regions' (header, Before, 3am–3as, After); 3x's erasure and epic-admin-interface's After line now also wait for 3am–3as; one Decision line in Notes. `epic-case-lifecycle/epic-case-lifecycle.md`: one Notes line.
- Order of the checks follows the work order's life: assignment (3am), file (3an), records (3ao), messages and SMS (3ap), STL and approval (3aq), records deletion (3ar), patient deletion (3as, the clean-up). 3aq also checks the deletion mark is refused while the case is live.
- Route paths taken from the code: `/api/v1/remote/work-orders`, `/remote/patients`, `/remote/case-stl` (`start_upload` with size and content type).

## Review Triage Log

Quick lens (Opus), 12 findings: 7 medium patched, 5 low patched, 0 rejected.

- medium, patched: move order could not work (`request_records` only from Assigned; `start_development` only from Pending appointment): `request_appointment` moved from 3am to 3ap after `prescription_done` (checked in mytp_core/moves.py).
- medium, patched: the forced email failure could not write a second email row for the same version (unique constraint): the fallback now runs on a real new version (`request_changes`, then `send_for_review` through `apply_move` in a shell, as 10.3's dev check).
- medium, patched: `CaseRecords` has no `state`: 3ao reads it from the signed `/remote/case-records` read.
- medium, patched: 3ar named no route: `/api/v1/remote/case-records` (GET, POST `uploaded_to_maker`), also in the header.
- medium, patched: "another role gets 403" (the Clinical Manager is allowed): the test Financial Manager.
- medium, patched: a manual work order has no order or invoice: 3as checks the `PatientDeletion` row keeps the code.
- medium, patched: the 409 replay needs a new idempotency key (the same key replays the 200).
- low, patched: the pending appointment email had no check: now in 3ap.
- low, patched: Before named two of the five Twilio settings: all five.
- low, patched: the nginx location had no command: `nginx -T | grep -c`.
- low, patched: the 403 curl raises a Sentry warning: stated as expected, resolved in After.
- low, patched: the `stl_download` row is a `RemoteAccess` row: a query given.
