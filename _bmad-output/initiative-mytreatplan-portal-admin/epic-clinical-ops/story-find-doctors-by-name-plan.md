---
title: '11.16 Find doctors by name'
type: 'feature'
ticket: '16'
created: '2026-12-05'
status: 'done'
baseline_revision: 'admin 29b6b52'
route: 'full'
route_source: 'auto'
risk: 'low'
review: 'quick'
review_source: 'pinned'
repos: ['mytp-admin']
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/epic-clinical-ops.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-manual-patient-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-manual-work-order-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-patients-per-region-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-sales-finance/story-clients-list-and-client-page-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-clinical-sections-of-the-client-page-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** staff can find a doctor only by exact email:
- the New patient wizard (11.7) looks the doctor up by exact email only (`patients/forms.py`, `vouchers.service.find_client`);
- the clients list (13.11) has no name search, because `ClientRecord` names are field-encrypted;
- the patients list (11.6) shows no doctor, so a Clinical User, who thinks in doctors rather than patients, cannot find a patient through the doctor.

**Approach:** admin only. No core release and no migration.

One reusable doctor search:
- It takes part of a name (first name or surname), an email or a phone number, within one region.
- Names are matched after decrypting the region's active `ClientRecord` rows in Python, as 9.15 does in the region.
- Email and phone also match by their existing blind indexes.
- The term travels only in POST bodies.
- Results show name, email and country, for the user to pick one.
- The search respects the user's client scope (`visible_clients`).

It is used in four places:
1. **New patient**, doctor step: the search replaces the exact-email box.
2. **Clients list**: the filters go in three rows:
   - row 1: active, subscription level, Tax/VAT id;
   - row 2: the date range;
   - row 3: the new name search.
3. **Patients list**:
   - a **Doctor** column, with the doctor's name taken from the admin's `ClientRecord` by the row's doctor uid (decrypted per row of the page);
   - a **doctor filter**: pick a doctor through the search, then list that doctor's patients through `PatientQuery.client_uid` (11.9);
   - no sorting by doctor name;
   - a Clinical User keeps 11.6's assigned-only limit.
4. **New work order** page: a "Create a new patient" link to the New patient page, for roles allowed to create patients.

## Boundaries & Constraints

**Always:**
- Search terms never go into a URL, a log, the audit or Sentry.
- Pages with doctor or patient names are `no-store`.
- The UI follows the UI rules:
  - responsive full width;
  - a select for three or more options;
  - long lists get search and paging (the doctor results are capped, with "refine your search" past the cap).

**Never:**
- A blind index or plain copy of doctors' names on the admin site.
- Patient creation inside the New work order wizard.

**Decisions (user, 2026-12-05):**
- The search takes part of a name, an email or a phone number, within the chosen region.
- New work order gets only a link to New patient.
- The clients list filters go in three rows: active, subscription level and Tax/VAT id; then the date range; then the name search.
- The patients list gets a Doctor column and a doctor filter, with no sorting by doctor name (option a).
- Full delegation (user, 2026-12-05): push, PRs, merge after the coordination.md §3 checks, and running the staging checks.

</frozen-after-approval>

## Verification

- The admin suite. There is no migration; a test checks this.
- Tests:
  - partial first-name and surname matches, case- and accent-insensitive;
  - email and phone matches;
  - region and scope limits (a Clinical User finds only clients of their assigned live cases; a Commercial Regional Manager only their regions);
  - the term never appears in a URL;
  - the cap message;
  - the Doctor column and filter, including a Clinical User filtered by a doctor seeing only assigned patients;
  - the New work order link shown only to roles that may create patients;
  - the three-row filter layout renders.
- Staging (admindev + dev):
  1. A Clinical Manager finds a dev doctor by part of their surname in New patient and creates nothing.
  2. Find the same doctor in the clients list.
  3. Find the same doctor in the patients list's doctor filter, and see the Doctor column.
  4. A Clinical User filtered by a doctor sees only their assigned patients.
  5. The New work order page links to New patient.
</content>
</invoke>

## Implementation Notes

- **Shared search:** `clients/search.py`.
  - An `@` in the term makes it an email, matched exactly by blind index.
  - Six or more digits make it a phone, matched by the `phone_index` blind index (`+` and digits; a leading 00 counts as `+`).
  - Anything else is name words, and every word must appear in the first, middle and last name. Matching ignores case and accents, after decryption over the rows in the user's scope.
  - Results are sorted by name before the cap of 25, with "refine your search" past it.
- **New patient:** step 1 is a region plus "Doctor: name, email or phone".
  - Results show name, email and country, each with a Pick button.
  - Pick posts only the region and the client uid, re-checked by `check_client` and `visible_clients` at every step.
- **Clients list:** `clients/templates/clients/list.html` lays the filters out in three rows:
  - row 1: active, subscription level, Tax/VAT id (not for clinical roles) and the home region;
  - row 2: the date range;
  - row 3: the name search, then the existing exact-email filter.

  Any other field is rendered after row 3, with a guard test.
- **Patients list:**
  - The Doctor column comes from the admin's `WorkloadEntry.client_uid` by region and patient code, named from the `ClientRecord` rows the user may see. A patient with no work order shows "—" (gap below).
  - The doctor filter posts a uid, re-checked on every post, and calls only the doctor's region. If the chosen region excludes it, the page says so.
  - "All regions" makes one query and one sort.
- **New work order:** a "Create a new patient" link on the region and patient-search steps, shown only when core's `writable(doctor_patient)` allows it.
- **Gap:** patient list rows from the region carry no doctor uid. Filling the Doctor column for every patient needs core and portal (`client_uid` on the PATIENT list row). Proposed to the user to add it to 11.17.
- **Suite (2026-12-05, my run after merging master):** admin 2891 passed, 13 skipped.

## Review Triage Log

Quick lens (Opus): no high findings; 2 medium and 2 low patched, plus the missing tests; 4 low rejected.

- **Medium, patched:** the clients-list template hand-picked fields. Unplaced fields now render after row 3, with a guard test.
- **Medium, patched:** the doctor filter showed a silent empty table when the chosen region excluded the doctor's. It now shows a message saying which region to choose.
- **Low, patched:** the "All regions" search is one query and one sort under one cap.
- **Low, patched:** a truncated result is now the alphabetically first 25.
- **Tests added:** name term on page 2 and with a sort; the pager carrying the doctor; a stale pick. The clients list has no CSV export, so a test asserts there is none.
- **Low, rejected:**
  - Decrypting per request is fine at the current scale.
  - Ambiguous phone inputs such as "(0034) …" are an edge case.
  - The Doctor column trusts the region's `client_uid` filter, which is correct.
  - The region select sits in row 1 (mentioned to the user).

## Staging

- **Merged:** admin #86 (8fae320), after the coordination.md §3 checks; master #85 had been merged into the branch first. CI and the admindev deploy passed.
- **Checks** (admindev + dev reads, 2026-12-05, run by me under the user's full delegation; script `c116/run116.sh` in session c0173291's scratchpad; read-only, nothing created): ALL PASS.
  1. As the Clinical Manager, New patient finds the dev doctor of case 059b37c0 by a middle part of the surname, typed in capitals. The page is `no-store`.
  2. The clients list's name search finds the same doctor, and the filters are in rows.
  3. On the patients list, filtering by that doctor answers, the Doctor column shows the doctor, and the doctor search there finds them.
  4. The case's Clinical User, filtered by the same doctor, sees 1 patient against the manager's 2 (assigned-only).
  5. The New work order page links to New patient for the manager. The Clinical User gets 403 on New work order until 11.17.
