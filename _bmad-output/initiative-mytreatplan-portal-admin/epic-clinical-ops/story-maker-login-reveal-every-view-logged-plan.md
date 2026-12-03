---
title: 'Maker-login reveal, every view logged'
type: 'feature'
ticket: '5'
created: '2026-12-02'
status: 'done'
baseline_revision: '5c539eb39784d13bc44802c188f2f4d903a3cd07'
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

**Problem:** Clinical staff need a doctor's maker login (username and password at Invisalign, Spark and others) to upload a case, and today it is visible only to the doctor. The portal seam exists (`accounts/makers_remote.py`, 6.8), but there is no core resource, no route and no admin screen.

**Approach:** mytp-core 0.49.0 (after 11.8's 0.48.0, released) adds the `maker_login` read resource and its rule, plus the login's UUID in the work-order read. The portal serves the reveal through `remote_read`, building only the requested fields and logging every view with the case code as `access_reason`. The admin work-order file gets a Reveal button that shows the login once, on a `no-store` page.

## Decisions

- **Decision (user, 2026-12-02, 1a):** the framework passes the decided fields to `build` only for resources that opt in (a keyword on `remote_read`), so only the requested secrets are decrypted and the other one-argument builds are untouched.
- **Decision (user, 2026-12-02, 2a):** the login is the one of the work order's maker: the doctor of the work order's patient and the order line's `maker` (with `other_name` for `other`). The work-order read returns `maker_login` (the UUID, or null when there is no line, the maker is undecided or the doctor saved no login), and the Reveal button shows only when it is set.
- **Decision (user, 2026-12-02, 3a):** the reveal names its work order (a signed query parameter). The region checks that the work order belongs to the login's doctor and writes its code in `access_reason`. A Clinical User may reveal only when they are the assignee of a live work order of that doctor (as 11.6's patients); otherwise 403.
- **Decision (user, 2026-12-02, 4a):** no fresh code (the epic asks for one only before records downloads); the button is a POST with `hx-confirm`, and the admin also writes an audit entry naming the work order and the field names, never the values.
- **Decision (user, 2026-12-02, 5):** full delegation, the same as 11.7 and 11.8: push, PRs, merge once CI is green (core, the auto-tag and re-vendor, admin, portal), the dev and admindev checks over SSH, the completion commit.

## Boundaries & Constraints

**Always:**
- **Releases and branches:** three repos, branch `feat/11-5-maker-login-reveal` in each, started after 11.8 is merged. Release core 0.49.0 (check colleagues' open core PRs first). Merge core → admin → portal, then re-vendor from the auto-tag.
- **Rule:** Sysadmin and Clinical Manager for doctors in their regions; Clinical User with the ASSIGNED scope (Decision 3a). Fields: `maker`, `other_name`, `username`, `password`. Read only (`READ_ONLY_RESOURCES` on the admin).
- **Log:** every granted and refused reveal is one `RemoteAccess` row (who, when, role, site, IP, resource, object, field names, `access_reason` = the work-order code), written before the data is returned; if the row cannot be written, nothing is returned (AD-4). Values are never logged on either site.
- **Admin page:** the values are shown once on a `no-store` response, rendered from the answer, never stored, cached, put in a URL, a message, Sentry or the audit; `sensitive_variables` on the view.
- **AD-17:** add a note that maker logins are revealed per view, logged in the region, values never on the admin site beyond the response.

**Never:**
- No reveal history for the doctor (deferred-work.md).
- No edit of a login from the admin site.
- No change to the one-argument `build` functions of other resources.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | CM, a TPS work order whose doctor saved an Invisalign login | Username and password shown once; one `RemoteAccess` row with the fields and the work-order code, no values | — |
| Only requested decrypted | The reveal | `build` receives the decided fields; the test proves the others are not read | — |
| No login | Maker undecided, manual work order, or no saved login | No Reveal button; `maker_login` null | — |
| CU assigned | U assignee of a live work order of the doctor | Revealed and logged | — |
| CU not assigned | U has no live work order of the doctor | 403; a refused row is logged | The 403 page |
| Mismatched case | A work order of another doctor named in the call | Refused | 404 / 403 |
| Log fails | `RemoteAccess` cannot be written | Nothing returned | 503 |

</frozen-after-approval>

## Code Map

- Portal `accounts/makers_remote.py`: `RESOURCE` :16, `FIELDS` :18, `load` :21-29, `assignee` :32-35 (returns None today), `version` :38-40, `build(record, fields)` :43-49 (already selective). `MakerLogin` at `accounts/models.py:458-500` (`user`, `maker`, `other_name`, encrypted `username`/`password`).
- Portal work orders: `integration/work_orders.py:66-80` `_maker`, `:83-119` `build` (add `maker_login` next to `maker`, :104-105); the order line's `maker`/`other_name` at `payments/models.py:171-172`; `patients/models.py:50` `Patient.doctor`.
- Portal framework `integration/remote.py:120` `remote_read` (decide at :153, `access_log.record_granted` at :159 without `access_reason` today, `build(record)` at :165). `RemoteAccess.access_reason` already exists (`integration/models.py:273`, max 50); `access_log.py:39,80` accept it. Views in `integration/views.py`, routes in `integration/urls.py`. The 11.6 assignee closure to copy: `integration/patients.py:94-100`, `patients/service.py:418-421`.
- Core `access.py`: `Rule` :87, `Resource` :95, `WORK_ORDER` :155-169 (add `maker_login` to `_WORK_ORDER_USER_FIELDS` :158-161), `_RESOURCES` :243, `validate` :346-375, `decide` :396. `contracts/remote.py`: `RemoteRecord` :101, `WorkOrderData` :175-216, `RESOURCE_READERS` :514-522; schemas in `contracts/__init__.py`.
- Admin `work_orders/views.py:233-277` `detail` (remote read :242), POST views :349-441, `NO_STORE` :74; `work_orders/urls.py`; template `work_orders/templates/work_orders/detail.html` (Maker row :27). `interface/remote.py:150` `read`. Show-once pattern: `staff/admin_users.py:298-307`. `audit/models.py:90-103` (a reveal action needs a migration), `audit/service.py:276`, `audit/registry.py:15,94-112`. `permissions/matrix.py:240` `READ_ONLY_RESOURCES`, `:234` `REMOTE_EXCEPTIONS`.
- Tests constraining names: portal `accounts/tests/test_makers.py:444-476` (`test_the_seam_assignee_is_nobody_yet` :457 must change), `integration/tests/test_remote.py:212`, `test_remote_work_orders.py`; core `tests/test_remote_access.py`, `test_contracts.py`, `test_work_orders.py`; admin `permissions/tests/test_matrix.py:413-495`, the audit registry test.

## Tasks & Acceptance

**Execution:**
- [x] `../mytp-core` -- the `maker_login` resource and rule, `maker_login` in the work-order fields and `WorkOrderData`, the reader entry, schemas, tests, 0.49.0.
- [x] Portal -- the opt-in fields to `build` and `access_reason` in `remote_read`; the route; `makers_remote.assignee` and the work-order check; `maker_login` in the work-order read; tests for each matrix row.
- [x] Admin -- the Reveal POST view and show-once page, the button, the audit action and migration, the permission entries; tests.
- [x] AD-17 note; vendor 0.49.0 into both apps.

**Acceptance Criteria:**
- Given 0.49.0 vendored, when the three suites run, then they pass.
- Given the deploy, when a Clinical Manager reveals a doctor's maker password from a TPS work order, then a `RemoteAccess` row names who, when, the fields and the case without the value, and a Clinical User not assigned to any of the doctor's cases is refused.

## Verification

**Commands:**
- `cd ../mytp-core && ../.venv/bin/python -m pytest -q`: all pass; the schemas match.
- Portal: `FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" DATABASE_URL="sqlite:///$TMPDIR/wt115.sqlite3" ../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line`: 0 failures beyond the known local WeasyPrint ones; `makemigrations --check --dry-run`: none missing.
- Admin: `/private/tmp/claude-501/admin-venv2/bin/python -m pytest -q -p no:cacheprovider` with `SECRET_KEY=ci-only-not-a-secret DEBUG=False SECURE_SSL_REDIRECT=False ALLOWED_HOSTS=localhost,127.0.0.1,testserver DATABASE_URL=sqlite:///$TMPDIR/adm115.sqlite3`, the same two keys and `ALLOW_FAKE_VERIFICATION=True`: all pass.

**Manual checks (ticket verify, hitl):**
- On staging, a Clinical Manager reveals a doctor's maker password from a TPS work order, and the `RemoteAccess` row names who, when, the field and the case without the value; a Clinical User not assigned to any of the doctor's cases is refused.

**Baselines in the other repos:** mytp-core `85d53088e2675fadf9af47544b120765fa340792` (0.48.0), mytp-admin `777dc33d7b62e19778456809285b88ba09032234` (branch `feat/11-5-maker-login-reveal` in each, checkouts at `../mytp-core` and `../mytp-admin`). Edits outside the portal repo and the venvs need the sandbox off. Patterns from 11.6–11.8: the 11.6 assignee closure (`integration/patients.py`), 11.8's admin work-order views, htmx error paths answer 200 to htmx.

## Review Triage Log

Before review (my checks of the build, 2026-12-03): `WorkOrder.code` is the product code (`patients/service.py:873`), the same on many cases, so the access reason is the work order's UUID, not "its code" as the plan says; and the region also requires the login to be the named work order's own maker login (the build only checked the doctor). Both patched by the implementer before the lens ran.

Quick lens (Opus, security focus), 2026-12-03. Suites after the patches: core 2253, admin 2177, portal 5503 + 11 known local WeasyPrint failures; `makemigrations --check`: none in both apps.

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | Loading the login decrypts both secrets on every call, refused ones included, before the log: "only the requested fields are decrypted" was false | high | patch | `EncryptedFieldMixin.from_db_value` decrypts at load; `load` now defers `username` and `password`, and a test counts decryptions on refused and partial calls. |
| 2 | Refused reveals log an empty `access_reason` | medium | patch | Every refused row of `maker_login` now carries the requested work order. |
| 3 | An unassigned Clinical User sees 404 or 403 depending on whether the login matches the work order | low | patch | The role and scope decision runs before the work-order match. |
| 4 | Admin audit of a refused or failed reveal has no object | low | patch | The submitted login id goes in `claimed_object_id`. |
| 5 | The values are shown even when the admin audit entry fails | low | reject | The region's `RemoteAccess` row is the authoritative log, written before any value is returned (AD-4); the admin entry is secondary and follows the existing remote-write audit pattern (failure logged, page shown). |
| 6 | htmx refusals answer 4xx, so the click shows nothing | low | patch | 200 with the refusal card under htmx. |
| 7 | The answer's `object_id` is not compared with the requested login | low | patch | A mismatch is refused and audited as failed. |
| 8 | Comments and docs still say the work-order code is the access reason | low | patch | Reworded to the work order's UUID; the plan's frozen text is left as approved (see the note above). |

## Staging

- Merged 2026-12-03: mytp-core #17 as `ebddf4bdc9e9a7d671ec441b97fd784ac753f895` (auto-tag `v0.49.0`), re-vendored from the tag into both apps (same wheel); mytp-admin #65 as `32a78196bd1be939536c516c042e168632d2ce21`; portal #184 as `b8ed0f9518ed2194df366b5391a0496c5a444c46`. CI green on all three; deployed to admindev, dev and dev-ae.
- Checks from admindev (2026-12-03; admin rows rolled back), on dev work order `00c5005d-…` (Invisalign, pending payment) of a dev doctor who saved an Invisalign login. No value was printed by the check:
  1. A Clinical Manager opens the work-order file: the Reveal button is there with the login.
  2. Reveal: 200, `no-store`, the username and password are shown.
  3. One admin audit row, action `reveal`, holding no value.
  4. A Clinical User gets 403 on the admin view (before any region call), and a direct region read as that Clinical User is refused 403 `forbidden`.
  5. On dev, `RemoteAccess` holds one granted row per reveal (role `clinical_manager`, the four field names, `access_reason` = the work order's UUID, no value) and one refused row per Clinical User attempt (reason `assigned`, no fields, the same `access_reason`).
- Open: the by-eye look at the Reveal card, and a real Clinical Manager / Clinical User login on admindev.
