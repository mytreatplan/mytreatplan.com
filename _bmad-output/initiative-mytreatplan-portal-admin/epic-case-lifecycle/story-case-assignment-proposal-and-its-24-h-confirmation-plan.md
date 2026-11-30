---
title: 'Case assignment proposal and its 24 h confirmation'
type: 'feature'
ticket: '10'
created: '2026-11-30'
status: 'done'
baseline_revision: 'cf79bb8d19f8c02f291e665ef9bd45e1bef06aa1'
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

**Problem:** The admin site can only assign a case at once, through 10.1's `assign` move. Nothing holds a proposed assignee for the 24 h confirmation that AD-21 and epic-clinical-ops expect. The doctor gets no message on assignment (L9, L10).

**Approach:**
- A case in `pending_assignment` can hold a proposed assignee: a field on the work order, not a stage.
- mytp-core 0.40.0 adds two remote writes on the `work_order` resource:
  - `propose_assignee` (a staff UUID);
  - `confirm_assignee` (`true`).
- Confirming, or an every-15-minutes job once 24 h have passed, firms the proposal through 10.1's `assign` move. The existing `assign` move stays the "change it" path: a firm assignment to someone else at once.
- A new staff move `reassign` replaces the assignee of a firm case without changing its stage.
- Every firm assignment sends the doctor one `case_assigned` email, with 10.3's SMS fallback.

## Boundaries & Constraints

**Always:**
- All writes go through `patients.service` (AD-15):
  - The proposal stores `proposed_assignee_uuid`, `proposed_at`, and the proposing staff UUID and role.
  - It checks `version` and raises it by one, as 10.6's mark. It adds no stage change, history row or event.
  - It is refused (409) unless the stage is `pending_assignment`.
- Firming calls `apply_move(work_order, 'assign', …, assignee=proposed)`. Version, history, `work_order.stage_changed` and receivers are reused, and the proposal fields are cleared in the same transaction.
  - The job firms as `SYSTEM_ACTOR`; a confirm firms as the staff actor.
  - A manual `assign` also clears a pending proposal.
- The job takes each due row under `select_for_update(of=('self',))` and skips a case no longer in `pending_assignment`. A rerun does nothing more. It has a `now=` argument for tests.
  - Line in `deploy/jobs.conf`: `confirmassignments | confirm_due_assignments | *-*-* *:05/15:00 UTC`.
- Remote access:
  - sysadmin and clinical_manager write `propose_assignee` and `confirm_assignee`;
  - clinical_user writes neither;
  - exactly one of `move`, `propose_assignee`, `confirm_assignee` per write.
- `WorkOrderData` gains `proposed_assignee` and `firm_after` (`proposed_at` + 24 h), both null when there is no proposal.
- The `case_assigned` message is sent on every firm assignment (confirm, job, manual `assign`). It says the case is assigned and in progress, with the patient code and the stage link. EN/ES email and SMS templates; no specialist name.
- The doctor sees "Pending assignment" until the assignment is firm. No doctor view shows the proposed or firm assignee.
- No new event types and no payload change. mytp-admin is not changed or re-vendored here (epic-clinical-ops).

**Never:**
- Admin-site screens or the proposal algorithm (calendars, workload).
- Checking the assignee against the admin directory.
- A new stage in `mytp_core/stages.py`.

## Decisions

- Decision (user, 2026-11-30): a firm case can be reassigned. A new staff move `reassign` (sysadmin and clinical_manager) works in any live stage after `pending_assignment`. The stage stays the same; the move writes a history row and a `stage_changed` event as any move, and the doctor gets no message. It closes 10.1's deferred item.
- Decision (user, 2026-11-30): the Twilio delivery-status callback is its own small story right after 10.10, recorded in deferred-work.md. It is not part of this plan.
- Decision (user, 2026-11-30): a second proposal while one is pending is refused with 409. The clinical manager changes the assignee with `assign`, which is firm at once.
- Delegation (user, 2026-11-30): as for 10.7:
  - push the branches and open the PRs (core, then portal);
  - merge after the user says "merge": core first, then wait for the v0.40.0 auto-tag;
  - re-provision dev and dev-ae for the new job, and run the dev and admindev checks over SSH;
  - push the completion commit to master.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Propose | CM proposes U on a `pending_assignment` case | proposal stored, version +1, stage unchanged, doctor still sees Pending assignment, read shows `proposed_assignee` U and `firm_after` | — |
| Propose late | case already `assigned` or later | nothing changes | 409 |
| Confirm | CM confirms a pending proposal | `assign` to U, stage `assigned`, proposal cleared, one email | — |
| Confirm without proposal | no proposal | nothing changes | 409 |
| Job before 24 h | `proposed_at` 23 h ago | nothing | — |
| Job after 24 h | `proposed_at` 24 h ago | firmed as system, one email | — |
| Job, case cancelled | proposal on a cancelled case | skipped | — |
| Change | manual `assign` to V while U is proposed | assigned to V at once, proposal cleared, one email | — |
| Role | clinical_user writes `propose_assignee` | — | 403 |
| Replay / stale | same key / old version | stored answer / 409 | 409 |
| Second proposal | proposal already pending | nothing changes | 409 |
| Reassign | CM reassigns an `in_development` case to V | assignee V, stage unchanged, history row and event, no doctor message | 409 before `assigned` or on a final stage; 403 clinical_user |
| Email fails | address refused | SMS fallback as 10.3 | — |

</frozen-after-approval>

## Code Map

- `patients/models.py:105-112` -- `WorkOrder.assignee_uuid`, `version`, actor fields. Add `proposed_assignee_uuid`, `proposed_at`, `proposed_by_uuid`, `proposed_by_role` (migration; `db_default` for a rollback, as 10.6).
- `patients/service.py`:
  - `apply_move` :365 does the lock and version check, then `core_moves.check_move`, then the `assign`/assignee rule :386-392, then `_move_locked` :~330 and `move_receivers.fire` :394.
  - Add `propose_assignee(work_order, expected_version, assignee, actor, role='')`, `confirm_assignee(work_order, expected_version, actor)` and `confirm_due(now=None)`.
  - Clear the proposal inside the assign path.
  - The pattern without a stage change is 10.6's `records.service.mark_uploaded`.
- `integration/work_orders.py` -- `build` :50 (add the two read fields) and `update` :63 (dispatch on the change kind; map refusals to `StaleVersion` as today). Route `integration/views.py:190`; `integration/remote.py:291` `remote_write` is unchanged.
- `notifications/`:
  - `receivers.py:10-23` `KINDS`: add `assign → case_assigned`;
  - `models.py:12-44` `Message.KINDS` (migration);
  - `service.py:31-35` `STAGES`, `TEMPLATES`, `SMS_TEMPLATES`;
  - the templates under `notifications/templates/notifications/email|sms/`;
  - `locale/es/LC_MESSAGES/django.po`.
- Job command template: `records/management/commands/delete_marked_records.py` with `records/service.py:241` `delete_due`. `deploy/jobs.conf`.
- `../mytp-core` (0.39.0 from 10.7 → 0.40.0):
  - `access.py:127-130, 176-186` -- `WORK_ORDER` fields and writables: add `proposed_assignee`, `firm_after`, `propose_assignee` and `confirm_assignee` for sysadmin and CM.
  - `contracts/remote.py:161-172` `WorkOrderData`, `:358-372` `WorkOrderChanges`: make `move` optional; add `propose_assignee: CanonicalUuid | None` and `confirm_assignee: Literal[True] | None`; the validator requires exactly one, and keeps assignee only with `assign` and `reassign`.
  - Regenerate `schemas/remote_work_order*.json`; bump the version and README.
  - `moves.py:35-62` -- add the `reassign` staff move (from every live stage after `pending_assignment` to the same stage; needs an assignee, as `assign`). `stages.py:69` `ALLOWED` / `check_transition`: allow a same-stage transition only for `reassign`.
  - Tests: `tests/test_remote_writes.py`, `test_contracts.py`, `test_work_orders.py`.
- `scripts/vendor-mytp-core.sh`, `vendor/`, `requirements.txt`, `integration/tests/test_vendored_core.py` -- vendor 0.40.0.
- Tests to copy: `integration/tests/test_remote_work_orders.py` (fixtures `admin_site`, `case`; role, replay and stale tests), `notifications/tests/` (one message per version), `records/tests/test_records_access.py:189-279` (the `now=` shift).

## Tasks & Acceptance

**Execution:**
- [ ] `../mytp-core` (branch `feat/10-10-assignment-proposal`, from master after 10.7's 0.39.0) -- the contract and access changes, the schemas, tests, version 0.40.0. Do not tag.
- [ ] `patients/models.py` + migration, `patients/service.py` -- the proposal fields and the three service functions; clear the proposal on `assign`; `apply_move` accepts an assignee for `reassign` too.
- [ ] `patients/management/commands/confirm_due_assignments.py`, `deploy/jobs.conf` -- the job.
- [ ] `integration/work_orders.py` -- the read fields and the two writes.
- [ ] `notifications/` + migration, templates, `django.po` -- `case_assigned` (EN/ES, email and SMS).
- [ ] Vendor core 0.40.0.
- [ ] Tests: one per matrix row, plus a check that no doctor page shows either assignee UUID.

**Acceptance Criteria:**
- Given a proposal on dev with `proposed_at` moved back 24 h, when the job runs, then the case is `assigned` to the proposed UUID, the doctor's file shows Assigned, and one `case_assigned` email is sent.
- Given a proposal on dev, when a signed `confirm_assignee` comes from admindev as clinical_manager, then the case is assigned at once and the job later changes nothing.

## Verification

**Commands:**
- Portal, with the sandbox off: `export FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" DATABASE_URL="sqlite:///$TMPDIR/s1010.sqlite3"`, then `../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line` -- expected: 0 failures besides the known WeasyPrint ones. Also `makemigrations --check --dry-run` and `compilemessages`.
- Core: from `../mytp-core`, `../.venv/bin/python -m pytest -q` -- expected: all pass.

## Review Triage Log

Iteration 1 (quick lens, Opus, 2026-11-30):

| # | Finding | Class | Action |
|---|---------|-------|--------|
| F1 | A write with an explicit `null` change-kind key (`{"move":"assign","assignee":V,"confirm_assignee":null}`) dispatches on key presence and confirms U instead of assigning V | patch | Core's `WorkOrderChanges` refuses an explicit null for `move`, `propose_assignee`, `confirm_assignee`; the portal dispatches on the value |
| F2 | A `reassign` history row (from == to) shows the stage twice on the doctor's patient file, revealing the reassignment | patch | The doctor's history skips same-stage rows; the archive keeps them |
| F3 | A proposal stays set when the case leaves `pending_assignment` by cancel/close/`move_work_order`; reads show a stale proposal and a past `firm_after` | patch | Clear the proposal whenever the row leaves `pending_assignment` (in `_move_locked`); `build`/`firm_after` return null outside `pending_assignment` |

## Staging

- Core PR mytp-core#8 merged, tag v0.40.0 (vendored from the tag). Portal PR #171 merged 2026-11-30 as d837e33; master CI run 46446404418: 5155 passed, 2 skipped; deployed to dev and dev-ae. dev and dev-ae re-provisioned: `confirmassignments` timers every 15 min from :05.
- Dev checks from admindev (signed calls) and dev shells, 2026-11-30: 1 propose (CM 200 with proposed_assignee and firm_after; second proposal 409; CU 403; doctor file still Pending assignment) passed; 2 `proposed_at` moved back 24 h, job assigned 1 case, one `case_assigned` email sent, rerun 0 passed; 3 propose + confirm on a second case assigned at once, the job left it alone; an explicit null sibling key refused 400 (F1) passed; 4 reassign (CU 403, CM 200, stage unchanged, history row `reassign`, no doctor message, stage shown once on the file) passed. The work_order event of the reassign was not read separately.
- Check 5 (case_assigned email EN/ES by eye): owed by the user.
- Left on dev: WO f006d45a (EU-X9NA12BJ) assigned to test UUID …102; WO 2e18d924 (test patient EU-4N222DA9) assigned to …103.
