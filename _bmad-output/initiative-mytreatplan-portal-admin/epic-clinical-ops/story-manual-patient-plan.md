---
title: 'Manual patient'
type: 'feature'
ticket: '7'
created: '2026-12-02'
status: 'done'
baseline_revision: 'b0d9c44de8fef582600b4305a8ddbfcb968f062f'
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

**Problem:** Clinical staff cannot create a patient for a doctor. Only the doctor can, from the portal (`patients.service.create_patient`). There is no remote create of any kind, and epic-sales-finance 13.12 (manual orders) needs this write.

**Approach:** mytp-core 0.47.0 adds a remote write that creates a patient in a doctor's account, keyed by the doctor's uid. The portal serves it through `create_patient` with an admin actor, and emails the doctor after the commit. The admin site adds a "New patient" wizard: region, doctor by email, names, a confirmation warning, then the new patient's admin file.

## Decisions

- **Decision (user, 2026-12-02, 1a):** a new core resource `doctor_patient` whose record is the doctor (keyed by the doctor's uid, version fixed at 1, as 8.10's subscription). Each write creates one patient; the idempotency key stops duplicates.
- **Decision (user, 2026-12-02, 2a):** only the Clinical Manager and the Sysadmin create (in core's writable sets per role). 13.12 decides whether the Clinical User may.
- **Decision (user, 2026-12-02, 3a):** plain Django steps. Each step re-posts the earlier answers in hidden fields, and the last step is a confirmation page, so nothing is stored. No django-formtools.
- **Decision (user, 2026-12-02, 4a + code):** the first name and the surname are both required, unless staff enter the doctor's reference for the patient (`Patient.reference`, optional, at most 100 characters). With a reference, the names are optional.
- **Decision (user, 2026-12-02, 5):** full delegation, the same as 11.6. I push the three branches and open the PRs, and merge after "merge": core first, then the auto-tag and the re-vendor, then admin, then portal. I run the dev and admindev checks over SSH and push the completion commit.
- **Decision (user, 2026-12-02):** the plan is kept whole (about 2,100 tokens).

## Boundaries & Constraints

**Always:**
- **Releases and branches:** three repos, branch `feat/11-7-manual-patient` in each. Release core 0.47.0 from 0.46.0 (no open core PRs on 2026-12-02; check again before the release). Merge core → admin → portal, then re-vendor from the auto-tag.
- **Write:** one call creates one patient. It carries an idempotency key, so a retried submit never creates two. The answer returns the new patient's UUID and code; no names are logged by either site.
- **Doctor:** an active client of the region, chosen by exact email (`vouchers.service.find_client` / `check_client`). An inactive, erased, unknown or other-region doctor is refused with the same messages as vouchers, before the remote call; the region refuses too (404).
- **Names and reference:** a first name and a surname, or a reference (Decision 4). The region validates them with the `PatientForm` limits (150, 150, 100), trims them, and refuses a create with neither both names nor a reference. It generates the patient code (`generate_code`).
- **Notification:** the doctor gets an email in their language, sent once after the commit through a task (`run_once`), as 8.10's `send_manual_assigned` does. It says that the clinical team created the patient in their account and gives the code, plus the names or the reference.
- **Admin side:** `no-store` on every step. The final POST is `hx-confirm`ed, audited (`AUDITED_VIEWS`, `audit.record_remote` with the doctor's uid as the object, no names), and redirects to the 11.6 patient file. "New patient" is a button on the patient list for those allowed.
- **AD-23:** patient names and references never reach the admin database, logs, URLs, Sentry or task arguments.

**Never:**
- No comments or birth date in the wizard; no work order (11.8); no manual order (13.12).
- No `notifications.Message` row (that model is tied to a work order or an order).
- No django-formtools session storage (the admin's sessions are in its database).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | CM, region EU, an active dev doctor's email, "Ana" "García", confirmed | Patient created with a fresh `EU-` code; the admin shows its file; the doctor gets one email | — |
| Retry | The same confirmed POST sent twice | One patient; the second answer repeats the first | — |
| Unknown email | No EU doctor has it | Form error "No doctor of this region…" | No remote call |
| Inactive doctor | The doctor is deactivated | Form error "…not active" | No remote call |
| Forged doctor | A uid of another region posted at the last step | Refused | 404 from the region / form error |
| Reference only | No names, reference "H-204" | Created; the doctor's list shows the reference | — |
| Missing names | Only a first name and no reference, or a name over 150 | Form error | No remote call; the region refuses too (400) |
| Not allowed | A Clinical User or a sales role | No button; the URL gives 403 | The region refuses too |
| Region down | The remote call times out | "EU not reachable" message, nothing created | Safe to retry (same key) |

</frozen-after-approval>

## Code Map

- Core `mytp_core/contracts/remote.py`: `PatientData` :300, `PatientChanges` :706 (`_exactly_one`), `RemoteWriteRequest` :577 (`expected_version` ≥1 required, `object_id` optional), `RESOURCE_WRITERS` :794, `changes_for` :803. No create model exists yet. Schemas: `contracts/__init__.py:173-207` `SCHEMA_MODELS`, regenerate with `export_contract_schemas`; drift test `tests/test_contracts.py:328-350`.
- Core `mytp_core/access.py:203-247` `PATIENT` and `_PATIENT_WRITABLE`; `Rule(scope, fields, writable)` :85. Version files: `pyproject.toml:7`, `__init__.py`, `tests/test_hub.py`, README release paragraph after 0.46.0's (and the long description line).
- Portal:
  - `patients/service.py:157` `create_patient(doctor, *, first_name, surname, reference, comments, actor)`; `PatientInvalid`; `_check_actor` :144; `admin_actor(uuid)` at `subscriptions/service.py:334`.
  - `patients/forms.py:7` `PatientForm` (the limits to reuse).
  - `integration/subscriptions.py:46-61` `_client` / `load`: the doctor-keyed record to copy.
  - `integration/remote.py:357` `remote_write` (checks, `RemoteWrite` idempotency :339/:461, `_apply` :479 calls `update` then `build` in one transaction); `integration/case_stl.py:95-101` returns a created row's uuid in the answer.
  - `integration/views.py:319` `remote_patients`, `integration/urls.py`.
  - Email to copy: `subscriptions/service.py:973` `enqueue_on_commit(send_manual_assigned, …)`, `subscriptions/tasks.py:221`, `subscriptions/emails.py:249` + `_render` :112, templates `manual_assigned*.txt`; Spanish in `locale/es/LC_MESSAGES/django.po` (then `compilemessages -l es`).
- Admin:
  - `patients/views.py` (`_send` :329, `_audit` :301), `patients/forms.py:48` `_Versioned`, `patients/urls.py`, templates (list gets the button).
  - `interface/remote.py:249` `write`; `interface/remote_sample.py:77` `readable_regions`.
  - `vouchers/service.py:65,80` `find_client`, `check_client`, messages :49-50.
  - `permissions/matrix.py:141,152,236` (`REMOTE_EXCEPTIONS`); `permissions/tests/test_matrix.py:408-455` counts the area's resources, so a new resource updates it.
  - `audit/registry.py:116-118` (add the create view).
  - Multi-step example: `clients/subscriptions.py` review → assign.

## Tasks & Acceptance

**Execution:**
- [x] `../mytp-core` -- the create contract (request fields, answer with `patient_id` and `code`), the access rule per role, schemas, tests, 0.47.0.
- [x] Portal `integration/` -- load the doctor by uid, create through `create_patient` with `admin_actor`, build the answer; view and URL; tests for each matrix row.
- [x] Portal `patients/` -- the email builder, task and templates (en + es), queued on commit; tests (one email, the doctor's language, no send on a refused create).
- [x] Admin `patients/` -- the wizard views, forms, templates, URL, the list button, permission, audit; tests for each matrix row.
- [x] Vendor 0.47.0 into both apps; note the create in AD-23's list of patient writes.

**Acceptance Criteria:**
- Given 0.47.0 vendored, when the three suites run, then they pass.
- Given the deploy, when a Clinical Manager creates a patient for a dev doctor, then it shows in the doctor's patient list with a generated code, the doctor receives the email, and no admin log line, URL or row holds the names.

## Verification

**Commands:**
- `cd ../mytp-core && ../.venv/bin/python -m pytest -q`: all pass; the schemas match.
- Portal (repo root, on the story branch): `FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" DATABASE_URL="sqlite:///$TMPDIR/wt117.sqlite3" ../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line`: 0 failures beyond the known local WeasyPrint ones; `makemigrations --check --dry-run`: none missing.
- Admin: `/private/tmp/claude-501/admin-venv2/bin/python -m pytest -q -p no:cacheprovider` with `SECRET_KEY=ci-only-not-a-secret DEBUG=False SECURE_SSL_REDIRECT=False ALLOWED_HOSTS=localhost,127.0.0.1,testserver DATABASE_URL=sqlite:///$TMPDIR/adm117.sqlite3`, the same two keys and `ALLOW_FAKE_VERIFICATION=True`: all pass. Any new admin app must be in `pytest.ini` testpaths.

**Manual checks (ticket verify):**
- On staging, a Clinical Manager creates a patient for a dev doctor; it appears in the doctor's patient list with a generated code and the doctor receives the email.

**Baselines in the other repos:** mytp-core `e97a1922da84e20bc8ae3112ed49c5cb56a97c82`, mytp-admin `99ad305172d7b9ba49a328da9b82545aab67892f` (checkouts at `../mytp-core` and `../mytp-admin`).

## Review Triage Log

Quick lens (Opus), 2026-12-02. Suites at the build: core 2221, admin 2109, portal 5428 + 11 known local WeasyPrint failures; `makemigrations --check`: none.

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | The doctor's email leaves out the names or reference the frozen Boundaries ask for | medium | decided before review, user to confirm | The plan contradicted AD-23 (adopted: "patient data never enters … email or SMS bodies"; "messages to doctors … identify patients by code only"). The email gives the code and a link only, and the AD-23 amendment says so. If the user wants names in the email, AD-23 needs their explicit change. |
| 2 | A boosted Create that fails with 400 (doctor deactivated between steps, tampered key) shows nothing | medium | patch | htmx 2 does not swap 4xx; `_failed_write` already answers 200 to htmx, the other two paths now do too, with an HX test. |
| 3 | "Start again" posts `step=doctor` and lands on step 2 with empty names | low | patch | Returns to step 1 with the region and email prefilled. |
| 4 | A retry after the doctor is deactivated gets 404 instead of the stored answer | low | reject | `remote_write` loads before the idempotency lookup for every resource (the same for subscriptions); rare, and the fix changes the shared framework. Nothing is created twice. |
| 5 | README typo in the 11.7 section | low | patch | Wording fixed. |

## Staging

- Merged 2026-12-02: mytp-core #15 as `f8f384b26a522d80d6ae7cd5271a7458e2898915` (auto-tag `v0.47.0`), re-vendored from the tag into both apps (same wheel in both); mytp-admin #63 as `adc62d3f3e06803beb02e2073ea57c214db8d590`; portal #182 as `3e5376fdfd678629696904ed58d32efb70fe6cac`.
- CI: core PR green; admin and portal master runs green and deployed to admindev, dev and dev-ae.
- Checks from admindev (2026-12-03; admin rows rolled back, the dev write kept), for the dev test doctor:
  1. A Clinical Manager runs the wizard: each step 200 and `no-store`; the create answers 303 to the new patient's file, which shows `EU-KD54W5GF`.
  2. The same confirmed POST again returns the same patient; dev has one new patient for the doctor (8 in all).
  3. Two audit rows, holding neither the names nor the doctor's email; no URL holds a name.
  4. A Clinical User gets 403 on the wizard and on the create.
  5. On dev the doctor's email was sent once (one `patient_created_by_staff` task effect); its body is code and link only (AD-23, triage row 1).
  6. The throwaway patient `EU-KD54W5GF` was then marked for deletion on dev (the hourly job deletes it in 48 h).
- Correction (2026-12-03): check 3 above picked the new audit rows by primary key, which is a random UUID, so it may have read other rows. Re-run with a time filter on a second throwaway patient (`EU-FQP9KVYJ`, then marked for deletion on dev): two `remote_write` audit rows (the create and the retry), holding neither the names nor the doctor's email; the other checks gave the same results.
- Open: the by-eye look at the wizard, a real Clinical Manager login on admindev (the user creates the accounts), and the user's confirmation of triage row 1 (the email gives no names).
