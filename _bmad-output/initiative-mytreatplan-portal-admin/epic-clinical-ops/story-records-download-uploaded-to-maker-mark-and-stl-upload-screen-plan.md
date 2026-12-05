---
title: '11.4 Records download, uploaded-to-maker mark and STL upload screen'
type: 'feature'
created: '2026-12-05'
status: 'done'
baseline_revision: 'admin 69c800a, portal 87857a6, core f5a458d'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
repos: ['mytp-core', 'mytp-admin', 'mytreatplan.com']
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/epic-clinical-ops.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-staff-access-to-records-and-their-deletion-7-days-later-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-stl-files-for-approved-in-house-cases-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-access/story-fresh-code-check-for-sensitive-actions-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-case-study-files-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The portal already serves the case records to staff (10.6: a presigned link of at most 5 minutes, logged; the uploaded-to-maker mark; the hourly job that deletes records 7 days after the mark) and lets staff attach STL files to in-house cases (10.9). The admin has no screen for any of it, the download's reason is a fixed constant, and there is no third-party download link.

**Approach:** Three repos, one mytp-core release, **0.61.0** (reserved in coordination.md §1).

- **Admin, work-order file:** a **Records** card and an **STL files** card next to 11.14's case-files card.
  - Records card: state, records complete, uploaded-to-maker (by role, when), delete-after date, deleted. Buttons:
    - **Download**: a CSRF POST with a reason (decision 1a), **no fresh code** (decision 5). It reads `case_records` with the reason and redirects to the presigned URL. The request is logged (admin audit entry plus the portal's RemoteAccess rows).
    - **Mark uploaded to maker**: a confirm step, then the versioned write `{uploaded_to_maker: true}`, retried on a moved version as 11.14's `_write_file_change` does. It is not undoable, and the card says so.
  - STL card: shown only on `tps_in_house` cases. It lists the files (numbered, size, uploaded at) with Remove, has the upload through 11.14's `static/js/direct_upload.js` (any type, at most 1 GiB), and has the third-party link field (decisions 2a and 3a).
- **Core:**
  - `case_records` reads accept a staff reason (`reason_asked` plus `access_reason`, as 11.5's maker login does).
  - `case_stl` gains a `download_link` read field and a `set_link` write (an empty value clears it), validated in core.
- **Portal:**
  - The records route stores the given reason on both RemoteAccess rows (the read and the download).
  - A per-work-order link row (migration) behind `case_stl`. The doctor's STL page (10.9) shows the link beside the files; an empty link shows nothing.
  - STL `complete` moves to the background, as 11.14's `case_files` complete → finish does (deferred-work line ~330) (decision 4a).

## Boundaries & Constraints

**Always:**
- The same role rules as today's core: Sysadmin and Clinical Manager on every case, a Clinical User on assigned cases only. No change to the permission matrix.
- The download is POST only and needs only a signed-in staff session with the right role and scope. No fresh code (decision 5).
- Audit entries in the admin never hold file names, sizes or URLs. RemoteAccess never holds a value.
- The STL card follows 10.9's portal rules (in-house, its stages). The admin hides Upload where the portal would refuse.
- CORS: dev already allows admindev. Each production region's admin origin goes into the epic-eu-golive checks (11.11).

**Never:**
- Storing a records or STL file, or a presigned URL, on the admin site.
- A link that isn't https, or that carries credentials (`user:pass@`).

**Decisions (user, 2026-12-05):**
- 1a: the download reason is one of "Upload to the maker", "Specialist review", or "Other" with a text of at most 40 characters. It is stored as the RemoteAccess access reason (at most 50 characters, e.g. `other: <text>`). The list lives in core so the portal validates it.
- 2a: one third-party link per work order. The doctor sees it with the STL files once the case is approved (10.9's rule). An empty link shows nothing.
- 3a: the link must be https, at most 500 characters, with a host and no credentials. It is checked in core and in the portal service.
- 4a: STL `complete` moves to the background now, as 11.14's case files did (closes the deferred-work entry).
- 5: no additional codes, neither for the doctor nor for staff: "if a user is properly logged and authenticated then we just log the download request and allow it". The records download does not use `fresh_code_required`, and the separate Twilio Verify service (3.13) is no longer needed for it. The ticket's `unknown` is dropped and deferred-work is updated.
- Full delegation (user, 2026-12-05): push, PRs, merge after the coordination.md §3 checks, and running the staging checks.

</frozen-after-approval>

## Verification

- All three suites. `makemigrations --check` passes in the admin (no model change). The portal adds one migration (the link).
- Staging (dev + admindev), as the ticket's verify:
  1. A Clinical User assigned to a VirtuaOrtho case downloads its records with a reason and no extra code. A RemoteAccess row holds the reason.
  2. They mark the records uploaded and see the deletion date.
  3. On an in-house case they upload and remove an STL file and set a link. The doctor sees the link with the files on dev.
  4. A Clinical User not assigned to the case gets a 404/403 on every action.

## Implementation Notes

- Core 0.61.0 (local tag v0.61.0, not pushed): `CASE_RECORDS_REASONS`, `CASE_RECORDS_REASON_TEXT_MAX`, `case_records_reason(reason, text)` (stored form `upload_to_maker`, `specialist_review` or `other: <text>`, at most 47 characters); `case_stl` read field `download_link`, closed write `set_link` (https, at most 500 characters, host, no credentials; empty clears), writable by the same three roles.
- Reads of `case_records` carry `reason` and, for `other`, `reason_text` in the query. A read without `reason` answers state and dates and no URL (no download row), so the admin card can show the state; a read with a valid reason is the download. A bad reason is 404 `context` (the 11.5 pattern). Both RemoteAccess rows carry the stored reason.
- Admin audit of the download uses the existing `reveal` action (no audit migration) with change `download:<reason code>`; the typed text is never audited.
- STL `complete` is now background (`stl.tasks.finish_stl_task`, `stl.service.finish`); `CaseStlFile.failed_at` and `CaseStlLink` are in migration `stl/0002`.
- "Marked by role": core 0.61.0 adds the nullable read field `marked_by_role` to `case_records` (the portal already stores it); the admin Records card shows "marked uploaded by <Role label>, <date>".
- `reason_text` travels in the signed GET query, so it reaches the region's access logs. The admin shows "Do not type patient names or other patient data." under the field, and audits only the reason's code.
- Review fixes: `finish` (STL and case files) and `_refuse` never delete the key of an object the row is linked to; the storage sweep re-queues a lost `finish` after 15 minutes and marks the row failed (`refused`) after 2 hours; the admin STL list polls at most 30 times (5 minutes) then says to reload; the records download follows an https URL only; the STL completion has its own stale-version message.

## Review Triage Log

Quick review (Opus, security focus, 2026-12-05) of core 31bc6fa, portal 64da2de and admin 17f0db2. Fixes: core e3ff811, portal e44d222, admin e377f59.

| # | Severity | Finding | Verdict |
|---|---|---|---|
| 1 | medium | A second or overlapping `finish` run deleted `quarantine_key(new_id)` even when the row was already linked, so a clean file lost its bytes. Same in `_refuse` and in 11.14's `case_files.finish` | Patched in both services: the key is deleted only when no StoredObject has that id, and `_refuse` only acts on an unlinked, unfailed row. Tests in `stl/tests/test_finish_recovery.py` |
| 2 | low-med | A lost finish task left a row "checking" forever, and the admin polled every 10 s (each poll writes a RemoteAccess row) | Patched: `storage.sweep.recover_finishes` re-queues after 15 min and marks the row failed after 2 h. Admin polling stops after 30 polls (5 min) with "Still checking. Reload the page later" |
| 3 | low | The frozen block asks "by role", and the contract had no field | Patched: core 0.61.0 adds `marked_by_role` to the case_records read, and the Records card shows it |
| 4 | low | `reason_text` travels in the region GET query and lands in the region access logs | Kept the transport. Help text under "Other": "Do not type patient names or other patient data." |
| 5 | low | The download redirect also accepted http | Patched: https only, otherwise a message and audit outcome `bad_answer` |
| 6 | low | Link-check test gaps | Patched: `javascript:`, backslash forms, non-ASCII host, control characters, backslash-@; uppercase HTTPS accepted |
| 7 | cosmetic | A stale STL complete showed the case-file message | Patched: `STL_NOT_COMPLETE` |

Suites after the fixes and the merge of admin master (CM as specialist, #82): core 2498 passed / 4 skipped; admin 2781 passed / 13 skipped; portal 6057 passed / 17 skipped, plus the 11 known local WeasyPrint failures.

## Staging

- Merged: core #28 (56511db, tag v0.61.0 from the Tag release workflow), admin #83 (0b4ae95) and portal #198 (4a96f5f), in that order, after the coordination.md §3 checks. Both apps were re-vendored from the real tag. CI passed on every PR and on the master pushes. Deploys to admindev, dev and dev-ae succeeded, with no `deploy/` change and no re-provision.
- Checks (admindev + dev, 2026-12-05, run by me under the user's full delegation; scripts in `c114/` of session c0173291's scratchpad): ALL PASS.
  - Seed: no dev case had records, so a test records zip with no patient data went to dev case 059b37c0 (tps_branded, assigned to the active Clinical User). It went through the portal's storage and records services, the real scan (clean), attach and records complete. The case is now at processing_prescription.
  - 1. As that Clinical User, the records download with the reason "Other: staging check 11.4" redirected (302) to an https presigned URL, which served the zip. On dev, two RemoteAccess rows (`case_records` read and `stored_object` download) carry `other: staging check 11.4`.
  - 2. The mark was accepted (303), and the card shows "marked uploaded by", the role and the deletion date. Dev stores `marked_by_role = clinical_user`. The hourly job deletes the test zip 7 days later.
  - 3. As the Clinical Manager, on in-house case 36bdc21c (approved):
    - start, PUT to the bucket and complete each passed. About 90 s later the background finish and scan had made the file clean, and the admin card lists it as clean.
    - The https link was set and an http link refused.
    - The doctor's patient file on dev shows "Your STL files" with the file and the link.
    - Cleanup: the file was removed and the link cleared.
  - 4. A temporary unassigned Clinical User (rolled back) got 403 on the file, download, mark and link.
- A mistyped command started a second run of the script, which was stopped at once. The dev access log shows it made no requests.
