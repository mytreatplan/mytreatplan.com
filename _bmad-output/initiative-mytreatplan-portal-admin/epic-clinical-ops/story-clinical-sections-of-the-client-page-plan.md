---
title: '11.9 Clinical sections of the client page'
type: 'feature'
created: '2026-12-05'
status: 'ready-for-dev'
baseline_revision: 'admin 69c800a, portal 87857a6, core f5a458d'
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
