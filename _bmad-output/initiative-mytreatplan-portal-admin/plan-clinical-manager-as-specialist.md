---
title: 'The Clinical Manager is also a specialist'
type: 'feature'
created: '2026-12-05'
status: 'done'
baseline_revision: '69c800a'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
repos: ['mytp-admin']
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/epic-clinical-ops.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/epic-appointments.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The admin counts only Clinical Users as specialists. The Clinical Manager is a "super-specialist": besides supervising, she takes over certain complex cases herself. Today she can't be assigned a case, has no working week or free slots, and doctors can't book calls with her.

**Approach:** Admin only, with no mytp-core release and no portal change. The portal and core don't restrict the assignee's role, and the Clinical Manager already has `all` scope on work orders and appointments. `calendars.availability.is_specialist` becomes true for an active, non-deleted Clinical User **or Clinical Manager**. The lists hard-coded to `Role.CLINICAL_USER` follow the same rule through one shared queryset:
- `calendars/forms.specialist_queryset`
- `calendars/views.specialists`
- `work_orders/forms.clinical_users`

The automatic assignment proposal (11.3, `work_orders/proposals.py`) leaves Clinical Managers out.

## Boundaries & Constraints

**Always:**
- **One definition.** Add a single helper in `calendars.availability` (for example `SPECIALIST_ROLES` plus a `specialists()` queryset) and use it everywhere. Anything that should still mean "Clinical User only" stays explicit:
  - the `assigned` scope;
  - `patients/views._is_clinical_user`;
  - `work_orders/views._writable_is_user`;
  - the portal's "a clinical user assigns no one".
- **Once she counts as a specialist, she gets:**
  - the Assign / Reassign choice, with the label changed from "Clinical User" to "Specialist";
  - the 11.2 Calendars screen (week, absences, maximum, eligibility);
  - My calendar's edit cards;
  - free slots, holds, hub lookups and doctor booking on her cases;
  - the Team calendar filter;
  - appointment events with her as specialist (`calendars/events.py`), which are no longer ignored.
- **Proposals (decision 1a).** `proposals.py` considers Clinical Users only. A Clinical Manager is assigned only by hand, by herself, another manager or a Sysadmin.
- **Self-service writes.** `calendars/service._check_own_or_manager` already lets managers write any specialist's calendar, and a manager is now also a valid target. A specialist (Clinical User) may still write only themselves.
- **Update the tests that assert a manager is not a specialist:** 12.8's "Clinical Manager sees My calendar without edit cards" and "a manager's week write is refused" become "a manager edits her own week". A Sysadmin keeps those assertions: not a specialist, no cards, 403.

**Never:**
- Sysadmins or other roles as specialists.
- Any change to the permission matrix, scopes or core access rules.

**Decisions (user, 2026-12-05):**
- The Clinical Manager can be assigned work orders and take appointments like any other specialist ("in fact a super-specialist … can take over certain complex cases directly").
- 1a: she is left out of automatic assignment proposals.
- Staff never create work orders (the portal creates them at order and payment), so "create" means being assigned.
- Built at the start of the next session, before 11.4 and 11.9.
- Full delegation (user, 2026-12-05): push, PR, merge after the coordination.md §3 checks, and running the staging checks.

</frozen-after-approval>

## Verification

- The full admin suite; `makemigrations --check` (no model change expected).
- Staging (admindev):
  1. A Clinical Manager is offered in Assign and assigned to a dev case.
  2. She sets her week on My calendar, and the dev doctor's free slots for that case come from her calendar.
  3. A new case's automatic proposal never names her.

## Review Triage Log

Quick review (Opus, 2026-12-05) of b797bb5; fixes in cf5f569.

| # | Severity | Finding | Verdict |
|---|---|---|---|
| 1 | medium | The 11.3 eligibility list offered Clinical Managers, but `pick` drops them, so a category listing only her silently got no proposals | Patched: `calendars.forms.proposable_queryset()` (Clinical Users only) feeds `EligibilityForm`, which follows decision 1a. The plan's "eligibility" in the screens list was read as the week/absences/maximum screen, not the proposal list. |
| 2 | low | The Assign select no longer lists deleted users, so a case held by one preselected the first specialist (one click reassigned it) | Patched: a blank "— choose —" first option, still required, plus a test |
| 3 | low | Stale "specialist = Clinical User" wording in docstrings and README | Patched |
| 4 | low | No hub test with a manager as the assignee | Patched: `test_a_clinical_manager_as_assignee_has_free_slots_and_a_hold` |
| 5 | info | `work_orders/filters.ASSIGNEE_ROLES` already includes the manager | No change |

## Staging

- Merged as admin #82 (a5bec41). CI passed on the PR and on the master push, and the admindev deploy succeeded. Local suite: 2692 passed, 13 skipped. No migration, no core release.
- Check (admindev + dev, 2026-12-05, run by me under the user's full delegation; script `ccm/runcm.sh` in session c0173291's scratchpad): ALL PASS.
  - The manager (3aa20c20) is a specialist, is offered in Assign and is not in the eligibility list. A Sysadmin is not a specialist.
  - Automatic picks for 18 live cases never name her.
  - Dev case 059b37c0 was reassigned to her through the view (303, region version 4 → 5). The admin list and the portal both show her as assignee.
  - With her week temporarily Mon–Fri 09–17, the dev hub `free_slots` lookup returned 5 slots from Thu 2026-12-10 08:00Z.
  - Restored: the case was reassigned back to its Clinical User (region version 6) and her week restored. Audit entries remain.
