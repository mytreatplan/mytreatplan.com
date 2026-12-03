---
title: 'Case study files'
type: 'feature'
ticket: '14'
created: '2026-12-03'
status: 'done'
baseline_revision: '6b61869e261a6a0b77589dc5a2bdf22db91f06bd'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 1
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-stl-files-for-approved-in-house-cases-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Staff produce a case study (a PDF, a deck, or an archive with documents and videos) for a case, and today they have no way to hand it to the doctor on the platform.

**Approach:** Copy 10.9's STL flow (start → presigned single PUT → complete → scan; remove) into a new portal app `case_files` and a new mytp-core resource `case_file` (0.50.0). Build the admin site's first browser-to-bucket upload: a "Case study files" card on the work-order file with a reusable upload script that 11.4 and 11.15 can use. The doctor downloads the clean files from the patient file, on that work order. Riskiest part: 1 GB uploads and scans. OVH takes a single PUT up to 5 GiB, so no multipart is needed. But the scan of a large or deeply nested archive can come back `unscannable`, and the file is then refused.

## Boundaries & Constraints

**Always:**
- Any product category.
- Several files per work order, at most 1 GiB each (`storage.purposes.MAX_SCANNED_SIZE`).
- No charge and no message to the doctor.
- Roles as `case_stl`: Sysadmin and Clinical Manager on every work order, Clinical User on assigned ones only, everyone else 403.
- Every file is virus-scanned. Only `clean` files reach the doctor. Doctor downloads give a 302 to a 5-minute signed URL, with a `RemoteAccess` row (reason `case_file_download`).
- The stored object's owner is the doctor, so account erasure removes the files. Patient deletion (10.7 `_queue_file_deletions`) gains the new rows, and writes are refused while the patient is marked for deletion.
- AD-23: the admin DB, audit and logs hold UUIDs, sizes and states only.
- Each region's `STORAGE_CORS_ORIGINS` gains the admin origin (documented in `deploy/README.md`, applied on dev with `storage_bucket --apply`).
- The model has a `kind` field (`case_study` only for now) so that 11.15 adds videos to the same app and resource.

**Never:**
- Multipart or resumable uploads.
- Changing `/storage/sign/`, `/storage/complete/`, the `case_stl` or `case_records` purposes, or 10.9's rules.
- A doctor upload or remove.
- Building the 11.4 STL screen. Only the upload script is made reusable.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Upload | CM, paid WO, 500 MB zip | start → PUT → complete; the card shows "checking", then "clean" | — |
| Too large | 1.1 GiB | refused in the browser and by the region on start | 409, a message on the card |
| Wrong size | completed object's size ≠ declared | nothing linked | 409 |
| Unscannable / infected | scan outcome | "refused", never offered to the doctor | — |
| Stage | WO in `pending_payment` or `cancelled` | nothing created | 409 + message |
| Roles | assigned CU / other CU / CM | allowed / 403 / allowed | 403 |
| Doctor | patient file, clean files | listed on that work order; download 302 + a `RemoteAccess` row | another doctor gets 404 |
| Remove | staff remove | object deleted, no longer offered; the row keeps who and when | — |
| Unclaimed | start, never completed | swept after `unclaimed_after` | — |

## Decisions

- Decision (user, 2026-12-03, 1a): the allowed file types are PDF, PowerPoint (`.ppt`, `.pptx`), Keynote (`.key`), Word (`.doc`, `.docx`), ZIP (`.zip`), MP4 (`.mp4`) and MOV (`.mov`). The admin form and the region both check the extension and the declared content type. Any other type is refused with 409 and a message.
- Decision (user, 2026-12-03, 2a): uploads are allowed once the work order is paid, in any stage except `pending_payment` and `cancelled`, so `approved` and `closed` are included. Removing a file is allowed in any stage.
- Decision (user, 2026-12-03, 3a): the original file name is kept, at most 255 characters with path parts and control characters removed. It is stored in the region only, shown to staff (read remotely) and to the doctor, and used as the download filename. It is never in the admin DB, audit, logs, URLs or the presigned key.
- Decision (2026-12-03, from the investigation): OVH accepts a single PUT up to 5 GiB, so 1 GiB fits in one PUT and there is no multipart. An archive the scanner cannot check fully (`unscannable`/`limit_exceeded`) is refused. The doctor sees a file once its scan is clean.
- Decision (user, 2026-12-03): the plan is kept whole (about 1,900 tokens).
- Delegation (user, 2026-12-03, 6a): full delegation, chained 11.14 then 11.15. That covers pushing the branches and opening the PRs (core, then admin, then portal), merging once CI is green, waiting for the core auto-tag and re-vendoring, adding the admin origin to dev's `STORAGE_CORS_ORIGINS` and running `storage_bucket --apply` over SSH, the staging checks, and the completion commit on master.

</frozen-after-approval>

## Code Map

- **Core `../mytp-core/mytp_core/`:**
  - `access.py:188-192,322-330` `CASE_STL` and its rules. Add `CASE_FILE` the same way.
  - `contracts/remote.py:262-296,738-760` `CaseStl*`. Copy into `CaseFile`/`CaseFileUpload`/`CaseFileData`/`CaseFileChanges`, with `kind` in the file and in `StartUpload`. The file and the start carry `kind` and `name` (max 255); the start is a new `CaseFileStart`, so `StartUpload` stays as it is. Add the allowed content types.
  - Registration at `:554`, `:894` and in `contracts/__init__.py:133,198`.
  - Tests: copy `tests/test_case_stl.py`. Bump to 0.50.0 in pyproject, `__init__` and README.
- **Portal storage:** `storage/s3.py` (`presign_put` :270, `head_size`, `copy_object`, `delete_keys`, `presign_download`), `storage/service.py` (`download_url`, `delete`), `storage/purposes.py` (`register`). Reuse them; don't change them.
- **Portal `stl/` app (pattern):** `models.py`, `service.py` (`start` :158, `complete` :225, `remove` :284, `_lock` :135, `state_of`, `staff_files`), `apps.py` (purpose and slot registration), `views.py` `download`, `urls.py`, `templates/stl/_case_stl.html`. Copy them as the new `case_files/`. Every category; no in-house or approved check.
- **Portal integration:** `integration/case_stl.py` (pattern for `integration/case_files.py`), `integration/views.py:282` `remote_case_stl` (copy it), `integration/urls.py`. 503 when the bucket fails.
- **Portal patient file:** `patients/slots.py` and the `case_actions` slot, rendered at `patients/templates/patients/patient.html:49`; the services list is `patients/views.py` `_services_of` (~:130).
- **Portal deletion:** `patients/service.py:1072` `_queue_file_deletions` and `:1098` `_drop_upload_keys`; add `CaseFile` to both. `accounts/erasure.py:159` already covers files owned by the doctor.
- **Portal settings and docs:** `mytreatplan/settings.py:98` `STORAGE_CORS_ORIGINS`; `deploy/README.md` ~1867-1880, where "the admin site shows no files" becomes the admin origin note.
- **Admin `../mytp-admin/work_orders/`:**
  - `views.py`: `detail` :242 (add the read of `case-files?id=` to the context, like `reveal_form` at :271), `_entry` :117 (the CU scope), `_send` :318 and `_audit` :295. Add a `_audit_case_file` like `_audit_reveal` :488.
  - `urls.py` `_ONE + 'files/…'`.
  - `templates/work_orders/detail.html`: the new card after Planning notes, in `_case_files_card.html`.
- **Admin client:** `interface/remote.py` `read` :159, `write` :258.
- **Admin static (new):** `static/js/direct_upload.js`, an XHR PUT with a progress bar. Its calls are start (server → region) → PUT → complete (server → region), then an htmx refresh of the card. Generic: it takes the start, complete and card URLs from data attributes.

## Tasks & Acceptance

**Execution:**
- [ ] core: the `case_file` resource, rule, contracts and tests; 0.50.0. Merge, wait for the auto-tag, re-vendor both apps.
- [ ] `case_files/` (portal app): the model (`work_order` FK CASCADE, `kind`, the stored object, size, content type, original name, started/completed/removed uuid+role+time), migration, service, purpose, slot, download view and URLs, template, tests that copy `stl/tests`.
- [ ] `integration/case_files.py` plus the view and URL. Tests for each matrix row and each role.
- [ ] `patients/service.py`: deletion coverage, with a test that deleting a patient queues the case files.
- [ ] Admin: views, URLs, card, `direct_upload.js`, a new audit action if needed (`audit` migration), and tests (roles, the 403 before any call, audit holding no names). Add the new test paths to `pytest.ini` if a new app is created.
- [ ] `deploy/README.md` and the dev region's `STORAGE_CORS_ORIGINS` (staging step).

**Acceptance Criteria:**
- Given a dev work order on staging, when a Clinical User assigned to it uploads a PDF and a 500 MB archive from admindev, then both become clean and the doctor downloads both from the patient file on dev.
- Given a removed file, then the doctor no longer sees it and its link answers 404.
- Given a 1.1 GiB file, then it is refused, both before the upload and by the region.
- Given the admin audit after these steps, then it holds no file names, patient names or URLs.

## Design Notes

- The presigned URL is the only URL in a write answer (as in 10.9). The admin passes it to the browser and never stores or logs it.
- For a near-1 GB PUT, 15 minutes needs about 9 Mbit/s up. If staff are on slower links, the expiry could be longer; 10.9 keeps 15 minutes, and this plan does too.
- `storage/tasks.py` `_read_quarantined` reads the whole object into memory (up to 1 GiB) before the scan. The staging check with the 500 MB archive shows whether the worker copes. If it doesn't, stop and report it rather than patch the scanner here.

## Verification

**Commands:**
- core `pytest`, portal suite (`local-dev-notes`), admin suite: all pass.

**Manual checks:**
- On staging: the acceptance criteria above. A RemoteAccess row is written for each doctor download, and `storage_bucket --apply` shows the admin origin.

## Implementation Notes

- Branch `feat/11-14-case-study-files` in all three repos. Baselines: portal 6b61869e261a6a0b77589dc5a2bdf22db91f06bd, mytp-admin 32a78196bd1be939536c516c042e168632d2ce21, mytp-core c4ae217569e5f19c39910f369f9c694376658357. Repos: core `../mytp-core`, admin `../mytp-admin`. Vendor the core wheel into both apps from a local `v0.50.0` tag with `MYTP_CORE_REPO=../mytp-core scripts/vendor-mytp-core.sh v0.50.0` (do not push).
- (orchestrator) mytp-core 0.50.0 had already been taken by 13.4 (sale-order refund, core #18 c4ae217), so this release is **0.51.0**. 11.15 becomes 0.52.0. Taking core master brings 13.4's writable `sale_order` refund fields into both apps. The portal's `integration/sale_orders.py` answers them as null, and the fakes and tests are updated, until 13.4's own portal/admin work fills them.

## Plan Change Log

- 2026-12-03, review finding 3 (bad_plan): the plan did not say that `complete` must not do the 1 GiB server-side copy inside the remote write. The admin's signed POST times out after 3 s (`EXTERNAL_CHECK_TIMEOUT`) and gunicorn after 30 s, so a large complete looks failed on the admin and can be rolled back in the region.
  - **Amendment:** `complete` checks the size (HEAD), marks the row completed and queues a background task, then answers at once with the row `checking`. The task copies to the new object UUID with the Content-Disposition and Content-Type set as object metadata, HEADs the copy, creates the `StoredObject` (owner the doctor), queues the scan and drops the upload key. A failed copy leaves the row refused.
  - **Known-bad state avoided:** an admin "upload failed" for a file the region kept, or a region rollback after the bytes are in the bucket.
  - **KEEP:** everything else in the diff (app, contracts, roles, admin card and JS, deletion coverage, tests). Applied as a targeted change by the same implementer rather than a full re-derivation, because the rest of the diff passed review.

## Review Triage Log

Pass 1 (quick lens, opus): 10 findings → high 2, medium 3, low 3, false 0, rejected 2.

| # | Finding | Verdict | Route | Evidence / action |
|---|---|---|---|---|
| 1 | Original name in the presigned GET's `response-content-disposition` query (302 Location, history, bucket logs) | high | patch | Confirmed in `presign_download(filename=…)`; breaks decision 3a ("never in URLs"). Fix: the name goes in object metadata at the copy; downloads are presigned without it; revert `download_url(filename=)` and the `presign_download` change. |
| 2 | `storage/` helpers changed despite "reuse, don't change" | high | patch | Same root cause as 1; fixed by the same revert. `content_disposition` is kept for the metadata. |
| 3 | `complete` copies up to 1 GiB synchronously; the admin times out at 3 s, gunicorn at 30 s | high | bad_plan (targeted) | `EXTERNAL_CHECK_TIMEOUT` default 3 (`mytp_admin/settings.py:146`, used by `mytp_core.interface._signed_call`); `--timeout 30` in `deploy/systemd/gunicorn.service.template`. Plan amended (Change Log); 10.9's STL complete has the same latent issue (deferred). |
| 4 | A wrong type or an oversize start answers 400 from the contract, not 409 | medium | patch | `CaseFileStart` validates in core, so `invalid_body` comes before the service. The matrix asks for 409 + message: the contract keeps the shape only and the service refuses with the `refused` code and a message. |
| 5 | The card's 10 s poll swaps the element that runs an upload | medium | patch | `hx-trigger="every 10s"` with `outerHTML` on the `data-direct-upload` root. Fix: poll only the file list. |
| 6 | `kind: Literal['case_study']` in the read model breaks an older admin when 11.15 adds videos | medium | patch | `_checked` validates the answer, so it would raise `bad_answer`. Read model: `kind` as a bounded string; the start keeps the strict list. |
| 7 | Core is 0.51.0, not 0.50.0 | — | reject | 0.50.0 was taken by 13.4. Recorded in Implementation Notes; no code fix. |
| 8 | A started-never-completed row stays until the next start on that work order | low | reject | The bucket key is swept; the row is dropped by the next start after 1 day (`STALE_UPLOAD_AFTER`), as in 10.9; it has no object. The fix would add a sweep. |
| 9 | A wrong size at completion shows the start's "check the type and size" message | low | patch | Direct correction: a completion message of its own. |
| 10 | `_drop_upload_keys` docstring still says STL rows only | low | patch | Docstring fix. |
- Full suites after the review patches (local, SQLite): core 2311 passed and 4 skipped; admin 2223 passed and 12 skipped; portal 5596 passed and 17 skipped, plus 11 failed, all of them the known local WeasyPrint failures in `invoices/tests`. `makemigrations --check` is clean.

## Staging

- Merged on 2026-12-03:
  - core #19 → f273c64 (tag v0.51.0);
  - admin #67 → 2654054 (after merging 13.4's master: real refund fields kept, the null placeholders dropped);
  - portal #186 → 3bc8e95;
  - follow-up portal #188 → b79e069 (ClamAV `MaxScanSize` 2100M; the user chose "raise the scan limit").
  CI was green on each. Deployed to dev, dev-ae and admindev, and dev was re-provisioned for clamd.
- Dev: `STORAGE_CORS_ORIGINS` now includes `https://admindev.mytpdso.com`, and `storage_bucket --apply` shows both origins.
- Checks run from admindev with a temporary Clinical Manager (rolled back) on a paid VirtuaOrtho One work order (3abe4788, approved):
  1. A 125-byte PDF and a 500 MB ZIP (one 500 MB file inside) were uploaded with presigned single PUTs (18 s for 500 MB). Each `complete` answered in ≤ 0.7 s, and the copy and scan ran in the background.
  2. A 1.1 GiB start was refused by the form (409) before any region call.
  3. The admin audit held 4 rows, with no file names and no URLs.
  4. The doctor saw both clean files on the patient file. Each download was a 302 with no name and no `response-content-disposition` in the URL, plus one `RemoteAccess` row.
  5. Removal: the four test files were removed; the doctor no longer sees them and the download answers 404.
- Before #188 the 500 MB ZIP was refused (`Heuristics.Limits.Exceeded.MaxScanSize` at 1025M, because the scan counts the archive and what it unpacks). After it, the same file scanned clean in about 2.5 minutes, with the host's memory fine.
- Not checked: a browser drive of `direct_upload.js` (CORS was confirmed by the bucket rule only); a Clinical User on an assigned case (covered by tests); the Spanish strings by eye.
