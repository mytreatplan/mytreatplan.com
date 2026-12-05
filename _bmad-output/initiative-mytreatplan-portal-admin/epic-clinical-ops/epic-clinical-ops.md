---
type: epic
title: "Clinical staff run cases from the admin site"
parent: initiative-mytreatplan-portal-admin
covers: [P10]
after: []
assignee: ""
risk: high
---

# Clinical staff run cases from the admin site

## Description

The Clinical area of the admin site: the clinical view of clients, patients per region, work orders, specialist calendars and availability, automatic pre-assignment with the 24 h confirmation, manual assignment, Clinical Users limited to their assignments, records download and "uploaded to maker" marking, maker-login reveal with every view logged, manual patients and manual work orders (shown to the doctor as pending payment) and clinical reports. The team calendar moved to epic-appointments (Decision 2026-12-01).

## Outcome

Clinical staff run every case without spreadsheets; the signal is a paid case on staging pre-assigned, confirmed and taken to approval from the admin site.

## Requirements

From the initiative's P10, the requirements document (admin site, Clinical) and AD-4, AD-15, AD-17, AD-21, AD-22, AD-23.

- C1 Work orders: list and file (code, dates, patient code with a link to the patient file, stage, service and maker, assignee and assignment method, doctor contact, comments: patient, work order, planning annotations); staff request the named stage moves (AD-21).
- C2 Assignment: manual assign and reassign by the Clinical Manager; automatic pre-assignment to the specialist with the first free slot and the lightest load under the Clinical Manager's preferences, firm after 24 h unless the Clinical Manager confirms or changes it first; the doctor sees Assigned only once firm.
- C3 Specialist calendars and availability: working hours, absences and limits per specialist, the source of free slots for assignment and for epic-appointments' holds.
- C4 Clinical User scope: only their assigned work orders and the clients and patients tied to them, never financial data or support tickets (AD-17).
- C5 Records: download (logged with a reason; no fresh code, decision 2026-12-05), "uploaded to maker" mark by who and when, 7-day deletion (AD-19); STL upload for in-house cases, with an optional third-party download link shown to the doctor beside the files.
- C6 Maker-login reveal: every view logged (who, when, field, case), values never logged.
- C7 Patients per region: list and file (code, names, status, the doctor's and the admin's comments, work orders with the live one highlighted), deactivation and the deletion mark.
- C8 Manual patients: region, doctor, names; created in the doctor's account after a warning; the doctor is notified.
- C9 Manual work orders: region, patient, product; created as pending payment after a warning; the doctor is notified and sees it on the dashboard.
- C10 Clinical view of clients: contact data, maker logins, observations and comments, registered patients; no financial data. The list, page, contact data and role limits are epic-sales-finance 13.11's; entry 9 adds the clinical sections.
- C11 Clinical reports.
- C12 Retainers: a paid retainers work order goes straight to Approved when the staff request the retainers from the maker (a staff move in mytp-core for that category only).
- C13 Case study files: staff upload one or more per work order (any product, at most 1 GB each); the doctor downloads them from the patient file.
- C14 Treatment sequence videos (VirtuaOrtho): staff upload one or more per work order with a free plan label; the patient file shows them with the label and upload time and plays them.

## Done when

1. A paid case is pre-assigned to the specialist with the first free slot and the lightest load; it becomes firm after 24 h, or earlier when the Clinical Manager confirms or changes it; the doctor sees "assigned" only then.
2. A Clinical User sees only their assigned work orders and the related clients and patients, without financial data.
3. Records are downloaded (logged) and marked uploaded to the maker, which starts the 7-day deletion.
4. Revealing a doctor's maker login is logged with who and when.
5. A manual work order created for an existing patient appears on the doctor's dashboard as pending payment.

## Boundaries

Staff-side case work. Not appointments (epic-appointments), not sales data (epic-sales-finance).

## References

- parent — _bmad-output/initiative-mytreatplan-portal-admin/initiative-mytreatplan-portal-admin.md, section Requirements (P10)
- reqs — ../MyTP_Reqs_Def_V1_21Oct2026_v3.docx (parent folder of the repo)
- architecture — the part-2 architecture document (bmad-architecture), once written

## Notes

- Handoff (2026-10-30, epic-ordering inception): this epic requests named stage transitions from epic-ordering's stage machine, creates manual patients and work orders through its services (entries 1 and 9), and uses its work-order events without patient data for workload figures (entry 8).
- Handoff (2026-10-30, epic-doctor-profile inception): maker logins are revealed through the service function epic-doctor-profile entry 8 exposes, called over remote reads (4.5), each view logged in the region.
- Handoff (2026-11-18, maker logins, epic-doctor-profile entry 8): the regional reveal seam is `accounts/makers_remote.py` (`RESOURCE = 'maker_login'`, `load(object_id)` by the login's UUID, `assignee(record)` which returns `None` until this epic supplies case assignments, `version(record)`, `build(record, fields)` with `username`, `password`, `maker` and `other_name`), shaped like `integration/sample.py` and tested by direct calls. This epic adds the mytp-core resource and rule, the remote route and the admin screen with a core release. Resource rule: Sysadmin and Clinical Manager for doctors in their regions; a Clinical User only for doctors with a case assigned to them (until assignments exist, a Clinical User is refused). The framework's `RemoteAccess` row records who, when, role, site, IP, resource, object and field names, never values; a reason or case id goes in `access_reason` (this epic's to add). `remote_read` calls `build(record)` with one argument and the decided fields are local to it, so this epic either changes the framework to pass the decided fields to `build` (preferred: only the requested secrets are decrypted) or wraps it as `lambda record: makers_remote.build(record, makers_remote.FIELDS)` (decrypts every field). The doctor's own reveal history is deferred (deferred-work.md).
- Handoff (2026-10-30, epic-admin-access inception): this epic applies the 'assigned only' scope for Clinical Users that epic-admin-access entry 6 defines, and uses its fresh-code check (entry 5) before patient-record downloads.
- Handoff: stage changes made here reach the portal through the remote API (epic-case-lifecycle sends the messages).
- Waits on epic 4 because: it needs remote API and client record.
- Waits on epic 6 because: it needs maker logins.
- Waits on epic 9 because: it needs work orders and pending-payment list.
- Waits on epic 10 because: it needs case stages and records.
- Handoff (2026-11-26, from epic-case-lifecycle inception): the portal adds the remote routes this epic's screens call: named stage moves (10.1), records download and "uploaded to the maker" mark (10.6), attach STL files to an in-house case (10.9; this epic builds the staff upload screen), patient deletion mark (10.7), and assignee proposal and confirmation, with the 24 h firming job in the region (10.10). The portal's notification service sends the doctor's messages.
- Inception (2026-12-01): 12 entries in tickets.toml. Tracer: 1. Lanes after 1: work orders 2 → 3 → 4 → 5; patients 6 → 7 → 8.
- Decision (user, 2026-12-01, 1a): the work-order list is local. The admin's WorkloadEntry gains the assignee, the patient code (code only, never names) and the doctor's client uid from the work_order events, so lists, the Clinical User scope and the load per specialist work without remote calls. The file is read remotely.
- Decision (user, 2026-12-01, 2a): patients stay in the region. The admin reads a remote list per region (mytp-core list resource and portal route, no-store); no admin mirror.
- Decision (user, 2026-12-01, 3a): pre-assignment picks the eligible specialist with the earliest free hour at least 72 h ahead (the first call), ties broken by the fewest live cases, skipping absent ones and those at their maximum of live cases. The Clinical Manager sets the preferences: eligible specialists per product category and the maximum of live cases per specialist.
- Decision (user, 2026-12-01, 4a): a proposal is made automatically when the admin site receives work_order.stage_changed to pending_assignment, plus a 15-minute sweep for cases missed, plus a manual Propose button on the work-order file.
- Decision (user, 2026-12-01, 5a): the team calendar (the department's appointments) moves to epic-appointments, where appointments exist. This epic builds only the specialists' availability.
- Decision (user, 2026-12-01, 6a): the clinical reports are live cases per stage and per specialist, cases assigned per specialist per month, average days per stage, and proposals not yet firm. Each has a CSV export with no patient data.
- Decision (user, 2026-12-01, 7a): this epic builds the admin clients list and client file without financial data. epic-sales-finance later adds the sales and financial parts to the same screens.
- Decision (user, 2026-12-01, after the meeting with epic-sales-finance's owner; supersedes 7a): one clients list and client page for every role, built by epic-sales-finance 13.11, including every role's limit (the Commercial Regional Manager's home region and the Clinical User's clients of their assigned live work orders) and hiding the financial sections from clinical roles. Entry 9 shrinks to adding the maker logins (with entry 5's reveal), the observations and comments and the registered patients to 13.11's page, and waits on 13.11. Epic-sales-finance waits on this epic for entry 7 only, so there is no cycle.
- Decision (user, 2026-12-01, 8a): a third-party TPS case (tps_branded) in Pending approval reaches Approved through a staff approve move in mytp-core, allowed for that category only; built in entry 1 (deferred-work entry settled).
- Decision (user, 2026-12-01, after epic-sales-finance's handoff 16c1d6d): the retainers staff move is a new entry 13 (after 1, before the production checks).
- Decision (user, 2026-12-01, stakeholder meeting; answers 1a, 2a, 3a, 4b, 5 1 GB, 6a, no): the STL page shows the files and the third-party link together when both are set (entry 3, in-house TPS only for now); case study files are offered for every product category although VirtuaOrtho uses them first, included at no charge, several per work order, at most 1 GB each (entry 14); treatment sequence videos are several per work order, each with a free label for the approver's plan number and its upload date and time, at most 1 GB, any common video format, played in the patient file (entry 15); no message to the doctor on an upload. Assumption: the doctor sees both as soon as they are uploaded (question 7 not answered).
- Decision (user, 2026-12-01, 9): the user creates the separate Twilio Verify service for step-up codes before entry 4 is checked on staging (hitl on 4).
- Assumption (2026-12-01): the admin comment fields (patient admin comment, work-order comment, planning annotations) are stored in the region with the patient data and written over the remote API: the work-order ones in entry 1, the patient one in entry 6.
- Sequencing: entries 1 and 5 (and 6 if it needs a list resource) release mytp-core; the admin site vendors 0.39.0 today and must move to the newest tag. Check colleagues' open core PRs before each release.
- Handoff to epic-sales-finance: entry 7 provides the manual-patient remote write its manual orders need; entry 9 adds its clinical sections to epic-sales-finance 13.11's clients page (decision superseding 7a).
- Handoff (2026-12-01, from epic-sales-finance inception; user decision): there is one clients list and client page for every role, built by epic-sales-finance entry 11 (13.11) first, including the Clinical User's assigned-only scope (from 11.1's WorkloadEntry). 11.9 shrinks to adding its clinical sections (contact data shown to clinical roles, maker logins with 5's reveal, observations and comments, registered patients) to that page, and gains `after = ["13.11"]`; the initiative's breakdown needs that cross-epic `after` too. Also (user): a retainers work order goes straight to approved when staff request the retainers from the maker (no planning, no other stages): it needs a staff move in mytp-core like 11.1's tps_branded approve; epic-sales-finance's cancel rule ("cancel only lines whose case is not approved") relies on it.
- Decision (user, 2026-12-05, planning 11.4; supersedes the 2026-11-01 handoff's fresh-code check and decision 9): no additional codes for the records download, neither for the doctor nor for staff. A properly signed-in staff user with the right role and scope downloads after giving a reason, and the request is logged. 11.4 is no longer hitl, and the separate Twilio Verify service is not needed for it.
- Decision (user, 2026-12-05, planning 11.9): "observations & comments" is the client's free comments field from the requirements (Sales → Client details). It is one field stored in the client's region, read by everyone who opens the client page and written by Sysadmin, Clinical Manager, Clinical User (their clients) and the commercial roles. The maker logins get a per-client list with a reveal logged against a live case. The patients list filters core's `PatientQuery` by `client_uid`. Core 0.61.0 is 11.4's and 0.62.0 is 11.9's.
- Decision (user, 2026-12-05, new entries 16 and 17): (16) a doctor search by part of a name, an email or a phone number, within the chosen region, in New patient, the clients list (filters in three rows: active, subscription level, Tax/VAT id; then the date range; then the name search) and the patients list (a Doctor column and a doctor filter; no sorting by doctor name, as names are encrypted in the region); no patient creation inside the New work order wizard, only a link to New patient. (17) supersedes 11.7's and 11.8's decision 2a: Clinical Users also create patients and manual work orders, for any active doctor of the chosen region, and a work order they create is assigned to them at once; staff may assign or reassign any case in Pending payment (manual or doctor-started); an assigned unpaid case is worked normally except the approval, which waits for the payment; on payment a case with a specialist goes straight on (no automatic proposal) and the specialist gets an admin inbox notice; a Clinical User still sees patients only through their cases (after creating a patient they are offered "New work order for this patient").
