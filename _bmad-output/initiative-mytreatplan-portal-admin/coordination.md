# Coordination between parallel agents

This is a living file on master. Every agent building stories in mytreatplan.com, mytp-admin or mytp-core reads it before starting a build and before every merge, and updates it in the same commit as its plan approval and its completion. A docs-only push to master runs no CI and no deploy.

Why it exists: on 2026-12-03, 11.14 planned mytp-core 0.50.0 while 13.4 had already released it. 13.4's portal and admin PRs then merged while 11.14's were open, so both 11.14 PRs conflicted at merge time. The conflicts were in the vendored wheel, `requirements.txt`, `test_vendored_core.py` and the admin's order fake, where 11.14's null placeholders would have overwritten 13.4's real refund values.

## 1. mytp-core release ledger

Reserve the next version **when the plan is approved**, before writing code: add a row, commit and push to master. Never pick a version that is in this table. If two agents push the same reservation, the one that lands second on master takes the next number.

| Version | Story | Agent / owner | Core branch | Status |
|---|---|---|---|---|
| 0.49.0 | 11.5 maker-login reveal | main session | — | released |
| 0.50.0 | 13.4 cancel with full refund | colleague | — | released |
| 0.51.0 | 11.14 case study files | main session | — | released (core #19) |
| 0.52.0 | 13.2 record a late bank transfer | colleague | — | released (core #20, tag v0.52.0); includes 0.51.0 |
| 0.53.0 | 11.15 treatment sequence videos | main session | — | released (core #21, tag v0.53.0) |
| 0.54.0 | 12.1 recorded appointment on the case page | main session | — | released (core #22, tag v0.54.0) |
| 0.55.0 | 12.2 change and cancel an appointment | main session | — | released (core #23, tag v0.55.0) |
| 0.56.0 | 12.5 slot holds and the availability lookup | main session | — | released (core #24, tag v0.56.0) |
| 0.57.0 | 12.4 calls left and the last-call warning | main session | — | released (core #25, tag v0.57.0) |
| 0.58.0 | 12.7 the specialist confirms or declines | main session | — | skipped: 0.59.0 was released first, so 12.7 takes 0.60.0 |
| 0.59.0 | 13.8 provider cost in the accounting feed | colleague | — | released (core #26, tag v0.59.0) |
| 0.60.0 | 12.7 the specialist confirms or declines | main session | — | released (core #27, tag v0.60.0) |
| 0.61.0 | 11.4 records download, uploaded-to-maker mark, STL screen | main session | — | released (core #28, tag v0.61.0) |
| 0.62.0 | 11.9 clinical sections of the client page | main session | feat/11-9-client-clinical-sections | reserved |
| 0.63.0 | 11.17 Clinical Users create; assign before payment | main session | feat/11-17-assign-before-payment | reserved |

A release built on master after version N must include N, so always branch core from the latest master. If your version changes, bump it in pyproject, `__init__` and the README, and in both apps' `test_vendored_core.py` and the admin's `layout/tests/test_deploy.py`.

## 2. In flight

Add a row when a build starts and remove it at completion. Name the shared files you expect to touch, so overlaps are visible before anyone writes code.

| Story | Repos | Branch | Shared files touched |
|---|---|---|---|
| 11.16 find doctors by name | admin | feat/11-16-find-doctors-by-name | admin `clients/` (filters, list template), `patients/` (forms, views, list template, New patient doctor step), `work_orders/new_views.py` + template (link), a shared doctor-search helper; no core, no migration |
| 11.9 clinical sections of the client page | core, admin, portal | feat/11-9-client-clinical-sections | core contracts (`client_comment`, maker-login list read, `PatientQuery.client_uid`) + access rules + version hot spots; admin `clients/sections.py` registrations + new section modules/templates, conftest fakes; portal `integration/` remote handlers, `patients` query, a new comment model + migration |

**Hot spots.** Every core release touches these, so expect a conflict whenever another release lands first:
- the vendored wheel and `requirements.txt`;
- `integration/tests/test_vendored_core.py` and `interface/tests/test_vendored_core.py`;
- the admin's `layout/tests/test_deploy.py`;
- the admin's `conftest.py` fakes.

When a newer core release brings another story's fields into your branch, take that story's real code from master. Never add placeholders (nulls, stubs) for another story's fields; if you must before it lands, mark them and remove them when you merge master.

## 3. Before every merge (all agents)

1. In all three repos: `git fetch origin`, then `git log --oneline HEAD..origin/master`. If master moved, merge it into your branch, resolve the conflicts by keeping both stories, re-run the affected suites, push, and wait for CI again.
2. `gh pr view <n> --json mergeable,mergeStateStatus` must read `MERGEABLE` / `CLEAN`, and every check must be `pass`. Read the states; a piped `--watch` exits 0 on failure.
3. List the other agents' open PRs and new branches in all three repos (`gh pr list`, `gh api repos/mytreatplan/<repo>/branches`). If one touches the same hot spots, tell the user and agree an order. Usually the one closer to done merges first and the other merges master afterwards.
4. For a core release, check that the ledger row is yours and the tag is free, then merge core, wait for the auto-tag, and re-vendor both apps from the tag.
5. After merging, update sections 1 and 2 here in the completion commit.

## 4. Practices learned (2026-12-04/05)

- **Your reserved version was released by someone else first.** Mark your row `skipped: X released first`, reserve the next free number, and fix the version in your plan before coding (12.7: 0.58.0 → 0.60.0 after 13.8 took 0.59.0).
- **Re-vendor from the real tag.** A local tag lets you vendor before the core merge. After the merge, delete the local tag, run `git fetch --tags`, re-vendor both apps from the auto-tag (the wheel's bytes change), commit, and wait for CI again before merging the apps.
- **Keep both stories in a merge.** When two stories append to the same docs file (e.g. `deferred-work.md`), keep both entries. Never stub the other story's fields: take its real code from master. Install the new core wheel in the local venvs before re-running the suites.
- **A flaky test in someone else's area:** re-run only the failed job (`gh run rerun <run-id> --failed`), don't patch their test, and log it in `deferred-work.md` naming the owning epic. Known: admin `orders/tests/test_sale_orders.py::test_there_is_no_export_and_no_csv` (the CSRF token can contain "csv"), owned by epic-sales-finance.
- **Docs commits to master** (plan status, ledger, in-flight rows, completion) go from a separate worktree detached at `origin/master`, not from a checkout where a build is running.
