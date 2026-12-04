---
title: 'Treatment sequence videos'
type: 'feature'
ticket: '15'
created: '2026-12-03'
status: 'done'
baseline_revision: '9956fcd245e6d1705590b32a1bf23d06436b58bd'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-case-study-files-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Staff download the planned-sequence video from the approver's app or website. The doctor should watch it on the patient file, tied to the purchased VirtuaOrtho service.

**Approach:** Extend 11.14's `case_files` app and `case_file` resource (mytp-core 0.51.0) with a second kind, `treatment_video`, which carries a required free label ("Plan #1"). The admin work-order file gets a "Treatment sequence videos" card that reuses 11.14's upload script. The doctor's patient file lists the videos on that work order, each with its label and upload date and time, played in the page with a download link.

## Boundaries & Constraints

**Always:**
- Only on VirtuaOrtho work orders (the categories in Decisions); any other category is refused.
- Only video files (the formats in Decisions), at most 1 GiB each, several per work order.
- The label is required, 1–40 characters, plain text, escaped. It can't be edited: remove and upload again.
- No message to the doctor. A video is shown once its scan is clean, in upload order (oldest first).
- Roles, storage, deletion, CORS and AD-23 are as in 11.14.
- The player has a fallback: if the browser can't play the format, the card says so and offers the download.

**Never:**
- Transcoding or thumbnails.
- Streaming through the portal.
- Changing how case study files behave.
- The label in the admin audit or logs. It may name the patient, so it stays in the region and is read remotely.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Upload | CU assigned, VirtuaOrtho One WO, `plan1.mp4`, label "Plan #1" | clean; the doctor sees "Plan #1", the date and time, a player and a download | — |
| Not VirtuaOrtho | TPS WO | nothing created | 409 + message; the admin card isn't shown |
| Not a video | `.pdf` as a video | refused on start | 409 |
| No label | empty or over 40 characters | refused (form and core) | form error |
| Unplayable | HEVC `.mov` in Chrome | the `<video>` error shows "Can't be played in this browser" + download | — |
| Long video | seeking after 5 minutes | still plays | — |

## Decisions

- Decision (user, 2026-12-03, 4c): the VirtuaOrtho categories are `virtuaortho_one`, `virtuaortho_digitaltwin`, `odb` and `spark_on_demand`. The user's reason: otherwise Spark on demand has no place to go in the wizards.
- Decision (user, 2026-12-03, 5a): the allowed video formats are MP4 (`.mp4`), MOV (`.mov`), M4V (`.m4v`) and WebM (`.webm`), checked by extension and declared content type. A file the browser cannot play shows a "can't be played in this browser" message and the download link.
- Decision (2026-12-03): the label is required, 1–40 characters. It is stored in the region only and is never in the admin audit or logs.
- Delegation (user, 2026-12-03, 6a): full delegation, as for 11.14, built after 11.14 is merged and checked on staging.

</frozen-after-approval>

## Code Map

- **Core:** `contracts/remote.py` `CaseFile*` (11.14). Add `treatment_video` to the kinds, `label: Optional[str]` (max 40) on the file and on `StartUpload` (required when the kind is `treatment_video`, forbidden otherwise), and the allowed video content types. Bump to **0.53.0** (see Implementation Notes), with tests.
- **Portal `case_files/` (11.14):**
  - `service.start`: kind rules (category, content type, label).
  - Model: `label` (blank for case studies), with a migration.
  - The patient-file slot template gains a videos block per work order: `<video controls preload="metadata">` with the fallback and a download link.
  - `views.py`: a `play` view that answers 302 to `storage.s3.presign_download(..., inline=True)` with a longer expiry (Design Notes), and the same `download_url` access row (reason `case_video_play`); downloads use the 11.14 view.
- **Portal category:** `patients/service.py:540` `product_category`; constants in `catalogue/models.py:117-129`.
- **Admin:** `work_orders/views.py` `detail` shows the card only when `data['product_category']` is a VirtuaOrtho category. Add `_case_videos_card.html` (label input plus 11.14's `direct_upload.js`), with URLs and views. The label goes to the region and is never audited.

## Tasks & Acceptance

**Execution:**
- [x] core: the kind, label and video types; tests; 0.53.0; tag, then re-vendor.
- [x] Portal: migration, service rules, `integration/case_files.py` passing `kind` and `label`, the play view, the template with player and fallback, tests (the matrix, roles, the label escaped, a doctor of another patient gets 404).
- [x] Admin: card, views, tests (VirtuaOrtho only, the label not in the audit, CU scope).

**Acceptance Criteria:**
- Given a dev VirtuaOrtho work order on staging, when a Clinical User uploads two videos labelled "Plan #1" and "Plan #2", then the doctor sees both with their labels and upload times and plays one in the page.
- Given a TPS work order, then no videos card is shown and a direct write is refused.

## Design Notes

- The signed GET is checked when each request starts, so a 5-minute URL breaks seeking in a long video. The `play` view therefore signs an inline URL valid for 1 hour. The browser keeps the redirect target for the media element's range requests, so one play makes one access row.
- The format check uses the extension and the declared content type. Whether the browser can actually play the file shows only at play time, hence the fallback.

## Verification

**Commands:**
- core, portal and admin suites: all pass.

**Manual checks:**
- On staging: the acceptance criteria above, played in Safari and Chrome.

## Implementation Notes

- Core version: **0.53.0**, not the 0.51.0 the frozen block names. 11.14 released 0.51.0 and the colleague's 13.2 released 0.52.0 (which already includes 0.51.0); 0.53.0 is reserved for this story in `../coordination.md`. Core master is 0.52.0 at the baseline.
- Repos and branches: `feat/11-15-treatment-videos` in this repo (baseline 9956fcd2), `../mytp-core` (baseline 9e53e2ae) and `../mytp-admin` (baseline 03766309). Commit in each repo on that branch; do not push. For the vendored wheel, tag core locally `v0.53.0` and run `scripts/vendor-mytp-core.sh v0.53.0` in both apps (local tag only).
- Any new admin test path must be listed in the admin `pytest.ini` testpaths (11.6 lesson); new Spanish strings need `compilemessages -l es` before the portal suite.


## Review Triage Log

Quick lens (Opus), 2026-12-03.

| # | Finding | Verdict | Route | Evidence |
|---|---|---|---|---|
| 1 | `preload="metadata"` calls `play` on every page render: one access row per video per page view, and the 1-hour URL starts at load | medium | patch | The `<video src>` points at the `play` view, which records before signing; metadata preload fetches it at render. Fixed with `preload="none"`. |
| 2 | The fallback message also shows for an expired URL or a network error, not only an unplayable format | low | reject | With `preload="none"` (row 1) the URL is signed at play, so expiry needs an hour of playback; telling the error codes apart adds branches for a rare case. |
| 3 | Safari may re-request `play` for each range request (more than one row per play) | maybe-false | reject (staging check) | Depends on Safari's media loader; the plan's manual Safari check counts the rows after one play with seeking. |
| 4 | Inline `<script>` in the patient-file slot, the only one in the portal | low | patch | Every other portal script is a static file with `defer`; moved to a static file with a capturing `error` listener. |
| 5 | Admin detail reads `case_file` twice per VirtuaOrtho page (two logged region reads) | medium | patch | `_case_files_context` is called once per card, each with its own `remote.read`; now one read builds both cards. |
| 6 | `FILE_REFUSED` (stale version at an unchanged version) names the case-study types for a video | low | reject | Only on a stale-version refusal at an unchanged version, which the real region answers with its own message for videos; the fix needs a per-kind message parameter. |
| 7 | `videos/remove/` can remove a case study and the other way round | low | reject | Needs a crafted POST by a role that may already remove both kinds; nothing is exposed beyond that role's rights. |
| 8 | `clean_label` cuts a label over 40 characters instead of refusing it; strips Cf characters | low | patch (length) / reject (Cf) | The contract refuses > 40 first on the remote route, but the service is the region's last check; refusing is a direct correction. Cf stripping matches 11.14's `clean_name`. |
| 9 | Label shape errors are 400 `invalid_body`, not 409 `refused` | false | reject | The Code Map has the core require the label for a video and forbid it otherwise; the admin form refuses first with a message. |

Verification (2026-12-03, after the patches): core 2327 passed, 4 skipped; admin 2335 passed, 12 skipped; portal 5739 passed, 17 skipped, plus the 11 known local WeasyPrint PDF failures in `invoices/tests`. Commits: core 8fbcae6, admin d8e2d62 + 2342048, portal 5ab6fc6 + f31f988.

## Staging

- Merged on 2026-12-03:
  - core #21 → 21cad88 (tag v0.53.0);
  - admin #69 → 849e1fd;
  - portal #189 → 084651a.
  CI was green on each. Deployed to dev, dev-ae and admindev.
- Checks on 2026-12-04, run from admindev with a temporary Clinical Manager (rolled back) on the paid VirtuaOrtho One work order 3abe4788 (approved), with two 6-minute H.264 test videos:
  1. The videos card and its label input show on the VirtuaOrtho work order and not on the TPS one (00c5005d).
  2. "Plan #1" and "Plan #2" uploaded with presigned PUTs; each `complete` answered 200.
  3. A PDF sent as a video was refused (409); a direct video start on the TPS work order was refused (409, "Treatment sequence videos are only for VirtuaOrtho cases.").
  4. The admin audit held 5 rows, with no label and no file name.
- On dev, 90 s later:
  1. Both rows are `treatment_video`, clean, with their labels.
  2. The doctor's patient file lists both labels in order, with 2 players, `preload="none"` and `case-videos.js`.
  3. Loading the page wrote no `case_video_play` row.
  4. Each play answered 302 to an inline URL with `X-Amz-Expires=3600` and wrote exactly one row; a Range GET on that URL answered 206 `video/mp4`.
- By the user on 2026-12-04, by eye (passed): play in Chrome and Safari, a seek past 5 minutes, and the row count after one Safari play with seeking (triage row 3). The two videos stay on 3abe4788 (patient EU-YE7YS2WX) for that.
