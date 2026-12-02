---
title: 'Automatic pre-assignment with the 24 h confirmation'
type: 'feature'
ticket: '3'
created: '2026-12-01'
status: 'done'
baseline_revision: 'cdcacef54c39d5151e1f9789d8fd226231a4c779'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/architecture-portal-admin/architecture-portal-admin.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A paid case in Pending assignment waits until a Clinical Manager assigns it by hand. The region can already hold a proposal and make it firm after 24 h (portal 10.10, core 0.43.0), but nothing on the admin site picks the specialist or sends the proposal.

**Approach:** The work is admin-only, in mytp-admin, with no core or portal change. The admin site:
- picks the eligible specialist with the earliest free slot (11.2's `earliest_slot`, at least 72 h ahead), breaking ties by the fewest live cases;
- sends `propose_assignee` over the remote API;
- keeps a local record of each pending proposal.

It proposes in three ways: on the `work_order.stage_changed` event to `pending_assignment`, in a 15-minute sweep, and from a Propose button. The Clinical Manager edits the eligible specialists per product category in the calendars area. The work-order file shows the proposal and its firm time, with Confirm and Change.

## Decisions

- **Decision (user, 2026-12-01, 1a + label):**
  - The calendars settings page gains a "Proposals made as" select of active Clinical Managers and Sysadmins. The automatic proposals (the event and the sweep) are written as that user.
  - While the select is empty, automatic proposals are off and the settings page and the file warn.
  - The audit names that user with the `automatic` mark.
  - To tell automatic assignments from manual ones, the work-order file shows "Automatic assignment on behalf of <name>" for an automatic proposal, both while it is pending and after it is firm (confirmed or by the 24 h job). The list's assignee cell marks it too.
  - A proposal from the Propose button shows "Proposed by <name>".
  - A Change or a reassign drops the label.
- **Decision (user, 2026-12-01, 2a):** a category with no eligible specialist listed gets no automatic proposal, and the file says why.
- **Delegation (user, 2026-12-01, 3):** the same as 11.2.
  - I push the branch, open the PR and merge it after "merge".
  - I run the admindev and dev checks over SSH.
  - I push the completion commit.

## Boundaries & Constraints

**Always:**
- Eligibility:
  - A specialist (11.2's `is_specialist`) is eligible for a category only when the Clinical Manager listed them for it.
  - The specialist must have a slot from `earliest_slot(user, after=now)`. That already skips absences and anyone at their maximum.
  - The earliest slot start wins. Ties go to the fewest live cases, then the lowest user UUID, so the pick is deterministic.
- A pending local proposal counts as a live case for its specialist, both in `live_cases` and in the maximum, so a burst of cases spreads out.
- The local proposal record is `work_orders.AssignmentProposal`, one row per work order. It holds:
  - the work order;
  - the assignee UUID;
  - the slot start;
  - when it was proposed and who proposed it;
  - whether it was automatic;
  - `firm_after`;
  - a state: `pending`, `firm` or `cleared`.

  Only `pending` rows count toward load. When an event moves the stage out of `pending_assignment`:
  - the row becomes `firm` if the new assignee is the proposed one;
  - otherwise it becomes `cleared`.

  A row that the remote read shows has no proposal also becomes `cleared`. A reassign event clears it as well. The row is kept so the label survives.
- The trigger runs after commit (`enqueue_on_commit`), never inside the event-ingest transaction.
- The sweep is a management command declared in `deploy/jobs.conf` every 15 minutes. It proposes for each live entry that is in `pending_assignment`, has no assignee and has no local proposal. One failure never stops the sweep.
- A 409 from the region is not an error: the case was already proposed or has moved on. The admin reads the work order once, then stores what it shows (the proposal) or removes the local row.
- Propose and Confirm are new audited views (`AUDITED_VIEWS`), for the Clinical Manager and the Sysadmin only. Each is a POST with a version and an idempotency key.
- Change reuses 11.1's assign form, which runs the firm `assign` move.
- When no one is eligible or free, nothing is sent and a log line names the reason. The file shows "No eligible specialist with a free slot", and the sweep tries again later.
- Eligibility changes go through `calendars.service`. They are audited and behind a confirmation (AD-11). The page lists every product category.

**Never:**
- No portal or mytp-core change. No new remote fields, events or stages.
- No slot hold or appointment. That is epic-appointments' work.
- No message to the specialist. The doctor's email stays the region's, sent only when the assignment is firm.
- No patient name in logs, task arguments or the proposal row (AD-23).
- No proposal for a case that already has an assignee, or that is outside `pending_assignment`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Event | A stage_changed event to pending_assignment for a `virtuaortho_one` case; A and B are eligible; A's slot is Thu 10:00 and B's is Fri 09:00 | A is proposed; the local row firms at proposed time + 24 h | — |
| Tie | A and B share the earliest slot; A has 3 live cases and B has 1 | B | — |
| Burst | Three cases; A's maximum is 2 and B is free later | A, A, then B | — |
| Nobody | No eligible specialist, or none with a slot | No write; the file shows the reason | The sweep retries |
| Already proposed | The region answers 409 | The row is synced from a remote read | No error is logged |
| Sweep | A case the event missed | Proposed within 15 min | One failure is logged and the sweep continues |
| Confirm | A Clinical Manager confirms on the file | Firm at once (`confirmed`); the doctor gets one email | A stale version shows the message and reloads |
| Change | A Clinical Manager assigns C from the file | Firm with C (`direct`); the proposal is cleared | — |
| Firm after 24 h | The region's job assigns, and the event arrives | The row becomes `firm`; the entry's assignee is A; the file shows "Automatic assignment on behalf of <proposer>" | — |
| Proposer unset | "Proposals made as" is empty | No automatic proposal; the warning is shown; the Propose button still works as the clicking user | — |
| Clinical User | A Clinical User posts to Propose or Confirm | 403 | — |

</frozen-after-approval>

## Code Map

- Portal 10.10, read only: `patients/service.py:640` `firm_after`, `:654` `propose_assignee` (it refuses a second proposal), `:688` `confirm_assignee`, `:733` `confirm_due`. The `confirm_due_assignments` job runs every 15 minutes. Core 0.43.0 `WorkOrderChanges.propose_assignee` / `confirm_assignee` are writable by the Sysadmin and the Clinical Manager (`access.py:142`), and `WorkOrderData` has `proposed_assignee` and `firm_after`.
- Admin `interface/remote.py:224` `write(user, region, resource, path, *, idempotency_key, expected_version, changes, object_id)` needs an active staff user, and `read` is at `:147`. There is no system actor, so automatic writes run as the "Proposals made as" user (Decision 1). If that user is inactive or no longer a Clinical Manager or Sysadmin, the sweep logs it and proposes nothing.
- Admin `work_orders/events.py:32` `_apply`, `:59` `apply_stage_changed`: hook here after `record.save()`. `mytp_core.tasks.enqueue_on_commit` (`tasks.py:54`); tasks are `django.tasks` + `django_tasks_db`.
- Admin `work_orders/views.py`:
  - `:188` `detail` already renders `proposed_assignee` and `firm_after` (`templates/work_orders/detail.html:43-44`);
  - `:154` `_forms`;
  - `:250` `_send` and `:227` `_audit`;
  - follow the `assign` view;
  - `forms.py:34` `clinical_users()`, `:40` `AssignForm`; URLs in `work_orders/urls.py`.
- Admin `work_orders/models.py:19` `WorkloadEntry` (`product_category`, `assignee_uuid`, `stage`, `.live()`).
- Admin `calendars/availability.py`: `earliest_slot`, `is_specialist`, `live_cases`, `max_live_cases`, `at_capacity`; extend `live_cases`. `calendars/service.py:168` `update_settings` is the audited-write pattern, and `calendars/views.py`/`urls.py` hold the settings page.
- Product categories: portal `catalogue/models.py:117-124` (`tps_branded`, `tps_in_house`, `initial_case_evaluation`, `virtuaortho_one`, `virtuaortho_digitaltwin`, `odb`, `retainers`, `spark_on_demand`). Mirror them as a constant in the admin unless it already has one.
- `deploy/jobs.conf` (example: `workerheartbeat`); `layout/tests/test_deploy.py:89` pins the job set. `audit/registry.py:93-97`. `pytest.ini` testpaths.

## Tasks & Acceptance

**Execution:**
- [ ] `calendars/models.py` + migration, `service.py`, views, URLs, template: add `CategoryEligibility(category, user)` and an "Eligibility" page (one multi-select per category) that is audited and behind a confirmation.
- [ ] `calendars/models.py` `CalendarSettings` + the settings form: add `proposer` (a nullable FK to `staff.User`, limited to active Clinical Managers and Sysadmins), audited.
- [ ] `calendars/availability.py`: `live_cases` also counts the user's pending `AssignmentProposal` rows.
- [ ] `work_orders/models.py` + migration: add `AssignmentProposal`.
- [ ] `work_orders/proposals.py`:
  - `pick(entry)` returns `(user, slot)` or a reason;
  - `propose(entry, actor)` reads the version, writes, stores the row, and handles a 409 by syncing;
  - `sync(entry, data)`.
- [ ] `work_orders/tasks.py` and the hook in `events.py`: enqueue on `pending_assignment`, and delete the row when the stage leaves it.
- [ ] `work_orders/management/commands/propose_pending.py`, `deploy/jobs.conf` and `layout/tests/test_deploy.py`: the sweep.
- [ ] `work_orders/views.py`, `urls.py`, `detail.html`, `audit/registry.py`: Propose and Confirm, and the "no eligible specialist" reason.
- [ ] Tests for every I/O row, with the remote faked as in 11.1's tests. README: the pre-assignment section and the sweep job.

**Acceptance Criteria:**
- Given eligibility set for a category, when a stage_changed event to pending_assignment is ingested, then after commit one `propose_assignee` write is sent for the expected specialist, and the file shows them with the firm time.
- Given a Clinical Manager on the eligibility page, when they change a category's list and confirm, then the change is audited and the next proposal uses it.

## Implementation Notes

- Baseline admin cdcacef. Branch `feat/11-3-automatic-pre-assignment` in mytp-admin. The implementer was Sonnet.
- New and changed code:
  - Models: `calendars.CategoryEligibility`, `CalendarSettings.proposer`, `work_orders.AssignmentProposal`. Migrations: calendars 0002, work_orders 0004.
  - `PRODUCT_CATEGORIES` constant.
  - `work_orders/proposals.py`, `tasks.py`, and the `propose_pending` command, declared as job `proposepending` in `deploy/jobs.conf`.
  - Eligibility page at `/calendars/eligibility/`; Propose and Confirm views, audited.
- Choices within the plan:
  - The Execution line "delete the row" yields to the frozen Boundaries: the row is kept as `firm` or `cleared`.
  - The Assign button reads "Change" while a proposal is pending.
  - The audit change codes are `propose_automatic`, `propose` and `confirm`.
- Portal fact checked: every move, reassign included, records `work_order.stage_changed`. A card-paid work order is created directly in `pending_assignment` with only `work_order.created`, so both events trigger the proposal (review row 1).
- Suite before review: 1915 passed, 12 skipped (PostgreSQL locks), no missing migration. After the review patches: 1922 passed, 12 skipped, no missing migration.

## Plan Change Log

## Review Triage Log

Pass 1 (quick lens, Opus, 2026-12-01): 7 findings — 0 high, 2 medium, 5 low, 0 false, 0 maybe-false.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | A card-paid work order arrives with `work_order.created` already in `pending_assignment`. The hook sits only on stage_changed, so the most common case waits up to 15 min for the sweep. | medium | patch | Portal `patients/service.py:952` creates it in `PENDING_ASSIGNMENT` and records `WORK_ORDER_CREATED` (`:851`). The same hook now runs from `apply_created`; test added. |
| 2 | The "proposals off" warning checks only an empty proposer. A proposer who has been deactivated, deleted or demoted turns proposals off with no warning. | low | patch | `proposals.proposer()` returns None in those cases, while the views test `proposer_id is None`. The warnings now use `proposer() is None`; test added. |
| 3 | A sent write with an unknown outcome (a timeout, the region unavailable) stores no row. The sweep later syncs it as manual, which loses the "on behalf of" label. | medium | patch | `propose` synced only on `stale_version`. It now reads once after a sent failure and stores the proposal as automatic, with the proposer, when the region shows the picked user; test added. |
| 4 | The Propose button's 409 does not sync the local row. | low | patch | The view used `_send`, which never reads. The button now calls `proposals.propose` (manual), so both paths share the sync; test added. |
| 5 | Propose and Confirm post with no confirmation, against AD-11. Confirm is irreversible: it makes the assignment firm and the doctor is emailed. | medium | patch | Plain forms, and `confirm.js` acts only on `hx-confirm`. Both forms now ask through htmx. 11.1's move and assign forms on the same page already had the gap: deferred, see deferred-work. |
| 6 | Two runs at the same moment (the task and the sweep) can push a specialist past their maximum. | low | reject | It needs two different cases picked at the same second for a specialist with exactly one place left. The sweep skips cases with a pending row. A fix needs a lock around a remote call, which the plan forbids inside a transaction. The user was told. |
| 7 | When every listed user is no longer a specialist, the file says "no free slot" instead of "nobody listed". | low | patch | `pick` checked `listed.exists()` before `is_specialist`. It now filters to specialists first; test added. |

## Verification

**Commands:**
- Work in ../mytp-admin on branch `feat/11-3-automatic-pre-assignment` (already checked out from admin master cdcacef); commit nothing.
- In ../mytp-admin: `/private/tmp/claude-501/admin-venv2/bin/python -m pytest -q -p no:cacheprovider` with the env `SECRET_KEY=ci-only-not-a-secret DEBUG=False SECURE_SSL_REDIRECT=False ALLOWED_HOSTS=localhost,127.0.0.1,testserver FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" ALLOW_FAKE_VERIFICATION=True` and `DATABASE_URL=sqlite:///$TMPDIR/adm113.sqlite3`: all pass. `manage.py makemigrations --check --dry-run`: no missing migration.

**Manual checks:**
- On admindev and dev: set eligibility, move a paid dev case to pending_assignment, and see the proposal within 15 minutes. Confirm or Change makes it firm; an untouched one is firm after 24 h, and the doctor's email is sent only then.

## Staging

Merged 2026-12-02: mytp-admin #58 (d644426, merge 30493b0). Master CI run 46836471645 went green (test, deploy-staging) and deployed to admindev. `/healthz` is ok, the release is 30493b0, and calendars 0002 and work_orders 0004 are applied.

- Done:
  - admindev was re-provisioned from portal `deploy/` with the admin's `jobs.conf`, which installed `mytp-admindev-job@proposepending.timer` every 15 min. The same run rewrote the admindev nginx conf from the current portal `deploy/`, the standard recipe.
  - One manual run of the job exited 0 and printed "Automatic proposals are off". No "Proposals made as" user is set yet.
- Done in the admindev shell, inside a rolled-back transaction with two temporary Clinical Users in Europe/Madrid and no remote write:
  - With no eligibility, `pick` gives "No specialist is listed".
  - With both users eligible for `tps_in_house` (Mon–Fri from 09:00 and from 10:00), it picks the 09:00 one at Mon 2026-12-07 09:00 Madrid, the first hour at least 72 h ahead.
  - `proposer()` is None.
  - No rows remained.
- Open (wait for the Clinical Manager and Clinical User accounts on admindev; the user creates them):
  - Set "Proposals made as" and the eligibility lists.
  - A paid dev case reaching Pending assignment is proposed within 15 min, with the "Automatic assignment on behalf of" label.
  - Confirm and Change.
  - The 24 h firming and the doctor's single email.
  - The Clinical User's 403 on Propose and Confirm.
  - The confirmation dialogs in a browser.
- The user may want to disable the new job's Sentry monitor after its first run (basic plan).
