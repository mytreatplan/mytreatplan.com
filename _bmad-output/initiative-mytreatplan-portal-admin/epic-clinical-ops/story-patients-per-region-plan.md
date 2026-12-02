---
title: 'Patients per region'
type: 'feature'
ticket: '6'
created: '2026-12-02'
status: 'done'
baseline_revision: 'e7cb10915709fc717e7f93f9c3df2df04068ec7d'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/architecture-portal-admin/architecture-portal-admin.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Clinical staff cannot find a patient on the admin site. The region has a `patient` remote resource (10.7) that reads one patient through a work order's UUID, for the deletion mark only. There is no list, no file, no admin comment and no deactivation, and a Clinical User has no access at all.

**Approach:** mytp-core 0.46.0 widens the `patient` resource:
- a paged, searchable list per region;
- the patient's own UUID as the record key, so patients without a work order are listed too;
- the file fields: names, status, the doctor's comment, the admin comment, and the work orders with the live one;
- writes for the admin comment and for `active`;
- an assigned-only scope for the Clinical User.

The portal serves it. The admin site replaces the staging sample at `/patients/` with the patient list, which fans out over the readable regions as 13.1's sale orders do, and with the patient file. The work-order file links its patient code to that file.

## Decisions

- **Decision (user, 2026-12-02, 1a):** the patient's UUID reaches the admin site. It is the record key for the list and the file, and the 10.7 work-order key keeps working. This reverses 10.7's "no patient id reaches the admin" (note it in AD-23 and the 10.7 handoff).
- **Decision (user, 2026-12-02, 2a):** a Clinical User reads the list and the file of their own patients and writes the admin comment. Deactivating and the deletion mark are for the Clinical Manager and the Sysadmin only (in core's writable sets per role).
- **Decision (user, 2026-12-02, 3a):** the plan is kept whole (about 2,300 tokens) as one story.
- **Delegation (user, 2026-12-02, 4), the same as 11.1:**
  - I push the three branches and open the PRs, and merge after "merge": core first, then I wait for the auto-tag and re-vendor, then admin, then portal.
  - I run the dev and admindev checks over SSH and push the completion commit.

## Boundaries & Constraints

**Always:**
- **Releases and branches:** three repos, branch `feat/11-6-patients-per-region` in each. Release core 0.46.0 from 0.45.0; merge core → admin → portal, then re-vendor from the auto-tag. Check colleagues' open core PRs first.
- **Record key:** the patient's UUID (`Patient.uid`, a global id that is not personal data). The 10.7 read and the deletion mark by a work-order UUID (`?id=<wo uuid>`) keep working. Decision 1a.
- **List:**
  - A `PatientQuery` holds `q` (a code prefix, or a name fragment matched without accents or case, as the doctor's search does by decrypting in the region), `status` (default `active`; also `inactive`, `deleting`, `all`; `erased` never) and `page` (50 per page; the answer gives the total and the page count).
  - Search terms travel in the signed POST body, never in a URL (AD-23, architecture :164). The admin list posts its search form, as `clients/views.py:54` does.
- **Scope:**
  - Sysadmin and Clinical Manager: every patient of the region.
  - Clinical User: only patients with a live work order assigned to them. Core adds a list scope for that (`decide_list` grants ASSIGNED with a `list_assignee`), and a single read checks "assignee of a live work order of this patient".
  - The admin also refuses before any remote call when the user has no such work order in `WorkloadEntry`, but the region is the enforcement (AD-17).
- **File fields:**
  - code, first name, surname, status;
  - the doctor's comment (read only);
  - the admin comment, with who last edited it and when;
  - the deletion mark and when it becomes due;
  - the work orders (code, product, stage, assignee), with the live one highlighted and linked to its admin file.
  - No reference, no financial data.
- **Admin comment:**
  - Stored in the region as one encrypted text (at most 4000 characters) with `_by` and `_at`, like 11.1's notes (Decision 1a of 11.1).
  - A write raises the patient's `version` and records no event.
- **Writes:**
  - Each write is one change per call, with a version and an idempotency key. It is audited (`AUDITED_VIEWS`) and confirmed (`hx-confirm`), and a stale version reloads with the message.
  - Deactivate and reactivate use `service.set_active`. The deletion mark is 10.7's `mark_for_deletion`, and its refusals (live work order, open order) show as messages.
  - Who may write what: Decision 2a.
- **AD-23 amendment:** clinical roles (Sysadmin, Clinical Manager, Clinical User) see patient names on the admin patient list and file, read live and `no-store`. They are never stored, cached, logged or put in URLs or task arguments, and sales and finance roles never see them (AD-17 `patient_names`). Update AD-23's wording.
- **Staging sample:** the page moves from `/patients/` to `/patients/sample/`. Its names and audit entry are kept.

**Never:**
- No admin mirror of patients, and no patient name in the admin database, logs, messages or Sentry.
- No manual patient creation (11.7) and no work-order creation (11.8).
- Staff do not cancel a deletion mark (10.7: the doctor only).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Search by code | A Clinical Manager in EU types `EU-ABC` | The matching patients on page 1, with the total | — |
| Search by name | `garcia` | Patients named García (accent- and case-blind) | — |
| Two regions | The user reads EU and AE; AE times out | The EU rows show, with an "AE not reachable" banner | — |
| Clinical User list | U is assigned a live work order of P1 only | Only P1 | — |
| Clinical User file | U opens P2's file URL | Refused before any remote read; a forged region read gives 403 | The 403 page |
| No work order | A patient with no work order | Listed and opened by the Clinical Manager | — |
| Admin comment | Saved | Stored encrypted, `_by` and `_at` shown, version +1, no event | Over 4000 → form error; stale → reload |
| Deactivate | A Clinical Manager deactivates an active patient | Status becomes inactive | — |
| Deletion mark | Marked while a live work order exists | Refused with 10.7's message | 409 |
| URL hygiene | Any search | The term is in no URL, on the admin site or in the region request | — |

</frozen-after-approval>

## Code Map

- Core `mytp_core/access.py:190-199,226-235`: the `PATIENT` fields and rules; `:388` `decide_list` (it refuses ASSIGNED today); `:401` `list_home_regions`; `:383` the assignee check. The 11.1 writable sets for notes are at `:160-168`.
- Core `contracts/remote.py`:
  - `:277` `PATIENT_STATES`, `:280` `PatientData`, `:637` `PatientChanges` (only `delete` today);
  - `:448-505` `RemoteList` / `remote_list` (`MAX_LIST_RECORDS=500`, no paging);
  - `:385-415` `SaleOrderQuery` / `sale_order_query` is the query model to copy;
  - regenerate the schemas with `export_contract_schemas`.
- Core version files: `pyproject.toml:7`, `__init__.py`, `tests/test_hub.py`, and a README release paragraph after 0.45.0's.
- Portal `integration/remote.py`: `:177` `remote_list(request, resource, load_all, build, version, query, omit)` and `:118` `remote_read(assignee=...)`. Add a POST list mode that reads the query from the signed body.
- Portal `integration/views.py:319` `remote_patients` (GET `?id=`, POST `delete`) and `:194` `remote_sale_orders` (list + single pattern); `integration/urls.py:23`.
- Portal `integration/patients.py`: `load`, `version`, `build`, `update`. Copy `integration/sale_orders.py` (`parse_query`, `load_all`, `build_one`).
- Portal `patients/models.py:38` `Patient` (`uid`, `code`, encrypted names and `comments`; add `admin_comment` + `admin_comment_by_uuid` + `_at`, nullable, plus a migration).
- Portal `patients/service.py`:
  - `:202` `update_comments`, `:217` `set_active`, `:277` `mark_for_deletion` (`DeletionBlocked`);
  - `:344` `fold` and `:351` `search_text` (the name search);
  - `:372` `live_work_order`, `:385` `current_work_orders`;
  - `:600` `update_note` (the pattern for the admin comment).
- Admin:
  - `interface/area_urls.py:16-17` holds the sample at `/patients/`; `audit/registry.py:83` `patients_write`.
  - `interface/remote.py` has `read` (:147), `read_list` (:179) and `write` (:224); `interface/remote_sample.py:77` has `readable_regions`.
  - `orders/sales.py:243` `sale_orders` (fan-out, banners, `NO_STORE` :68) with templates `sale_orders.html` / `order_file.html`: the screens to copy.
  - `permissions/matrix.py:141,152` grants `patients`; `:227-237` `REMOTE_EXCEPTIONS ('patient','clinical_user')` must go.
  - `work_orders/templates/work_orders/detail.html:23`: link the patient code. `calendars/availability.py:58` is the "live assigned to user" query.

## Tasks & Acceptance

**Execution:**
- [ ] `../mytp-core`: `PatientQuery`, the list and record fields, `PatientChanges` (`admin_comment`, `active`), the ASSIGNED list scope, the rules for the Clinical User, the schemas, tests, and 0.46.0.
- [ ] Portal: `patients/models.py` + migration, `service.update_admin_comment`, `integration/patients.py` (list, record by patient UUID or work-order UUID, assignee check, writes), the POST list mode in `integration/remote.py`, `views.py`/`urls.py`. Tests for every I/O row.
- [ ] Admin: a new `patients/` app (list with fan-out, search form posted, paging, status filter; file; comment, deactivate and deletion-mark forms), URLs, the sample moved, `REMOTE_EXCEPTIONS`, the work-order file link, audit, and tests.
- [ ] `architecture-portal-admin.md` AD-23 amendment and AD-17 note; vendor 0.46.0 into both apps.

**Acceptance Criteria:**
- Given 0.46.0 vendored, when the three suites run, then they pass.
- Given the deploy, when a Clinical Manager finds a dev patient by code in the EU list, opens the file, adds an admin comment and marks the patient for deletion, then each change shows on reload and is audited, and no admin log line or URL holds a name or search term.

## Verification

**Commands:**
- `cd ../mytp-core && ../.venv/bin/python -m pytest -q`: all pass; the schemas match.
- Portal (repo root, on the story branch): `FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" DATABASE_URL="sqlite:///$TMPDIR/wt116.sqlite3" ../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line`: 0 failures beyond the known local WeasyPrint ones; `makemigrations --check --dry-run`: none missing.
- Admin: `/private/tmp/claude-501/admin-venv2/bin/python -m pytest -q -p no:cacheprovider` with `SECRET_KEY=ci-only-not-a-secret DEBUG=False SECURE_SSL_REDIRECT=False ALLOWED_HOSTS=localhost,127.0.0.1,testserver DATABASE_URL=sqlite:///$TMPDIR/adm116.sqlite3`, the same two keys and `ALLOW_FAKE_VERIFICATION=True`: all pass.

**Manual checks (ticket verify):**
- On staging, a Clinical Manager finds a dev patient by code in the EU list, opens the file, adds an admin comment and marks the patient for deletion. A Clinical User sees only the patients of their cases.

**Baselines in the other repos:** mytp-core `f58691a15b547872fce6a71d8878988999b5d254`, mytp-admin `5ed4c2f81519f89cdcc673398b70a65b0c854bf0` (branch `feat/11-6-patients-per-region` in each, checkouts at `../mytp-core` and `../mytp-admin`). 11.10 is built at the same time in a separate admin worktree (`../mytp-admin-11.10`); do not touch it.

## Review Triage Log

Quick lens (Opus), 2026-12-02. Suites before the patches: core 2191, admin 2000, portal 5396 + 11 known local WeasyPrint failures; `makemigrations --check`: none.

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | A Clinical User opening another specialist's patient gets a remote read and a 404, not a refusal before the read and the 403 page | medium | patch (403 page) + decision | `WorkloadEntry` holds the patient code, not the UUID of the file URL, so the admin pre-check can only be per region. **Decision (user, 2026-12-02):** a Clinical User sees only their assigned patients (the region filters the list) and must not open another specialist's; the Clinical Manager and the Sysadmin see and open all. The region stays the per-patient enforcement (AD-17); the admin shows the 403 page. |
| 2 | A name fragment such as `e` or `eu` matched every EU patient by code prefix | medium | patch | `service.search` tried every term as a code prefix; a term with `-` is now a code prefix only. |
| 3 | A code search decrypted every patient of the region on every page | low | patch | Same root as 2: code terms are filtered in the database. |
| 4 | The deletion refusal does not tell a case block from an order block | low | reject | The portal answers both with `stale_version` 409; telling them apart needs a new contract error code. The admin text names both reasons. |
| 5 | AD-23's Rule still says only `doctor_comment` reaches an admin page | low | patch | Rule reworded to match the amendment. |
| 6 | The plan says `Patient.uid`; the portal key is `Patient.pk` | low | reject | The code is right; the fix would edit this plan. |
| 7 | A Clinical User is offered a patient link on a non-live work order, which the region refuses | low | patch | The link is shown to a Clinical User only on a live work order. |
| 8 | "Newest first" is wrong when several regions are listed | low | patch | Text says "newest first within each region". |

## Staging

- Merged 2026-12-02: mytp-core #14 as `e97a1922da84e20bc8ae3112ed49c5cb56a97c82` (auto-tag `v0.46.0`), re-vendored from the tag into both apps (same wheel in both); mytp-admin #62 as `99ad305172d7b9ba49a328da9b82545aab67892f` (master merged in after 11.10; `patients` added to `pytest.ini` testpaths, which the build had missed); portal #181 as `4542aad614deef5c23a8b44f8e4d0579f4a000db`.
- CI: portal master run 46931504564 green and deployed to dev and dev-ae; admin master run 46931495218 failed once on the flaky `orders/tests/test_sale_orders.py::test_there_is_no_export_and_no_csv` ("csv" by chance in a random token), green on the rerun (2088 tests) and deployed to admindev.
- Checks from admindev (2026-12-02; admin rows rolled back, dev writes kept), on a throwaway dev patient `EU-GMVN9ESX` of the test doctor:
  1. A Clinical Manager's posted search by code and by name finds it, with the URL `/patients/` and no query string, `no-store`; a name term `eu` matches no patient by code.
  2. The file opens (`no-store`); the admin comment saves, shows its author, raises the version and adds one audit row.
  3. The deletion mark is refused with the message for `EU-X9NA12BJ` (live work order); on the throwaway it is accepted: on dev the patient is `deleting`, due 2026-12-04 18:30 UTC (the hourly job deletes it).
  4. Deactivate and reactivate each raise the version.
  5. A Clinical User (test specialist …102) lists only `EU-X9NA12BJ` and `EU-0BNY91JQ` (their live cases) and gets 403 on the throwaway's file.
- Open: the by-eye look at the list and file screens, and real Clinical Manager / Clinical User logins on admindev (the user creates the accounts).
