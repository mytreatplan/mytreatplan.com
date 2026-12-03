---
title: 'Manual work order'
type: 'feature'
ticket: '8'
created: '2026-12-02'
status: 'done'
baseline_revision: '3bcda4d5741c803eaed3e7d1b23ab4b42ce7a654'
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

**Problem:** Clinical staff cannot open a case for a doctor. The portal has had `patients.service.create_manual_work_order` since 9.9 (a work order in `pending_payment` that the doctor sees on the dashboard and adds to the cart), but nothing calls it, and it sends the doctor no message.

**Approach:** mytp-core 0.48.0 (after 11.7's 0.47.0) adds a create-only remote write keyed by the patient's UUID, modelled on 11.7's `doctor_patient`. The portal serves it through `create_manual_work_order` with an admin actor and notifies the doctor. The admin site adds a "New work order" wizard: region, patient search, product type and product, a warning that it is a service pending payment, then the new work order's admin file.

## Decisions

- **Decision (user, 2026-12-02, 1a):** a new core resource `patient_work_order` keyed by the patient's UUID, version fixed at 1, matching 11.6's patient key and search rows.
- **Decision (user, 2026-12-02, 2a):** before creating, the region runs the doctor's buyable check (`cart.service.check_work_order` rules: the product among the doctor's subscription offers, the VirtuaOrtho variant, retainers only after a finished treatment). It refuses with that check's message, so the doctor never gets a row they cannot buy.
- **Decision (user, 2026-12-02, 3):** "Initial Case Evaluation is an option for both TPS and VirtuaOrtho (One, DigitalTwin and ODB, but not for retainers)". Product types:
  - TPS = `tps_branded`, `tps_in_house`, `initial_case_evaluation`;
  - VirtuaOrtho = `initial_case_evaluation`, `virtuaortho_one`, `virtuaortho_digitaltwin`, `odb`, `retainers`, `spark_on_demand`.

  The ICE product is listed under both types. The ICE is an evaluation before a One, DigitalTwin or ODB case, never before retainers or Spark on demand (user, 2026-12-02: "Spark on demand doesn't have ICE as well, it is for really simple cases"). `spark_on_demand` is the product "Spark on demand" (a small number of Spark aligners with the planning services); Spark itself is an aligner brand used to build the VirtuaOrtho products, not a product.
- **Decision (user, 2026-12-02, 4a):** the doctor gets a case message (`notifications.Message`, new kind `case_pending_payment` through `case_message`), so it follows the other case emails (language, log, one per version).
- **Decision (user, 2026-12-02, 5a):** two entry points: a "New work order" button on the patient file (patient preselected, the wizard starts at the product type), and one on the work-order list (the full wizard from the region).
- **Decision (user, 2026-12-02, 6):** full delegation as 11.7: push, PRs, merge once CI is green (core, auto-tag and re-vendor, admin, portal), dev and admindev checks over SSH, completion commit.

## Boundaries & Constraints

**Always:**
- **Releases and branches:** three repos, branch `feat/11-8-manual-work-order` in each, started after 11.7 is merged. Release core 0.48.0 from 0.47.0 (check colleagues' open core PRs first). Merge core → admin → portal, then re-vendor from the auto-tag.
- **Write:** one call creates one work order, with an idempotency key so a retried submit never creates two. The answer returns the new work order's UUID and code (13.12 reads them). The region refuses a patient that is not active, a product that is not a case product (`MANUAL_CATEGORIES`), and an erased or inactive doctor.
- **Who creates:** the Clinical Manager and the Sysadmin, as 11.7 (Decision 2a there); 13.12 decides about the Clinical User.
- **Patient step:** reuses 11.6's posted search (`remote.search`, status `active`, one region); search terms never in a URL. The patient's names show only on `no-store` pages and travel in no hidden field: the steps carry the patient UUID and code only.
- **Product step:** only active products of the region, valid today, whose category is in the chosen type.
- **Admin side:** `no-store` on every step; plain Django steps carrying the earlier answers in hidden fields (as 11.7, Decision 3a there), no stored wizard state. The final POST is `hx-confirm`ed and audited (object = the patient UUID; no names), then redirects to the admin work-order file.

**Never:**
- No price, order or cart line is made here (the doctor adds it to the cart; 13.12 makes manual orders).
- No change to the doctor's dashboard or cart.
- No patient creation inside this wizard (11.7 is a separate action).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | CM, EU, an active patient, TPS, an active TPS product, confirmed | A `pending_payment` work order with a code; the admin shows its file; the doctor is notified once and sees it on the dashboard | — |
| Retry | The same confirmed POST twice | One work order; the second answer repeats the first | — |
| Inactive patient | The patient was deactivated after the search | Refused, nothing created | 409 with the message |
| Not buyable | The product is not among the doctor's offers, or retainers without a finished treatment | Refused with the cart's message, nothing created | 409 |
| Not a case product | A forged product id (add-on, other region, inactive) | Refused | Form error / region 400 |
| Not allowed | A Clinical User or a sales role | No button; the URL gives 403 | The region refuses too |
| Region down | Timeout | "EU not reachable", nothing created | Safe to retry (same key) |

</frozen-after-approval>

## Code Map

- Portal `patients/service.py`: `create_manual_work_order(doctor, patient_code, product_id, *, actor)` :846 (takes the patient code; product by UUID via `catalogue.resolver.product`, which also returns inactive products); `WorkOrderRefused` :138; `MANUAL_CATEGORIES` :841; `patient_of` :399; `_check_actor` :144; `admin_actor` at `subscriptions/service.py:334`. It records `work_order.created` in the outbox and sends no message.
- Portal doctor side (no change): `accounts/views.py:406` `home`, `patients.manual_work_orders` :885, `cart/service.py:349` `check_work_order` (refuses `NOT_OFFERED` when the product is not among the doctor's subscription offers, and retainers without a finished treatment), `:382` `add_work_order`.
- Portal integration: `integration/patients.py:72` `load` (patient by UUID; the doctor is `patient.doctor`), `integration/views.py:364` `remote_subscriptions` and 11.7's doctor-patient route (the pattern), `integration/remote.py` `remote_write`, `integration/case_stl.py:95-101` (a created id in the answer).
- Portal notifications: `notifications/models.py:14-24` `KINDS`; `notifications/service.py:35` `STAGES`, `:44` `case_message`; templates `notifications/email/{kind}.txt` + `_subject.txt`; Spanish in `locale/es/LC_MESSAGES/django.po`.
- Core: copy 11.7's `DOCTOR_PATIENT` (`access.py:228-253`; `contracts/remote.py:355-376`, `:820-843`; `RESOURCE_WRITERS` :845); `SCHEMA_MODELS` `contracts/__init__.py:174`; version files `pyproject.toml:7`, `__init__.py`, `tests/test_hub.py`, README.
- Admin:
  - `catalogue/models.py:257` `Product` (`region` :316, `category` :332, `active` :338, `valid_from`/`valid_to` :336-337); `calendars/models.py:14` `PRODUCT_CATEGORIES`.
  - `patients/views.py:150` `patient_list`, `forms.py:18` `SearchForm`, `_row` :132; `interface/remote.py:193` `search`, `:249` `write`.
  - `patients/templates/patients/patient_file.html` (:19-22 header, :90 "Work orders" card); 11.7's wizard views in `patients/` (the pattern).
  - `work_orders` URL `work_orders_detail` (`work-orders/<uuid:uid>/`).
  - `permissions/matrix.py:234` `REMOTE_EXCEPTIONS`; `permissions/tests/test_matrix.py:82,408`; `audit/registry.py:113-118`.
- Tests constraining names: portal `patients/tests/test_manual_work_orders.py`, `patients/tests/conftest.py:58-61`, `integration/tests/test_remote_write.py`, `test_vendored_core.py`; core `tests/test_doctor_patient.py`, `test_contracts.py`, `test_hub.py`.

## Tasks & Acceptance

**Execution:**
- [x] `../mytp-core` -- the create contract (patient UUID record, product id; answer `work_order_id`, `code`), access rule, schemas, tests, 0.48.0.
- [x] Portal `integration/` -- load the patient, create through `create_manual_work_order` with `admin_actor`, build the answer; view and URL; tests for each matrix row.
- [x] Portal notification -- the doctor's message, sent once after the commit; tests.
- [x] Admin -- the wizard (views, forms, templates, URL), the entry buttons, permission, audit; tests for each matrix row.
- [x] Vendor 0.48.0 into both apps.

**Acceptance Criteria:**
- Given 0.48.0 vendored, when the three suites run, then they pass.
- Given the deploy, when a Clinical Manager creates a manual work order for an existing dev patient, then it appears on the doctor's dashboard as pending payment and can be added to the cart, and the doctor is notified.

## Verification

**Commands:**
- `cd ../mytp-core && ../.venv/bin/python -m pytest -q`: all pass; the schemas match.
- Portal: `FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" DATABASE_URL="sqlite:///$TMPDIR/wt118.sqlite3" ../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line`: 0 failures beyond the known local WeasyPrint ones; `makemigrations --check --dry-run`: none missing.
- Admin: `/private/tmp/claude-501/admin-venv2/bin/python -m pytest -q -p no:cacheprovider` with `SECRET_KEY=ci-only-not-a-secret DEBUG=False SECURE_SSL_REDIRECT=False ALLOWED_HOSTS=localhost,127.0.0.1,testserver DATABASE_URL=sqlite:///$TMPDIR/adm118.sqlite3`, the same two keys and `ALLOW_FAKE_VERIFICATION=True`: all pass.

**Manual checks (ticket verify):**
- On staging, a Clinical Manager creates a manual work order for an existing dev patient; it shows on the doctor's dashboard as pending payment and can be added to the cart.


**Baselines in the other repos:** mytp-core `f8f384b26a522d80d6ae7cd5271a7458e2898915`, mytp-admin `adc62d3f3e06803beb02e2073ea57c214db8d590` (branch `feat/11-8-manual-work-order` in each, checkouts at `../mytp-core` and `../mytp-admin`). Edits outside the portal repo and the venvs need the sandbox off. 11.7 (done) is the pattern: `integration/doctor_patients.py`, `patients/tasks.py`, the admin `patients` wizard views and `patient_new.html` (htmx error paths answer 200 to htmx; "Start again" returns to step 1). AD-23: no patient name or reference in an email.

## Review Triage Log

Quick lens (Opus), 2026-12-03. Suites at the build: core 2241, admin 2150, portal 5470 + 11 known local WeasyPrint failures; `makemigrations --check`: none.

Beyond the plan, accepted at triage: a new additive core write code `refused` (409) carries the region's refusal text (the cart's buyable messages, no patient data) so staff see why a create was refused (I/O rows "Inactive patient", "Not buyable").

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `PatientWorkOrderData.code` is max 32 while the portal answers the product code (max 64): a committed create comes back as `bad_answer`, and staff may create it again | medium | patch | Raised to 64 like `WorkOrderData.code`; a core test and an admin test with a 64-character code. |
| 2 | After the create, staff land on the patient file, not the new work order's admin file | low | reject (known deviation) | The admin's work-order file exists only once the region's `work_order.created` event has arrived, after the write answers. The view opens the work-order file when it exists, else the patient file, which lists the new work order live with a message. Meeting the plan line would mean writing `WorkloadEntry` outside the event path. |
| 3 | Every message on the work-order list shows twice | low | patch | The new loop is removed; `lists/list.html` already shows them. |
| 4 | The Create button stays live when the confirmation's live read finds the patient not active | low | patch | The create form renders only for a readable, active patient. |
| 5 | The admin fake answers `WO-NEW00001`, not the product code the portal sends | low | patch | The fake answers the product code; the success message names the patient code. |

## Staging

- Merged 2026-12-03: mytp-core #16 as `85d53088e2675fadf9af47544b120765fa340792` (auto-tag `v0.48.0`), re-vendored from the tag into both apps (same wheel); mytp-admin #64 as `777dc33d7b62e19778456809285b88ba09032234`; portal #183 as `5c539eb39784d13bc44802c188f2f4d903a3cd07`. CI green on all three; deployed to admindev, dev and dev-ae.
- Checks from admindev (2026-12-03; admin rows rolled back, the dev writes kept), on a throwaway dev patient `EU-4K4BX86N` of the test doctor:
  1. A Clinical Manager runs the wizard: posted search finds the patient (`no-store`), the TPS step lists the region's TPS and ICE products, the confirmation warns "pending payment", the create answers 303 to the patient file (triage row 2), and the same POST again returns the same work order.
  2. A VirtuaOrtho One product the doctor's subscription does not offer is refused with the region's message (409 `refused`); nothing created.
  3. Three audit rows; a Clinical User gets 403 on the wizard and on the create.
  4. On dev the work order is `pending_payment` (`SEED-TPSB-SHORT-EUR`, no order), listed by `manual_work_orders` for the doctor's dashboard, passes `check_work_order` (can be added to the cart), and its `case_pending_payment` email was sent once.
  5. The throwaway patient cannot be marked for deletion while that work order exists (`DeletionBlocked`); both stay on dev as test data.
- Observation: the product step lists the region's products in every currency (EUR and USD seeds on dev); one in a currency the doctor cannot buy is refused by the buyable check.
- Open: the by-eye look at the wizard and the dashboard row, and real Clinical Manager / Clinical User logins on admindev.
