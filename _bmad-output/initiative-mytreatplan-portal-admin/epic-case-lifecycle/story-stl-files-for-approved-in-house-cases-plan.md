---
title: 'STL files for approved in-house cases'
type: 'feature'
ticket: '9'
created: '2026-11-29'
status: 'done'
baseline_revision: '2485a453ed01785b182c8f24fa805ef319060b80'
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

**Problem:** Staff have no way to put an in-house case's STL files into the region, and the doctor has no way to download them once the case is approved (L8). The admin site cannot upload into a region's bucket today: the portal's upload path is for logged-in portal users only, and signed remote writes take at most 16 KiB of JSON.

**Approach:**
- A new mytp-core remote resource `case_stl` (release 0.38.0), keyed by the work order, carries the staff calls:
  - start an upload;
  - complete it;
  - list the files.
- The portal adds a `case_stl` storage purpose and a row per file linked to the work order. The scan runs as for every upload.
- An approved in-house case shows its clean STL files on the patient file. Each download goes through `storage.service.download_url`, which logs it.

## Boundaries & Constraints

**Always:**
- Staff access follows the work-order rule (sysadmin and clinical_manager on every case, clinical_user only on the cases assigned to them; any other role gets 403), as `case_records` does.
- Staff may attach files only to a `tps_in_house` work order (`patients.service.product_category`) in an allowed stage (Decision 3). Anything else gives 409.
- Each file is scanned. Only a clean file that is not being deleted is offered or downloaded.
- The stored object's `owner` is the patient's doctor, so account erasure releases it. `uploaded_by` stays null. The staff uuid, role and time are kept on the STL row.
- An object that is started but never completed is removed by the sweep (`unclaimed_after`). A linked object stays in use.
- The doctor's download:
  - only the patient's own doctor, only on an `approved` in-house work order;
  - another doctor's patient or an erased patient gives a 404;
  - `download_url(obj, user, 'stl_download', request=request)` writes the `RemoteAccess` row before the URL is made;
  - the URL lives 5 minutes, and the download name is the object uuid plus the extension.
- No patient name or file name in URLs, answers or logs (AD-23). Remote answers are `no-store`. New strings exist in EN and ES.

**Never:**
- The admin-site screen, and the admin site's vendoring of 0.38.0 (epic-clinical-ops).
- Changes to `/storage/sign/`, `/storage/complete/`, `remote_read`/`remote_write` ordering, `access.validate`, `download_url`, or the records purpose.
- STL files on VirtuaOrtho or third-party TPS cases.
- Showing a file to the doctor before approval.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Start | clinical_manager, in-house case in an allowed stage, size ≤ 1 GiB | object uuid + presigned upload URL ≤ 15 min, STL row `uploading` | — |
| Complete | the object is in the bucket at the declared size | StoredObject created (quarantine, owner the doctor), scan queued, row lists the file as `checking` | — |
| Complete, wrong size or missing | head size differs or no object | nothing linked | 409 |
| Scan | clean / infected | `clean` / `refused` in the list | — |
| Wrong case | VirtuaOrtho case, or a stage not allowed | nothing created | 409 |
| Roles | assigned clinical_user / another / commercial_manager | allowed / 403 / 403 | 403 |
| Doctor, before approval | in-house case in `pending_approval` with clean files | no STL section | — |
| Doctor, approved | same case after `approve` | the clean files are listed; each download gives 302 to a URL and a logged row | — |
| Other doctor / erased | GET the download URL | 404, no URL | — |
| Unclaimed | started, never completed | swept after `unclaimed_after` | — |

## Decisions

- Decision (user, 2026-11-29): the bytes go straight from the staff browser to the regional bucket. The admin server makes a signed "start" write; the portal answers with a presigned single-PUT URL (≤ 15 min) bound to a new quarantine key, the size and the content type. The admin server then makes a signed "complete" write. There is no resume. Each region's `STORAGE_CORS_ORIGINS` gains the admin origin when the admin screen ships.
- Decision (user, 2026-11-29): several files per work order, any type, up to 1 GiB each.
- Decision (user, 2026-11-29): staff may attach in `in_development`, `pending_review`, `pending_approval` and `approved`.
- Decision (user, 2026-11-29): the files stay until the patient or the account is deleted, with no job. A deferred-work note tells 10.7 (patient deletion) to delete them too.
- Decision (user, 2026-11-29): staff may remove a file with a `remove` write. It goes through `storage.service.delete(obj, None, patient.code)` (trace actor `system`), and the row keeps the removing staff uuid and time.
- Decision (user, 2026-11-29): the plan is kept whole (about 2,400 tokens), core release included.
- Delegation (user, 2026-11-29): as for the earlier stories of this epic — push the branches and open the PRs (mytp-core first, then the portal), merge after the user says "merge" (core first, then wait for the 0.38.0 auto-tag), run the staging checks on dev and admindev over SSH, push the completion commit to master.

</frozen-after-approval>

## Code Map

- `records/service.py` (10.5/10.6) -- the pattern for the purpose (`register` `:108`, `can_download`, `in_use`, `_delete` `:115`) and for a staff write under locks (`mark_uploaded` `:205`: lock the work order, then the row; check the version; bump `version` with no stage change or event; `NotMarkable` → 409).
- `integration/case_records.py` -- `load`/`version`/`assignee`/`build`/`read_build`/`update`; `object_id` is the work order's UUID. Copy it as `integration/case_stl.py`. `integration/views.py:211` `remote_case_records` (`@signed_endpoint`, GET → `remote_read`, POST → `remote_write`; `AccessRecordFailed`/`NotConfigured` → 503). `integration/urls.py:18`. The actor is `subscriptions.service.admin_actor(...)`.
- `integration/remote.py:215` -- the 16 KiB write cap and the closed `RemoteWriteRequest`. Leave them unchanged. "start" and "complete" are `changes` of the write (`{"start_upload": {size, content_type}}`, `{"complete_upload": "<uuid>"}`), and the start's URL comes back in the write's answer. A replay of the same key gets the stored answer and its URL, which expires after 15 minutes; this is the one exception to 10.6's "a write's answer carries no URL".
- `storage/s3.py` -- `new_object_id`, `quarantine_key`, `head_size`, `SIGNED_URL_EXPIRES`. `presign_operation` signs multipart operations only. Add a `presign_put(key, size, content_type)` that signs `put_object` with `ContentLength` and `ContentType`.
- `storage/views.py:173` `complete` -- how a `StoredObject` is created and the scan enqueued after commit. Reuse its steps, not the view.
- `storage/service.py:89` `download_url` -- doctor download, logged, 5 min, `download_filename`. `patients/views.py:248` `patient_portrait` -- the view to copy (`_own_patient`, `Http404` on `DownloadRefused`/`NotConfigured`), with a reason code `stl_download`.
- `storage/purposes.py:73` -- `register(..., unclaimed_after=, in_use=)`.
- `patients/slots.py` -- `CASE_ACTIONS` holds `case_records` and `case_approval`. Add `case_stl` from its app's `ready()`. `records.service.statuses(patient)` is the model for listing every work order of the patient, approved ones included. `patients/service.py:307` `product_category`. `catalogue.models.Product.TPS_IN_HOUSE`.
- `accounts/erasure.py:158` `_release_stored_objects` -- covers the objects by `owner`.
- `../mytp-core` (0.37.0 → 0.38.0) -- `access.py:137-151` (`CASE_RECORDS` rule to copy), `contracts/remote.py:175-199` (data model and `RESOURCE_READERS`) and `:330-349` (changes and `RESOURCE_WRITERS`), `contracts/__init__.py:128,180`, `schemas/remote_case_stl*.json`, README, `tests/test_case_records.py` as the template. Bump the pyproject version, then vendor with `scripts/vendor-mytp-core.sh`.
- Tests to copy: `integration/tests/test_remote_case_records.py`, `records/tests/test_records.py`, `approvals/tests/`; `conftest.py` `fake_bucket`, `stubber`, `fake_clamd`.

## Tasks & Acceptance

**Execution:**
- [ ] `../mytp-core` (branch `feat/10-9-stl-files`) -- `access.CASE_STL`, a reader (`files`: object uuid, state, size, attached_at; `upload`: object uuid, url, expires_at when just started), changes (`start_upload` | `complete_upload` | `remove`, exactly one), schemas, tests, 0.38.0. Do not tag.
- [ ] `stl/` (new app: `apps.py`, `models.py` `CaseStlFile`, migration, `service.py`, `views.py`, `urls.py`, `templates/stl/_case_stl.html`, `tests/`) -- the purpose, `start`/`complete`/`remove`, the approved-files list and the slot, and the download view `patients/<code>/stl/<uuid>/`. Register it in `INSTALLED_APPS`, `pytest.ini` and the urls.
- [ ] `storage/s3.py` -- `presign_put`.
- [ ] `integration/case_stl.py`, `integration/views.py`, `integration/urls.py` -- the `remote/case-stl` route.
- [ ] `vendor/`, `requirements.txt`, `integration/tests/test_vendored_core.py` -- core 0.38.0.
- [ ] `locale/es/LC_MESSAGES/django.po` -- new strings, then `compilemessages`. `assets/css/site.css` -- `@source` for `stl/templates`.
- [ ] `deferred-work.md` -- 10.7 must delete STL objects (Decision 4). `deploy/README.md` -- the admin origin in `STORAGE_CORS_ORIGINS` when the admin screen ships.
- [ ] Tests -- one per matrix row, the AD-23 log check, the sweep keeping a linked file.

**Acceptance Criteria:**
- Given an in-house case on dev, when admindev makes signed start, PUT and complete calls, then the file is scanned clean and listed, and the doctor sees it only after approving the case.
- Given an approved case, when the doctor downloads the file, then a `RemoteAccess` row (actor doctor, reason `stl_download`) exists, and another doctor gets a 404.

## Verification

**Commands:**
- Portal, from the repo root with the sandbox off: `export FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" DATABASE_URL="sqlite:///$TMPDIR/s109.sqlite3"`, then `../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line` -- expected: 0 failures besides the known WeasyPrint ones. Also run `makemigrations --check --dry-run` (expected: no changes) and `compilemessages`.
- Core, from `../mytp-core`: `../.venv/bin/python -m pytest -q` -- expected: all pass.
- Row locks: `select_for_update` with `select_related` on a nullable FK fails only on PostgreSQL. Use `of=('self',)`.

## Implementation Notes

- mytp-core 0.38.0 on branch `feat/10-9-stl-files` (ac78ef9, then 78972ed and a test fix; not tagged):
  - `access.CASE_STL` mirrors `CASE_RECORDS`.
  - `CaseStlData` (`files`, `upload`), `CaseStlChanges` (exactly one of `start_upload` {size, content_type, optional `extension` `^[a-z0-9]{1,10}$`}, `complete_upload`, `remove`), plus the schemas.
  - `access.validate` requires a writable name to be among a role's fields. So the three write names are fields, and the answer carries them as null.
  - The vendored wheel was built from a throwaway local tag. Re-vendor it from the real `v0.38.0` tag after the core merge.
- New portal app `stl`:
  - `CaseStlFile`: its id is the staff-facing `object_id`. It holds the size, the type and the extension, and the `started_by_*`, `completed_by_*` and `removed_by_*` uuid and role, with `attached_at` and `removed_at`.
  - The `case_stl` purpose: upload refused to every portal user; download only by the doctor, on an approved in-house case, for a file not removed.
  - `start`, `complete`, `remove`, `staff_files` and `approved_cases` in `stl/service.py`.
  - The slot, and the download at `patients/<code>/stl/<uuid>/`.
- The upload key is not the scanned key. The presigned PUT names `quarantine/<row id>`. At `complete`, the portal heads that key and checks the size, then copies it server-side to `quarantine/<new object uuid>` and creates the `StoredObject` with that uuid (owner the doctor, `uploaded_by` null). It then enqueues the scan and deletes the upload key on commit. A later PUT to the upload key lands on a key with no `StoredObject` row, so the orphan sweep removes it after a day.
- Only `complete` and `remove` raise the work order's version. `start` leaves it, so that uploads can run in parallel.
- A service refusal answers 409 `stale_version` with the current version. A site without the bucket, or a failed bucket read or copy, answers 503 `unavailable`.
- "Uploading" means `attached_at IS NULL`. A row started and never completed is not listed, and the next `start` drops it after a day; its bytes go with the orphan sweep. `remove` checks only the version and the in-house category, with no stage limit (Decision 5).
- An empty declared type becomes `application/octet-stream`, which the browser must then send. The download name is `<object uuid>.<extension>`: the given extension, else one from the type map, else none.
- `storage/s3.py` `presign_put` signs `ContentLength` and `ContentType` for 15 minutes.
- Verification (after the review fixes): portal suite 4928 passed, 17 skipped, 11 failed (the known local WeasyPrint failures); `makemigrations --check` clean; core suite 1920 passed, 4 skipped.

## Plan Change Log

## Review Triage Log

Quick lens (Opus, security focus, 2026-11-29), over the portal and the mytp-core diffs. Seven findings:

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | The presigned PUT stays usable for 15 minutes (and is replayed), so a second PUT could swap unscanned bytes in between the scan's read and its copy to `clean/`, or put infected bytes back after a rejection | medium | patch | Confirmed: the PUT key was the stored object's key, and `_copy_to_clean` has no ETag condition. Fixed: the upload key is separate, `complete` copies it to a new object uuid and deletes the upload key, and a later PUT is orphan-swept. Tests added. This was routed to patch, not bad_plan: the plan's frozen intent and matrix are unchanged, and only the internal key layout moved. |
| 2 | The "Unclaimed" row: a start never completed has no `StoredObject`, so `unclaimed_after` never applies; the row stays | low | patch (test) | The bytes go with the orphan sweep (now tested). A leftover row is never listed or offered, and the next start drops it. The `unclaimed_after`/`in_use` hooks stay as a safety net. |
| 3 | The download name loses its extension for `application/octet-stream` and other types, and an empty browser type cannot start | medium | patch | Fixed: an optional `extension` in core `start_upload`, stored and used for the name; an empty type becomes `application/octet-stream`. |
| 4 | `remove` was refused outside the attach stages (cancelled, closed); Decision 5 sets no stage limit | low | patch | Fixed: `remove` checks the version and the category only. A test covers a cancelled case. |
| 5 | The staff member who completes was not recorded on the row | low | patch | Fixed: `completed_by_uuid` and `completed_by_role`, in the one unshipped migration. |
| 6 | "Uploading" was decided by `stored_object IS NULL`, so a completed file whose object was deleted elsewhere looked like an upload and was dropped as stale | low | patch | Fixed: uploading means `attached_at IS NULL`. A test covers it. |
| 7 | Test gaps: the approve flow (the test started from an approved case), and the AD-23 check only on `start` | low | patch | Added: a test from `pending_approval`, through the approve POST, to the files listed and a 302 download; and the log check across a replayed start, a wrong size, a complete and a remove. |

## Staging

- **Merge:**
  - mytp-core PR #6 → 8726471. Core CI passed, and `tag-release.yml` tagged `v0.38.0` on the merge commit.
  - Re-vendored from that tag (0254bb0): the wheel's unpacked contents are identical to the branch build, and only the zip timestamps differ.
  - Portal PR #166 → e9fa581. The PR's first CI run failed on an unrelated test, `mytp_publicsite/tests/test_home.py::test_home_loads_only_local_assets`, because the text "cdn" turned up by chance in the page. The run after the re-vendor passed (46297414061).
  - Master run 46299015904 passed (4987 passed) and deployed dev and dev-ae.
- **Checks on dev and admindev (2026-11-29)** were run over SSH with shell scripts. The signed calls came from admindev with its own key. The case was a manual in-house TPS work order 36bdc21c (SEED-TPSI-LONG-EUR) on EU-YE7YS2WX, doctor pk 30, moved to `in_development` and assigned to the test clinical user …0102.
  1. As clinical_manager: start gave 200 and a PUT URL, the PUT gave 200, and complete gave 200 (version 5 → 6). The read listed the file as `clean`, 37 bytes, after the real clamd scan. Passed.
  2. The assigned clinical_user may start. Another clinical_user got 403 `forbidden` on start and on read, and so did a commercial_manager on read. Passed.
  3. Before approval, the patient file had no STL section and the download gave 404. After `send_for_review`, `send_for_approval` and the doctor's approve POST (302, stage `approved`), the section and the link showed in `/en/` and `/es/`. The download gave 302 to the bucket with one new `RemoteAccess` row (reason `stl_download`, the stored object). Another doctor got 404. Passed.
  4. A second PUT of different bytes to the old upload URL after complete was accepted by the bucket. The stored object (a new uuid, not the upload key) still held the scanned original bytes, and the upload key is left for the orphan sweep. The remove write gave 200 (version 9 → 10), and the read then listed no files. The row keeps `removed_at` and the role clinical_manager. The object row is gone, and the trace has the patient code with actor `system`. Passed.
  5. **By eye (user), owed:** the STL section on the patient file, in EN and ES, on desktop and phone.
- **Left on dev:**
  - Work order 36bdc21c is `approved`, so it is not live. An approved in-house TPS does not unlock retainers.
  - Its removed file row is kept.
  - An `uploading` row from the clinical_user's start is kept. It was never PUT, so the next start drops it after a day.
  - The orphan upload key `quarantine/19441c26…` goes with the orphan sweep within a day.
