---
title: 'Staff access to records and their deletion 7 days later'
type: 'feature'
ticket: '6'
created: '2026-11-29'
status: 'done'
baseline_revision: '62c9ae07a628d00b94c19459245a16187d6f50ef'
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

**Problem:** Staff cannot get the records a doctor uploaded (10.5) to send them to the maker. Nothing deletes the records once the maker has them (L4, L5, AD-19).

**Approach:**
- A new remote resource `case_records` in mytp-core (release 0.37.0) serves two calls:
  - a read returns a logged, presigned download URL;
  - a write sets the "uploaded to the maker" mark (who and when).
- The portal serves both through the existing signed remote framework, and shows the deletion date on the patient file.
- An hourly job deletes the file 7 days after the mark, leaving only the trace.

## Boundaries & Constraints

**Always:**
- Access follows the work-order rule in `mytp_core/access.py`: sysadmin and clinical_manager on every case, clinical_user only on cases assigned to them. Every other role gets 403. No patient name or file name in any answer or log (AD-23). Remote answers are `Cache-Control: no-store`.
- Download (AD-9):
  - only a `clean` file that is not being deleted;
  - the `RemoteAccess` row (actor ADMIN, staff uuid, role, reason) is written and committed before the URL is presigned (fail closed);
  - the URL lives at most 5 minutes;
  - the download name is the object uuid plus the extension.
- The mark is a write through the remote write path (idempotency key, `version`, 409 when stale). It calls a `records.service` function (AD-15), which stores who (staff uuid) and when on `CaseRecords`. The mark is refused without a clean file or before Records complete (Decision 1).
- The deletion job runs hourly (Decision 6), from `deploy/jobs.conf`. It deletes each file whose mark is at least 7 days old through `storage.service.delete(obj, None, patient.code)`, and records `deleted_at` on the row. It is idempotent: a row already deleted is skipped.
- The patient file's records status gains:
  - "Queued for deletion on <date>" (mark + 7 days), once marked;
  - "Deleted on <date>".
  - The earlier statuses are unchanged until the mark.
- The doctor still has no download (`can_download` stays False). The staff path is a separate function.

**Never:**
- Admin-site screens (epic-clinical-ops). Changes to `remote_read`/`remote_write` ordering, `access.validate` invariants, `delete_object_task` arguments, `attach`/`complete` or the purpose name.
- Doctor-initiated deletion or download.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Download | clinical_manager reads a clean file | presigned URL ≤ 5 min, RemoteAccess row with role and reason | — |
| Assigned user | clinical_user on own / another's case | URL / 403 | 403 |
| Other role | commercial_manager | 403, no row data | 403 |
| No clean file | none, checking, refused, being deleted | 200 with the file's `state`, no URL (Decision 5) | — |
| Mark | staff marks a clean file | who + when stored, file shows "Queued for deletion on <mark+7d>" | — |
| Mark too early | case still in `pending_registers_upload` | nothing stored | 409 |
| Mark again | row already marked | nothing changes, current state answered | — |
| Mark replay / stale | same key and body / old version | stored answer / 409 | 409 |
| Job before 7 days | mark 6 days old | nothing deleted | — |
| Job after 7 days | mark 7 days old | object deleted, trace (uuid, patient code, actor, time, no name), row `deleted_at`, file shows "Deleted on <date>" | retried by storage tasks |
| Job twice | already deleted | nothing happens | — |

## Decisions

- Decision (user, 2026-11-29): staff may set the mark only once the doctor has pressed Records complete — the work order has a `records_complete` stage change — and the linked file is clean. Otherwise the write is refused with 409.
- Decision (user, 2026-11-29): the mark cannot be undone. It is set once; a repeated mark on a marked row changes nothing and answers with the current state.
- Decision (user, 2026-11-29): the deletion trace says `system` (the job). The marking staff uuid, role and time stay on the `CaseRecords` row, which is kept after the deletion. No change to `DeletionTrace` or `delete_object_task`.
- Decision (user, 2026-11-29): the plan is kept whole (about 2,000 tokens), core release included.
- Decision (user, 2026-11-29, review): a read of a file that is not clean answers 200 with its `state` and no URL (none, checking, refused, deleting), so the admin site can show why there is no download. The matrix row was 404 or 409.
- Decision (user, 2026-11-29, review): the deletion job runs hourly (`*-*-* *:50:00 UTC`), so the file goes within an hour of the date the page shows (mark + 7 days). It was daily at 04:50, which could delete up to a day after that date.
- Delegation (user, 2026-11-29): as for the earlier stories of this epic — push the branches and open the PRs (mytp-core first, then the portal), merge after the user says "merge" (core first, then wait for the 0.37.0 auto-tag), run the staging checks on dev and admindev over SSH, push the completion commit to master.

</frozen-after-approval>

## Code Map

- `records/models.py` -- `CaseRecords`, whose `stored_object` is SET_NULL. Add the mark's `marked_at`, `marked_by_uuid` and `marked_by_role`, plus `deleted_at` (migration).
- `records/service.py`:
  - `statuses`, `:176-210`: it skips deleted objects today. Rework it so marked and deleted rows show their dates.
  - `_delete`, `:76`.
  - `can_download` returns False. Keep that.
  - `records/views.py` `slot_context` and `templates/records/_case_records.html` render the statuses.
- `integration/urls.py:15` and `integration/views.py:183-205` -- the `remote_work_orders` pattern: `@signed_endpoint`, then GET → `remote.remote_read(...)` and POST → `remote.remote_write(...)`.
  - `integration/work_orders.py` provides `load`, `build`, `update`, `assignee` and `version`. Copy it as `integration/case_records.py`.
  - The actor is `subscriptions.service.admin_actor(sub)`.
- `integration/remote.py:107` `remote_read` (logs the fields before `build`) and `:283` `remote_write`.
- `storage/service.py`:
  - `:85` `download_url`, with `_record` at `:57-77`. It assumes a portal user (DOCTOR or SYSTEM).
  - Add a staff variant that takes the remote actor (ADMIN, sub, role, source site) and a reason. It skips the purpose hook and keeps the order: state check, `access_log.record_granted` (durable), then `s3.presign_download`.
  - `:122` `delete`.
- `integration/models.py:233-258` -- `RemoteAccess` already has `ADMIN` and a `role` column.
- `../mytp-core/mytp_core/access.py:119-140` -- the `WORK_ORDER` rule to mirror. `contracts/remote.py:156-171` and `:285-303` hold the reader and writer models. `contracts/__init__.py:175-190` registers the schemas. Bump `pyproject.toml` to 0.37.0, plus the README.
  - Core tests: `tests/test_remote_writes.py`, `test_contracts.py`, `test_remote_access.py`.
- `deploy/jobs.conf` -- add a line, e.g. `deleterecords | delete_marked_records | *-*-* 04:50:00 UTC`. The command template is `storage/management/commands/sweep_storage.py`. The Sentry monitor is automatic.
- `scripts/vendor-mytp-core.sh`, `vendor/`, `requirements.txt`, `integration/tests/test_vendored_core.py` -- vendor 0.37.0.
- Tests to copy: `integration/tests/test_remote_work_orders.py` (fixtures `admin_site`, `case`; helpers `scope`, `read`, `post`; the role, replay and stale tests), `records/tests/test_records.py` (the trace test, and the time-shift pattern via `now=`).

## Tasks & Acceptance

**Execution:**
- [x] `../mytp-core` (branch `feat/10-6-records-access`) -- the `case_records` resource:
  - an access rule;
  - a reader (`download_url`, `expires_at`, `state`, `marked_at`, `delete_after`, `version`);
  - a writer (`uploaded_to_maker: true`);
  - the schemas, tests and version 0.37.0.
  - Do not tag. Vendor from a local build, and let the auto-tag run after the merge.
- [x] `storage/service.py` -- the staff download variant; tests for the log-first order and refusals.
- [x] `records/models.py` + migration, `records/service.py` -- `mark_uploaded(work_order, expected_version, actor)`, `delete_due(now=None)`, and the new statuses.
- [x] `records/management/commands/delete_marked_records.py`, `deploy/jobs.conf` -- the hourly job.
- [x] `integration/case_records.py`, `integration/views.py`, `integration/urls.py` -- the remote route.
- [x] `records/templates/records/_case_records.html`, `locale/es/LC_MESSAGES/django.po` -- the two statuses with dates, EN and ES.
- [x] Vendor core 0.37.0 (`vendor/`, `requirements.txt`).
- [x] Tests -- one per matrix row, the AD-23 log check, and `test_vendored_core`.

**Acceptance Criteria:**
- Given a clean records file on dev, when a signed call from admindev reads it as clinical_manager, then a URL valid ≤ 5 minutes comes back and a RemoteAccess row records the role.
- Given a mark set 7 days ago (date moved back), when the job runs, then the file is gone, the trace has object id, patient code, actor and time but no name, and the patient file says "Deleted on <date>".

## Verification

**Commands:**
- Portal, from the repo root with the sandbox off: `export FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" DATABASE_URL="sqlite:///$TMPDIR/s106.sqlite3"`, then `../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line` -- expected: 0 failures besides the known WeasyPrint ones. Also `makemigrations --check --dry-run` (no changes) and `compilemessages`.
- Core: the branch `feat/10-6-records-access` already exists in `../mytp-core` (from origin/master, 0.36.0). From `../mytp-core`, `../.venv/bin/python -m pytest -q` -- expected: all pass.
- Row locks: `select_for_update` together with `select_related` on a nullable FK fails only on PostgreSQL (CI). Use `of=('self',)`.

## Implementation Notes

- mytp-core commit bb17372 on `feat/10-6-records-access` (not pushed, not tagged): 0.37.0, `access.CASE_RECORDS` (area `work_orders`, the work-order scopes; all three roles write `uploaded_to_maker`), `CaseRecordsData`, `CaseRecordsChanges`, `CASE_RECORDS_STATES`, two schema files, `tests/test_case_records.py`, README notes. Core suite: 1885 passed, 4 skipped.
- Deviation 1 (forced by `access.validate`: a writable field must be a field the role sees): the reader has a sixth data field `uploaded_to_maker` (bool). `version` is the `RemoteRecord`'s top-level `version` (the work order's version), not a data field.
- Deviation 2: `mark_uploaded(work_order, expected_version, actor, role='')` takes the token's role as a keyword (stored as `marked_by_role`).
- The record's `object_id` is the work order's UUID (`CaseRecords` has an integer key, AD-5); a work order without a records row is a 404. The mark raises the work order's `version` by one (AD-3), with no stage change, history row or event (as `_save_locked`).
- Mark checks, under the work order's and the row's locks: a row already marked returns the current state before the version check (Decision 2: a repeated mark, even from a stale form, changes nothing); then the version (409); then the `records_complete` stage change and a clean file (`NotMarkable`, answered 409 `stale_version` with the current version, as 10.1's refused moves).
- The read: `remote_read`'s own row (resource `case_records`) is written first, unchanged; `read_build` then calls `storage.service.staff_download_url`, which writes the download's row (resource `stored_object`, actor ADMIN, staff UUID, role, reason `send_to_maker`, purpose `case_records`) durably before presigning. A failed download row is a 503 `access_log_unavailable`; a site without the bucket settings a 503 `unavailable`. A file not clean (checking, refused, deleting, deleted, none) answers 200 with its `state` and no URL. A write's answer never carries a URL (it is stored for replays).
- The job deletes as the system (`storage.service.delete(obj, None, patient.code)` through `records.service._delete`) and sets `deleted_at` in the same transaction; the page shows "Deleted on <date>" from then on, while the storage task removes the object (retried by the storage tasks and the sweep).
- `marked_by_role` has `db_default=''` for a rollback to the 10.5 release.
- Local portal suite: 4832 passed, 17 skipped, 11 known WeasyPrint failures (plus one `test_vendored_core` assertion fixed afterwards: 20 passed). `makemigrations --check` clean, `compilemessages` ok.
- The local wheel was built from the core branch commit with `SOURCE_DATE_EPOCH` = its commit time and installed into `../.venv` (now 0.37.0 for every checkout sharing that venv).

## Plan Change Log

## Review Triage Log

Quick lens (Opus, security focus, 2026-11-29), over the portal and the mytp-core diffs. Five findings:

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `integration/case_records.py` read: a file that is not clean answers 200 with `state` and no URL; the frozen matrix said 404 or 409 | medium | intent_gap → resolved | Asked the user; they kept 200 with the state (Decision 5, matrix row updated). No code change. |
| 2 | `storage/service.py` `staff_download_url` checked the caller's in-memory object, so a deletion asked after `_row()` still got a granted row and a URL; the `DownloadRefused` fallback in `read_build` was dead | medium | patch | Confirmed: no reload between `_row()` and the check. Fixed in 53ae901 (state and `delete_requested_at` read from the database; two tests). |
| 3 | core `CaseRecordsChanges.uploaded_to_maker`: the exported schema was plain boolean, accepting `false` | low | patch | Fixed in core 310f83b (`Literal[True]`, schema `const: true`), wheel re-vendored. |
| 4 | core `CaseRecordsData.state`: free string, no enum in the schema | low | patch | Fixed in core 310f83b (`Literal` of `CASE_RECORDS_STATES`). |
| 5 | `statuses` date (mark + 7 days) vs the daily 04:50 UTC job: a file marked after 04:50 was deleted the next morning, a day after the date shown | medium | intent_gap → resolved | Asked the user; the job now runs hourly (Decision 6, `jobs.conf` and its test). |

## Staging

- **Merge:** mytp-core PR #5 → 3c341e2. Core CI passed, and `tag-release.yml` tagged `v0.37.0` on the merge commit. Re-vendored from that tag, the wheel's unpacked contents are identical to the branch build (only the zip timestamps differ). The tag build was committed (cd1a360) after master was merged into the branch. Portal PR #164 → 33cb7ea. The PR's CI passed (run 46283739307), and the master run 46285327431 passed (4908 passed) and deployed dev and dev-ae.
- **Re-provisioned** dev and dev-ae from master's `deploy/` for the new job. `mytp-dev-job@deleterecords.timer` and `mytp-dev-ae-job@deleterecords.timer` are installed and run hourly at minute 50.
- **Checks on dev and admindev (2026-11-29)** were run over SSH with shell scripts. The signed calls came from admindev with its own key. The case was a manual VirtuaOrtho One work order 141f573f on EU-YE7YS2WX, assigned to the test Clinical User …0102, with a clean records file and Records complete:
  1. A read as clinical_manager gave 200, state `clean`, and a URL expiring in 299 s. The URL downloaded the file (200) as `<object uuid>.zip`. Dev's `RemoteAccess` has a granted row with actor admin, role clinical_manager and reason `send_to_maker`. Passed.
  2. The assigned clinical_user got a URL. Another clinical_user and a commercial_manager got 403 `forbidden`. Passed.
  3. The mark gave 200 (version 6, `delete_after` = mark + 7 days). Marking again returned the same state, and `false` gave 400 `invalid_body`. The row stores role clinical_manager and the staff UUID. The patient file shows "Queued for deletion on" / "Se eliminará el". Passed.
  4. With the mark moved back 7 days, `delete_marked_records` deleted 1 file. `deleted_at` is set. The `DeletionTrace` has the patient code and actor `system`, and the object row is gone. The page shows "Deleted on" / "Eliminado el". A rerun deleted 0. Passed.
  5. The timers are installed (above). Passed.
- **Left on dev:** work order 141f573f is cancelled, and its `CaseRecords` row keeps the mark and `deleted_at`. **Owed by the user:** disable the new `deleterecords` Sentry cron monitors after their first run, as for the other jobs.
