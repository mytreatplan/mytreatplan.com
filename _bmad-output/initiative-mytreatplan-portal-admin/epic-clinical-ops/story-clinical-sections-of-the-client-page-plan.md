---
title: '11.9 Clinical sections of the client page'
type: 'feature'
created: '2026-12-05'
status: 'built'
baseline_revision: 'admin 0b4ae95, portal e132786, core 56511db'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
repos: ['mytp-core', 'mytp-admin', 'mytreatplan.com']
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/epic-clinical-ops.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-sales-finance/story-clients-list-and-client-page-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-maker-login-reveal-every-view-logged-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-patients-per-region-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** 13.11's client page (`/clients/<uid>/`) has a section registry (`clients/sections.py`, `register_section`) and already shows contact data to clinical roles. It also hides the financial sections from them. The requirements' clinical view also needs:
- the maker-platform logins;
- "observations & comments", which is the client's **free comments field** in the requirements (Sales → Client details);
- the registered patients.

None of these is reachable per client today:
- the maker-login reveal works only from a work-order file;
- no comments field exists anywhere;
- `PatientQuery` cannot filter by doctor.

**Approach:** One mytp-core release, **0.62.0** (reserved in coordination.md §1, after 11.4's 0.61.0), a portal part and an admin part. The admin adds three sections at order 70 or later, each from a new admin app module through `register_section`, with no change to 13.11's template:
- **Maker logins** (decision 3a);
- **Comments** (decisions 1a, 2a);
- **Patients** (decision 4a): 50 per page, each row linking to 11.6's patient file.

Each section uses the same scope as the page (`visible_clients`), so a Clinical User sees them only on clients of their assigned live cases. The sections read each region live and store nothing on the admin site (AD-23).

## Boundaries & Constraints

**Always:**
- Each reveal is logged, as in 11.5 (who, when, field, case). Values are never logged.
- No financial data in any clinical section.
- A region that is down shows "unavailable" in its section. The page still renders.
- No change to the permission matrix beyond the new resources' core rules.

**Never:**
- Storing patient names, maker credentials or comment text on the admin site.

**Decisions (user, 2026-12-05):**
- 1a: the comments field lives in the client's region. It is one editable field on the portal, holding the text, the last editor's uuid and role, and the time. It is a core `client_comment` resource with a versioned remote write.
- 2a: everyone who can open the client page reads it. Sysadmin, Clinical Manager, Clinical User (their clients only) and the commercial roles write it.
- 3a: a new core list read of the doctor's maker logins (maker, other name, saved date, no secrets). Each row has a Reveal button that uses one of the client's live cases as the logged case: the Clinical User's own assigned case for them, otherwise the client's newest live case. With no live case there is no reveal and the section says why.
- 4a: `client_uid` is added to core's `PatientQuery` and filtered in the portal. 50 per page, each row linking to the patient file. A Clinical User gets 11.6's assigned-only limit.
- Full delegation (user, 2026-12-05): push, PRs, merge after the coordination.md §3 checks, and running the staging checks.

</frozen-after-approval>

## Verification

- All three suites. The admin needs no migration if 1(a) is chosen.
- Staging (dev + admindev), as the ticket's verify:
  1. A Clinical Manager opens a dev doctor's client page. They see the maker logins (a reveal is logged), the comments and the patients, with no financial section.
  2. A Clinical User sees the same sections on their cases' clients only, and gets a 404 on any other client.

## Implementation Notes

- **Core 0.62.0** (0ef95b2):
  - `client_comment` (clients area, keyed by the client uid, versioned from 1; `comment` at most 4000 characters, plus `comment_by`, `comment_by_role`, `comment_at`). Every role reads it; every role but the Financial Manager writes it.
  - `client_maker_login`: a read-only list (maker, other name, saved date; never a secret).
  - `PatientQuery.client_uid`: one optional uid.
- **Portal:**
  - `accounts.ClientComment` (migration `accounts/0023`, encrypted text); the account erasure deletes it.
  - Routes `remote/client-comments` (GET, and a versioned, idempotent POST) and `remote/client-maker-logins`.
  - `patients.service.search` filters by doctor.
  - 11.5's reveal rule: the maker-match rule is dropped (decision 3a). The case must be a live case of the login's doctor, and for a Clinical User their own assigned case.
- **Admin:** app `clients_clinical`, with no models. Its sections:
  - Maker logins (70): Reveal logged against `reveal_case()` (decision 3a).
  - Comments (80).
  - Patients (90): 50 per page, with a posted search, all statuses.

  Each section shows "unavailable" on its own when its region fails. `permissions/matrix.py` gains `READ_ONLY_ROLES` (the Financial Manager on `client_comment`).
- **Judgment calls:**
  - The Patients section lists every status, with the status per row.
  - A stale comment write reloads the page with a message, as in 11.6.
  - A reveal outside htmx falls back to the reveal page.
- **Suites (2026-12-05, my run after the fixes):**
  - core 2540 passed, 4 skipped;
  - admin 2847 passed, 13 skipped;
  - portal 6121 passed, 17 skipped, plus the 11 known local WeasyPrint failures.

## Review Triage Log

Quick lens (Opus): no high findings; 1 medium and 3 low patched; 1 low rejected.

- **Medium, patched:** the portal's reveal check accepted any work order of the login's doctor, so a Clinical User could log a reveal against a colleague's or a closed case. It now requires a live case and, for a Clinical User, their own. New tests cover a colleague's case, a closed case, a deleted case and a manager on a closed case.
- **Low, patched:** stale docstrings that still described 11.5's maker-match rule (portal `makers_remote`, `remote_maker_logins`; admin `reveal`).
- **Low, patched:** a test that every `READ_ONLY_ROLES` pair names an existing resource and a role holding CHANGE, so dead entries surface.
- **Low, patched (tests only):** `home_region` and the account's `region` can differ. The sections already follow the page's scope. Two tests pin it down (an EU regional manager on an ae-held EU client; the AE manager gets a 404).
- **Low, rejected:** the comment text stays in the portal's encrypted `RemoteWrite` idempotency rows until the retention purge after an erasure. The patient `admin_comment` already works this way, and the data stays regional.
