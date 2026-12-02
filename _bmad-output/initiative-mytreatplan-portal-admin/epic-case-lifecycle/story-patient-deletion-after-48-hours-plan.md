---
title: 'Patient deletion after 48 hours'
type: 'feature'
ticket: '7'
created: '2026-11-29'
status: 'built'
baseline_revision: '009b28c6b70c26db0935fb7fc3ff79546dcd8c79'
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

**Problem:** A doctor or staff cannot delete a single patient (L6, AD-19). Its records, STL files and portrait are kept until the whole account goes.

**Approach:**
- The doctor (after a confirmation) or staff (over a new signed remote write) marks a patient for deletion. The mark is refused while the patient has a live or pending-payment work order, and it removes the patient's cart items.
- 48 h later an hourly job does the following for that patient:
  - writes and verifies a per-patient object in the 9.12 write-once archive;
  - deletes the portrait, records and STL files;
  - sends `work_order.deleted` for each work order;
  - removes the work orders and the patient from the live tables;
  - keeps the trace.
- mytp-core 0.39.0 adds the event and the remote `patient` resource. mytp-admin vendors 0.39.0 and applies the event to `WorkloadEntry`.

## Boundaries & Constraints

**Always:**
- The mark goes through a `patients.service` function (AD-15). It checks `version` and stores the actor.
- The mark is refused when the patient has any work order in `stages.LIVE_STAGES` or in `pending_payment`, with or without an `order_id`. The same check runs again when the job deletes the patient; a patient that fails it is skipped, keeps its mark, and is logged by its id.
- The patient gets a new status `deleting`, and a `PatientDeletion` row is written. That row is the trace: patient id, code, who (actor type, uuid, role), `marked_at`, `due_at` = mark + 48 h, `deleted_at` and the archive key. It has no FK to the patient, and it is kept after the deletion.
- A `deleting` patient takes no new orders, cart items, comments, status changes or manual work orders (`patient_of` and `_locked_patient` refuse it).
- Archive:
  - key `patients/<patient uuid>.json.age` in the 9.12 bucket, with the same `age` recipient, COMPLIANCE lock, retention and verification;
  - a `PatientArchive` row;
  - content: the patient (as 9.12's `_row`), its work orders and stage changes, the summaries of the order and invoice lines with its code, and the `PatientDeletion` row.
  - With the archive settings unset, the job refuses and deletes nothing, as `purge_erased` does.
- An archive or bucket failure keeps every live row; the next run retries. The write is idempotent, as 9.12's `write`.
- Every file goes through `storage.service.delete(obj, None, patient.code)`: portrait and pending portrait, the records file, the STL files and the STL upload keys.
- Orders, invoices, `IceDeduction` and `notifications.Message` rows are untouched; they hold the code or the work-order id only.
- `work_order.deleted` (payload `work_order_id`, `at`; no patient data) goes in the same transaction as the deletion, at the work order's next version.
- No patient name in logs, Sentry, task arguments or keys (AD-23). Remote answers are `Cache-Control: no-store`.
- Job `deletepatients | delete_marked_patients | *-*-* *:40:00 UTC` in `deploy/jobs.conf`.
- An erased account's patients are left to `purge_erased`, which archives them with the account; the job skips them.

**Never:**
- Hard deletion before the archive is verified.
- A change to 9.12's account archive format.
- Admin-site screens for the mark (epic-clinical-ops) or an archive report for patients (9.13's area).
- Deleting the account or its other patients.

## Decisions

- Decision (user, 2026-11-30): the doctor can cancel the mark from the patient file until the job runs. The status goes back to the earlier one (stored on the `PatientDeletion` row), and the row gets `cancelled_at`. Staff cannot cancel.
- Decision (user, 2026-11-30): during the 48 h the patient stays listed and its file is readable, with "Will be deleted on <date>" and the cancel button. Nothing else can be changed.
- Decision (user, 2026-11-30): staff marks come from sysadmin and clinical_manager only (all patients). clinical_user and the other roles get 403.
- Decision (user, 2026-11-30): the remote write's object id is one of the patient's work-order UUIDs, which the admin site already holds. No patient id reaches the admin site. A patient with no work order can be marked only by the doctor, for example one created by mistake. The job archives it with an empty work-order list and sends no event.
  - Superseded in part (user, 2026-12-02, epic-clinical-ops 11.6, mytp-core 0.46.0): the patient's own UUID now reaches the admin site as the record key of the patient list and file, so a patient with no work order can be marked by staff too. The work-order UUID still names the patient on a read or a write. Noted in AD-23.
- Decision (user, 2026-11-30): on `work_order.deleted`, mytp-admin keeps the `WorkloadEntry` row and sets `deleted_at`. Live figures exclude rows with `deleted_at` (AD-19: deleted logically).
- Decision (user, 2026-11-30, after review): the mark is also refused while an open order (`Order.OPEN_STATES`: in checkout or awaiting payment) has a line for this patient ("this patient has an order in progress"; form error / remote 409). The bank-transfer approval locks the patient, so a mark cannot slip in between. The code built so far is kept.
- Decision (user, 2026-11-30): the plan is kept whole (about 2,500 tokens, three repos).
- Delegation (user, 2026-11-30): the full delegation, as for the earlier stories of this epic:
  - push the branches and open the PRs (core, admin, portal);
  - merge after the user says "merge": core first, wait for the v0.39.0 auto-tag, then admin, then portal;
  - re-provision dev and dev-ae for the new job, and run the dev and admindev checks over SSH;
  - push the completion commit to master.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Doctor marks | own patient, no live or pending-payment work order, two cart items | status `deleting`, `PatientDeletion` row, cart items gone, file shows "Will be deleted on <due>" | — |
| Blocked | live or `pending_payment` work order | nothing changes; the page explains why | form error / remote 409 |
| Staff marks | signed write `{delete: true}` on one of the patient's work orders, as sysadmin or clinical_manager | as the doctor; trace has ADMIN, staff uuid and role | 403 other roles; 409 stale or blocked |
| Doctor cancels | `deleting` patient before the job | earlier status back, row `cancelled_at`, file editable again | — |
| No work order | doctor marks a patient created by mistake | marked; the job archives it with no work orders and sends no event | — |
| Mark replay / again | same key / already `deleting` | stored answer / current state, nothing changes | — |
| Job before 48 h | `due_at` in the future | nothing | — |
| Job due | marked 48 h ago | archive written and verified; files queued for deletion; one `work_order.deleted` per work order; work orders and patient removed; `deleted_at` and archive key set; orders and invoices still show the code | — |
| Bucket down | put or head fails | nothing deleted, Sentry error by patient id | retried next run |
| Job twice | already deleted | nothing | — |
| Admin applies | `work_order.deleted`, newer version | the workload entry leaves the live figures | stale / duplicate refused as today |

</frozen-after-approval>

## Code Map

- `patients/models.py:41` STATUSES -- add `DELETING`. `Patient.id` is a UUID (AD-5). `WorkOrder.patient` is PROTECT. `StageChange`, `records.CaseRecords` and `stl.CaseStlFile` cascade from WorkOrder. `cart.CartItem.patient` cascades from Patient. Add the `PatientDeletion` model here (no FK).
- `patients/service.py`:
  - `_locked_patient` :151 and `patient_of` :220 refuse `deleting`.
  - `set_active` :185 is the version/actor pattern; `_check_actor` is at :112.
  - `blocking_work_order` :255 is NOT the mark's check (it lets manual pending-payment through); write a new check.
  - `_record_event` :314 builds the work-order event; add a deleted variant through `integration.outbox.record`.
  - `create_manual_work_order` must refuse `deleting`.
  - `names_for_invoice` :609 keeps excluding erased.
- `patients/views.py`:
  - `patient_status` :222 is the POST pattern; `_own_patient` :98 still shows `deleting` (read-only file).
  - `patient.html:67-79` holds the status form and gets a deletion block.
  - Confirm dialog: copy `approvals/templates/approvals/_case_approval.html` (`<dialog data-dialog>`, `data-opens-dialog`, `static/js/dialog.js`) and the no-JS confirm page (`approvals/views.py:42`, `confirm.html`).
  - `_patient_chooser.html:45` and the list show a `deleting` line.
- `archive/service.py`:
  - reuse `encrypt` :168, `_head`/`_verify` :188-201, `retain_until` and `expiration_days`;
  - `write` :230 is the idempotent template; `build` :78 and its `_row` show how the patient and work orders are serialized; `delete_expired` :285 must cover `PatientArchive`.
  - `archive/models.py` `AccountArchive` is the model template.
  - `accounts/erasure.py:169` `check_archive_settings`, `:179` `_archive` (the report_error pattern), `:198` `_delete_live_rows`.
- File deletion:
  - `patients/portrait.py:102` `_delete`;
  - `records/service.py:115` `_delete`; skip a row with `deleted_at`;
  - `stl/service.py:203` `_delete_key` and the `stored_object` of each `CaseStlFile` not removed.
- Remote write: `integration/views.py:190` `remote_work_orders` and the `case_records` route (:215); copy `integration/case_records.py` as `integration/patients.py` (`load`, `version`, `build`, `update`). The actor comes from `remote_actor` / `admin_actor`. `integration/remote.py:291` `remote_write`, `integration/urls.py`.
- `../mytp-core` (0.38.0 → 0.39.0):
  - `contracts/work_orders.py:36-87`: add `WORK_ORDER_DELETED`, a reader and a writer; register them in `contracts/payloads.py:189-199` and `contracts/__init__.py:148-227`; add the schema file through `export_contract_schemas`. `tests/test_contracts.py:652` lists every type.
  - `access.py:120-200`: add a `PATIENT` resource, area `patients`, keyed by a work-order UUID, roles sysadmin and clinical_manager (ALL), fields `code`, `status`, `delete`, `due_at`. `validate` :213 forbids patient names.
  - `contracts/remote.py`: `PatientData`, `PatientChanges` (`delete: Literal[True]`, as `CaseRecordsChanges` :375); add them to `RESOURCE_READERS` / `RESOURCE_WRITERS`.
  - Tests: `tests/test_work_orders.py`, `test_case_records.py`.
- `../mytp-admin`:
  - `work_orders/events.py` gets `apply_deleted`; register it in `interface/events.py:200-208`.
  - `WorkloadEntry` (`work_orders/models.py`): add `deleted_at` (migration), set by `apply_deleted`; update the docstring. Nothing computes live figures yet, so document the rule "live = `deleted_at` is null" on the model.
  - Vendor core 0.39.0 (`requirements.txt:43` has 0.35.0, `interface/tests/test_vendored_core.py:23`).
  - Tests: `work_orders/tests/test_events.py`.
- `deploy/jobs.conf:65` -- the job line; command template `records/management/commands/delete_marked_records.py`.
- `architecture-portal-admin.md` -- AD-2: add a "Patient archive (10.7)" row. AD-19 already names the 48 h deletion.

## Tasks & Acceptance

**Execution:**
- [ ] `../mytp-core` (branch `feat/10-7-patient-deletion`) -- the event, the `patient` resource, the schemas, tests, version 0.39.0, README. Do not tag; vendor from a local build.
- [ ] `patients/models.py` + migration, `patients/service.py` -- `DELETING`, `PatientDeletion`, `mark_for_deletion(patient, expected_version, actor, role='')`, `cancel_deletion(patient, expected_version, actor)`, `delete_due(now=None)`, the refusals listed above.
- [ ] `archive/models.py` + migration, `archive/service.py` -- `PatientArchive`, `build_patient`, `write_patient`; `delete_expired` covers both models.
- [ ] `patients/management/commands/delete_marked_patients.py`, `deploy/jobs.conf` -- the hourly job.
- [ ] `patients/views.py`, `patients/urls.py`, templates, `locale/es/LC_MESSAGES/django.po` -- the delete button, dialog and confirm page; the cancel button; the deletion notice on the file, list and chooser (EN/ES).
- [ ] `integration/patients.py`, `integration/views.py`, `integration/urls.py` -- the remote `patient` route.
- [ ] Vendor core 0.39.0 into the portal and mytp-admin; `apply_deleted` with its tests in mytp-admin (branch `feat/10-7-patient-deletion`).
- [ ] `architecture-portal-admin.md` -- the AD-2 row.
- [ ] Tests: one per matrix row, the AD-23 log check, and the archive content (no maker login, no image bytes).

**Acceptance Criteria:**
- Given a patient marked on dev with `due_at` moved back, when the job runs, then the archive object exists and is verified, the patient and its work orders are gone, its orders and invoices still show its code, and `PatientDeletion` holds the id, the actor and the times.
- Given that run, when admindev ingests the events, then the patient's workload entries are out of the live figures.

## Design Notes

The job's per-patient order: lock the patient and recheck it; `write_patient` and verify (outside the deletion transaction, as 9.12); then, in one transaction: queue the file deletions on commit, record `work_order.deleted` per work order, delete the work orders, delete the patient, and set `deleted_at` on the row.

## Verification

**Commands:**
- Portal, with the sandbox off: `export FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" DATABASE_URL="sqlite:///$TMPDIR/s107.sqlite3"`, then `../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line` -- expected: 0 failures besides the known WeasyPrint ones. Also run `makemigrations --check --dry-run` and `compilemessages`.
- Core: from `../mytp-core`, `../.venv/bin/python -m pytest -q` -- expected: all pass.
- Admin: from `../mytp-admin`, its suite with its test venv (see the staging-ops notes) -- expected: all pass.
- Row locks: `select_for_update` with `select_related` on a nullable FK needs `of=('self',)` (PostgreSQL only).

## Review Triage Log

Iteration 1 (quick lens, Opus, 2026-11-30):

| # | Finding | Class | Action |
|---|---------|-------|--------|
| F1 | A doctor's cancel while the job writes the archive (unlocked) leaves a write-once stale archive; the patient can never be cancelled or re-deleted cleanly | patch | The job claims the deletion under the patient lock (`PatientDeletion.archive_started_at`) before `write_patient`; cancel is refused once claimed |
| F2 | A card payment or transfer approval in progress is not blocked: money captured, case creation fails on a non-active patient; transfer hold doesn't lock the patient | intent_gap | User decision (a): refuse the mark while an open order has a line for the patient; the transfer hold locks the patient |
| F3 | Core gives clinical_user a `delete` rule on `patient`, against the decision | patch | Remove it from core; documented exception for `patient` in the admin matrix test |
| F4 | `records.service.mark_uploaded` and `stl.service.remove` still work on a `deleting` patient | patch | Refuse both for a deleting patient |
| F5 | An exception inside `_delete_one`'s transaction stops `delete_due`, and the same patient blocks every later run | patch | Catch per patient, report to Sentry by patient id, return FAILED, continue |
