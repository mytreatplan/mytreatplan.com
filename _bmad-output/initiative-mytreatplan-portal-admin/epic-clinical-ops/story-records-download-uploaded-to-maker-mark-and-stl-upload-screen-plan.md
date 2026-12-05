---
title: '11.4 Records download, uploaded-to-maker mark and STL upload screen'
type: 'feature'
created: '2026-12-05'
status: 'in-progress'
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
