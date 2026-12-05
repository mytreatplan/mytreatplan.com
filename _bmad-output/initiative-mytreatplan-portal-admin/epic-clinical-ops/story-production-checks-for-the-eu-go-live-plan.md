---
title: 'Production checks for the EU go-live (epic-clinical-ops)'
type: 'chore'
ticket: '11'
created: '2026-12-05'
status: 'draft'
baseline_revision: 'e6b329d'
route: 'oneshot'
route_source: 'auto'
risk: 'low'
review: 'quick'
review_source: 'pinned'
lenses_ran: []
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** epic-eu-golive's Done when 3 has no production checks for epic-clinical-ops: the work-order list and file, pre-assignment and its 24 h firming (with the Clinical Manager as a specialist), the Clinical User's scope, records download and the 7-day deletion, the STL screen, the maker-login reveal, patients per region, manual patients and work orders, the clinical sections of the client page, the clinical reports, retainers, case study files and treatment videos (epic-clinical-ops Done when 1–5 and requirements C1–C14).

**Approach:** Add a sub-list "epic-clinical-ops (entry 11)" under Done when 3 of `epic-eu-golive/epic-eu-golive.md`, after the last sub-list (epic-subscriptions', which ends with 3az and its After line), in the same form: header, Before, lettered checks from 3ba to 3bm, After. One runnable check per Done when item (1–5) and per requirement C1–C14, on production `portal-eu` and `admin`, now through the admin site's staff screens (epic-case-lifecycle's checks had to use signed calls from a shell). Add to epic-eu-golive's Notes one Decision line; add one Notes line to epic-clinical-ops; the test doctor's erasure (3x, in its text, in 3z's After line and in each earlier After line that names the checks it waits for) must also wait for 3ba–3bm. Docs only.

**Open Questions** (the user answers; option (a) is recommended; the answers become the Decisions here and in epic-eu-golive's Notes line):

1. Test data and how a case gets past payment.
   - (a) A "PRODUCTION CHECK" patient and two manual work orders (an in-house TPS and, if question 2 allows, a VirtuaOrtho One), all made by the test Clinical Manager on the admin screens `/patients/new/` and `/work-orders/new/`, the test doctor of 3k as the doctor. Nobody can pay a manual row on production, so a portal-eu shell moves each one on, as epic-case-lifecycle's 3am did (`move_work_order(wo, 'pending_assignment', wo.version, SYSTEM_ACTOR)`).
   - (b) Pay a real order by card and refund it. Slower, and epic-ordering's production checks do not exist yet.
   - (c) Only read the real cases of the first customers and skip every check that needs a write. Weaker: nothing is proven before launch.
2. The VirtuaOrtho One checks (study files, treatment videos, a VirtuaOrtho work order for the Clinical User's scope): the test doctor is back on Basic after epic-subscriptions' clean-up, and the work-order screen refuses a product the doctor's subscription does not offer.
   - (a) Run 3bl and 3bm right after epic-subscriptions' 3ay Assign and before its End now, while the test doctor has the manual special subscription, and only if that row offers a VirtuaOrtho One product (to be confirmed on the real catalogue).
   - (b) Give the test doctor a real Premium subscription by hand for the day, then back to Basic.
   - (c) Skip 3bl and 3bm until a real VirtuaOrtho case exists, and check them on the first one.
3. File sizes for the uploads (study files, videos, STL, records).
   - (a) Small real files (an STL of a few MB, a study file of about 100 MB, two short videos of a few MB), plus the 1.1 GB study-file start, which the form refuses before any upload. The 1 GB records upload was already proven by epic-case-lifecycle's 3ao.
   - (b) A real file of almost 1 GB for the study file as well (slow, and a Wi-Fi-dependent hour).
   - (c) Tiny files only; the size limit is left to the tests.
4. The waits (the 24 h firming, the 7-day records deletion) and the 15-minute jobs.
   - (a) Move the dates back in a shell (`WorkOrder.proposed_at`, `CaseRecords.marked_at`) and start each job by hand with `sudo systemctl start mytp-<site>-job@<job>` (`proposepending` on admin, `confirmassignments` and `deleterecords` on portal-eu), as epic-case-lifecycle did.
   - (b) Wait for the real timers (a full day, and 7 days), and check after.
   - (c) Skip the waits, as the staging checks already proved them.
5. The automatic proposals during the checks. They need "Proposals made as" (a Clinical Manager) and an eligibility list on the Calendars screen, and they send real emails to the test doctor.
   - (a) Set "Proposals made as" to the test Clinical Manager and the test Clinical User as the only eligible specialist for in-house TPS; leave "Proposals made as" empty again at the end (proposals off) until the real Clinical Manager sets the real list.
   - (b) Leave them as set by the checks for the go-live.
   - (c) Do not turn them on; check only the manual Propose and Confirm buttons and the firming job.
6. Clean-up order and where the documents go.
   - (a) The patient is deleted last (3bm's end: mark for deletion, move `PatientDeletion.due_at` back, `sudo systemctl start mytp-portal-eu-job@deletepatients`, as epic-case-lifecycle's 3as did), before 3x's erasure; the Clinical Manager's week and eligibility are removed; no real doctor's data is touched. One docs commit on master with this plan inside, pushed directly, no PR.
   - (b) Leave the patient for epic-appointments' checks to delete.
   - (c) As (a) but through a PR.

</frozen-after-approval>

## Code Map

- `epic-eu-golive/epic-eu-golive.md`: Done when 3 sub-lists per epic; epic-subscriptions' (entry 11) is the last, checks 3at–3az, then its After line (ends "...the last step of 3x (only after 3az)"); Notes' last Decision line is epic-subscriptions' (2026-12-01). Next label 3ba. 3x's erasure sentence (lists "epic-doctor-profile's 3aa–3ah, epic-regions' 3al, epic-case-lifecycle's 3am–3as and epic-subscriptions' 3at–3az"), 3z's After line (same list) and epic-admin-interface's After line must add "and epic-clinical-ops' 3ba–3bm" (and epic-appointments' range, see its plan).
- `epic-clinical-ops/epic-clinical-ops.md`: Done when 1–5 (1 pre-assignment and firming: 11.3; 2 Clinical User scope: 11.1, 11.6, 11.9; 3 records download, mark, 7-day deletion: 11.4; 4 maker-login reveal: 11.5; 5 manual work order on the doctor's dashboard: 11.8); requirements C1–C14 for the rest (11.2 calendars, 11.7 manual patient, 11.10 reports, 11.13 retainers, 11.14 case study files, 11.15 videos). Not in Done when but built: the Clinical Manager as a specialist (`plan-clinical-manager-as-specialist.md`, admin only).
- Admin routes (`mytp-admin/*/urls.py`, read, on the 11.9 feature branch): `/work-orders/` and `/work-orders/<uuid>/` with `move/`, `assign/`, `note/`, `propose/`, `confirm/`, `reveal/`, `files/` (start, complete, remove), `records/download/`, `records/mark/`, `stl/` (start, complete, remove, link), `videos/` (start, remove); `/work-orders/new/` and `new/create/` (manual work order); `/patients/`, `/patients/new/` and `new/create/`, `/patients/<code>/` with `comment/`, `active/`, `delete/`; `/calendars/` (specialists), `/calendars/settings/` ("Proposals made as", slot length, default maximum), `/calendars/eligibility/`, `/calendars/<uuid>/` (week, absences, maximum); `/clients/` and `/clients/<uid>/` (sections from 11.9); `/clinical-reports/` with live, assigned, days, proposals (each with `export/`). Button labels: "Propose", "Confirm", "Confirm now", "Decline", "Reveal login", "Mark uploaded to maker", "Yes, mark uploaded to the maker", "Download", "Save link", "Request retainers from the maker", "New work order", "Create the work order".
- Jobs (`deploy/jobs.conf` of each repo, read): admin `proposepending` (`propose_pending`, every 15 min; prints "Automatic proposals are off: ..." with no proposer); portal-eu `confirmassignments` (`confirm_due_assignments`, from :05 every 15 min), `deleterecords` (`delete_marked_records`, :50), `deletepatients` (`delete_marked_patients`, :40, refuses without `ARCHIVE_*`), `sweepstorage` (`sweep_storage`, :20), `dispatchoutbox` (every minute: the admin's copy of work orders and stage changes arrives within a minute). `manage.py sync_work_orders --all` (portal-eu) re-sends live work orders to the admin if a list looks empty.
- Facts from the plans' `## Staging` sections: records download needs a reason (three codes, "Other" with up to 40 characters of text), no fresh code (decision 2026-12-05), the reason goes in `RemoteAccess.access_reason`; the file scan takes about 90 s before an upload shows clean (STL, study files, videos); the work-order file's "Reveal login" needs the doctor to have saved a login for the maker of the product (3ag of epic-doctor-profile deletes its own login, so the doctor saves a new made-up one at `/en/settings/maker/`) and logs one admin audit row (no value) and one portal `RemoteAccess` row (role, four field names, `access_reason` = the work order's UUID); a Clinical User not assigned gets 403 before any region call, and a refused `RemoteAccess` row with reason `assigned`; a manual work order stays `pending_payment` and blocks the patient's deletion (`DeletionBlocked`) until it is moved on; study files and videos are served with a 302 to a short-lived link and one `RemoteAccess` row per download or play (`case_video_play`); a doctor sees a staff upload as soon as it is clean; the reports' CSVs carry no patient code and the live grid total equals the live work orders in live stages.
- Time travel and shell queries named by the staging checks: `WorkOrder.proposed_at` (24 h), `CaseRecords.marked_at` (7 days), `PatientDeletion.due_at` (48 h); the admin copy is `work_orders.WorkloadEntry` (patient code, client uid, assignee).
- Core and builds: mytp-core 0.62.0 (11.9's) on both sites; production must run it. 11.9 is in progress (this plan was written from its plan, not from its Staging).
- Model plan: `epic-case-lifecycle/story-production-checks-for-the-eu-go-live-plan.md` (entry 11), with `epic-regions`, `epic-subscriptions` and `epic-admin-interface` (same filename).

## Implementation Notes

- Oneshot: docs only (one sub-list in epic-eu-golive, one Decision line in its Notes, one Notes line in epic-clinical-ops, 3x/3z/After wording).
- Confirm 11.9's check (3bi) against its Staging once done: the section names, the Reveal button's rule (a live case logged) and the 404 for a client not tied to the Clinical User's cases are taken from its plan, not from a run.
- The 3z line of epic-eu-golive still names `hub_lookup sample`, which the code no longer accepts (see epic-appointments' plan, Implementation Notes).
- Proposed checks, in the work order's life, then the clean-up:
  - Before: platform 3f–3m, 3x up to the erasure and epic-case-lifecycle's 3am–3as pass; both sites on core 0.62.0 and re-provisioned after epic-clinical-ops' last deploy (`proposepending` timer on admin; `confirmassignments`, `deleterecords`, `deletepatients` on portal-eu); the test Clinical Manager, Clinical User and Commercial Manager exist and have signed in; the test doctor of 3k has a real mobile and email and saved a new made-up login for a maker; the operator has the files of question 3.
  - 3ba (Done when 5, C8, C9; the test Clinical Manager in a browser, then the test doctor): `/patients/new/` wizard creates "Test PRODUCTION CHECK" for the test doctor after the warning, the same confirmed post twice makes one; `/work-orders/new/` creates an in-house TPS work order (and the VirtuaOrtho One one, question 2) as pending payment after its warning; the doctor's dashboard lists the row and its email arrives (code and link, no names); the Clinical User gets 403; a product the doctor's subscription does not offer is refused; a shell move to Pending assignment (question 1).
  - 3bb (C1, work-order list and file; the test Clinical Manager): the list shows the work order (code, patient code, stage, service, assignee, doctor contact), filters and search, and the file shows the history and the comments; save a planning note and see the writer's name; a stage move offered by the file's buttons works; the Sysadmin's list shows it too.
  - 3bc (Done when 1, C2, C3, 11.2, 11.3, the Clinical Manager as a specialist; Clinical Manager, then the job): on Calendars set the test Clinical User's week (Mon–Fri 09:00–17:00), a maximum and eligibility, and "Proposals made as"; `sudo systemctl start mytp-admin-job@proposepending` proposes the specialist (label "Automatic assignment on behalf of ..."); the Clinical User's Propose and Confirm give 403; the Clinical Manager's Change with a stale version is refused; Confirm now firms it at once; for a second case, move `proposed_at` back and `sudo systemctl start mytp-portal-eu-job@confirmassignments` (journal: `1 cases assigned`); the doctor's file shows Assigned only then, one `case_assigned` email; the test Clinical Manager is offered in Assign (label "Specialist"), is assigned a case by hand, and the automatic proposal never names her.
  - 3bd (Done when 2, C4; the test Clinical User): the work-order list shows only the assigned cases; another case's `/work-orders/<uuid>/` gives 403; `/patients/` lists only the patients of assigned live cases and another patient's file gives 403; `/clients/<uid>/` of a client with no assigned live case gives 404; no financial section anywhere.
  - 3be (Done when 3, C5; the doctor uploads a small zip, the Clinical Manager moves it on, the assigned Clinical User): Download asks a reason, redirects to a short-lived https link (the zip), `RemoteAccess` rows carry the reason; "Mark uploaded to maker" and its confirmation show who, role and the deletion date; with `CaseRecords.marked_at` moved back 7 days, `sudo systemctl start mytp-portal-eu-job@deleterecords` deletes the file (question 4).
  - 3bf (C5, STL screen; the Clinical Manager, the doctor): on an approved in-house case upload an STL (start, PUT, complete; clean after about 90 s), set an https link (an http link is refused), and the doctor's file shows the file and the link; remove both.
  - 3bg (Done when 4, C6, maker-login reveal; the Clinical Manager, the unassigned Clinical User, then portal-eu): "Reveal login" shows the made-up login once, `no-store`; one admin audit row with no value; portal-eu `RemoteAccess` has one granted row (role `clinical_manager`, field names, the work order's UUID as reason) and one refused row for the unassigned Clinical User; the page source after reload holds no value; the doctor deletes the login.
  - 3bh (C7, patients per region; the Clinical Manager): `/patients/` posted search by code and by name finds the patient (no query string in the URL); the file opens, the admin comment saves with its author, deactivate and reactivate; the deletion mark is refused while the work order is live.
  - 3bi (C10, the clinical sections of the client page; the Clinical Manager, the Clinical User, the Commercial Manager): `/clients/<uid>/` of the test doctor shows Maker logins (maker, other name, saved date; Reveal with a live case logged, none without one), Comments (save, shown with last editor and time; the Commercial Manager can write it) and Patients (50 per page, link to the file); no financial section for clinical roles; the Clinical User sees them only on clients of assigned cases. Confirm against 11.9's Staging once done.
  - 3bj (C11, reports; the Clinical Manager, the Clinical User): the four reports (Live cases, Assigned per month, Average days per stage, Proposals not yet firm) answer, the live total matches the live work orders, each CSV has a `-UTC.csv` name and no patient code; the Clinical User gets 403.
  - 3bk (C12, retainers): the "Request retainers from the maker" button on a retainers case in Assigned moves it to Approved; needs a finished treatment (question 1 and 2): if no retainers case can be made, the check waits for the first real one.
  - 3bl (C13, case study files; the Clinical Manager, the doctor): upload a PDF and a study-file-sized archive (question 3), the 1.1 GB start is refused; the doctor downloads each (302, no name in the link, one `RemoteAccess` row), then the staff remove them.
  - 3bm (C14, treatment videos, then the clean-up; Clinical Manager, doctor): two videos with labels "Plan #1" and "Plan #2"; a PDF as a video and a video on the TPS case are refused; the doctor plays both (302, one `RemoteAccess` row per play, none on page load); remove them; then the clean-up of question 6.
- After: nothing remains if question 6(a): the patient, work orders and files are deleted by 3bm's end; "Proposals made as" empty again (question 5); the emails stay with the test doctor; the real catalogue and real specialists are untouched; the test users are deactivated by epic-admin-access's clean-up.
