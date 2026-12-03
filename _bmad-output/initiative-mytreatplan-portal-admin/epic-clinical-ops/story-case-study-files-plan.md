---
title: 'Case study files'
type: 'feature'
ticket: '14'
created: '2026-12-03'
status: 'ready-for-dev'
baseline_revision: ''
route: 'full'
route_source: 'auto'
risk: 'high'
review: ''
review_source: ''
lenses_ran: []
review_loop_iteration: 0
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
