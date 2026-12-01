---
title: 'Sale orders across regions'
type: 'feature'
ticket: '1'
created: '2026-12-01'
status: 'built'
baseline_revision: '86dfd9d8ff4781e7ff9794674410bc54fea136b6'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The admin site lists only pending bank transfers (9.18); sales and finance cannot see the orders of every region in one place, and the Commercial Regional Manager is scoped by the signing portal instead of the client's home region (decision 2026-12-01).

**Approach:** Three repos, released core → admin → portal. mytp-core (next minor after 0.43.0) adds a `sale_order` remote list/read resource with a query model for filters, and makes the `REGIONS` scope mean "the client's home region is among the actor's regions, in any portal". The portal serves `/api/v1/remote/sale-orders` (list with filters, single read with lines). The admin replaces the pending-transfers page with a live Sales orders list over every set-up region plus an order file that carries 9.18's mark-paid and cancel, and moves `clients/scope.py` to home region.

## Boundaries & Constraints

**Always:**
- Live reads only (AD-2): nothing of an order is stored on the admin site; answers are `no_store`, every listed record is access-logged by the portal as today.
- Orders listed are those ever placed: `pending_at` or `paid_at` set (open carts and never-placed expired carts are not sale orders). Order date = placed date (`pending_at`, else `paid_at`); newest first; at most `MAX_LIST_RECORDS` (500) per region with the existing truncated banner.
- Filters run on the portal (state, payment method `gateway` incl. free = empty, company, placed from/to, exact reference); the admin's region filter picks which portals are called. Date bounds are whole days in the staff user's zone, sent as UTC instants.
- `REGIONS` scope in core: a single read is granted only when the record's client home region is in `actor.regions` (missing home region → refused `region`); a list is granted on any portal and the portal keeps only records whose client home region is in `actor.regions`. `ALL`/`ASSIGNED` keep the portal-region check. Applies to `pending_transfer` too.
- Roles as 9.18: Sysadmin and Financial Manager ALL (mark paid / cancel through the existing `pending_transfer` write, fresh code, audit); Commercial Manager ALL read; Commercial Regional Manager REGIONS read; clinical roles no rule (403). Matrix and core agree (`remote_access_mismatches` stays empty).
- Patient codes only, never patient names; the client is named on the admin side by `client_uid` → `ClientRecord`.
- Core release: check open mytp-core PRs first (11.2 is being built by the colleague); if master took the version, merge master in and bump. Re-vendor both sites from the GitHub tag.

**Never:**
- No CSV/export on this list. No order copy or cache on the admin site.
- No refund/cancel of paid orders (13.4), no reopening of expired/cancelled transfers (13.2), no Clinical User client scope (13.11).
- Do not remove the `pending_transfer` core resource or change its writer (the file's buttons keep using it); no change to `mark_transfer_paid` / `cancel` services.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| FM lists all | Financial Manager, no filters, dev + dev-ae up | Orders of both regions, newest first, region column | — |
| Filters | state=pending_payment, gateway=bank_transfer, date range | Only matching orders from each called portal | Invalid query param → portal 400, admin shows form error/banner |
| CRM home region | CRM for `eu`; an EU-home client ordered on dev-ae | That order listed; AE-home orders on dev not listed | — |
| CRM single read | CRM `eu` opens an order of an AE-home client | Portal refuses (`region`), admin 404-style message | Access log records refusal |
| Region down | dev-ae unreachable | dev orders listed + banner naming dev-ae | — |
| Mark paid on file | FM, pending transfer order, fresh code | Order paid, file reloads paid, audit row | Stale version → "changed meanwhile"; unreachable → "may or may not" warning (as 9.18) |
| Read-only roles | Commercial Manager / CRM on a pending transfer | No buttons; POST → 403 | — |
| Clinical role | Clinical Manager opens Sales orders | 403 | — |

</frozen-after-approval>

## Code Map

mytp-core (`/home/user/mytp-core`, master 4c2b03f = v0.43.0):
- `mytp_core/access.py` -- `decide` (l.325), `decide_write`, `REGIONS`, `PENDING_TRANSFER` resource (l.119, rule l.244): add `SALE_ORDER` (area `sales_orders`, `financial` = money fields and lines) and the home-region semantics (`decide(..., home_region=None)` + a list helper returning the home regions to keep, or None).
- `mytp_core/contracts/remote.py` -- `PendingTransferData` (l.151) pattern, `RESOURCE_READERS`, `RemoteList`, `remote_list`, `MAX_LIST_RECORDS`: add `SaleOrderData` (all Optional: reference, client_uid, home_region, kind, state, gateway, company_code, net_total, vat_total, total, created_at, pending_at, paid_at, cancelled_at, expired_at, refunded_at, lines), `SaleOrderLineData` (position, code, name, quantity, net, vat_percent, patient_code, work_order_id, included_case), `SaleOrderQuery` (closed model of the filter params).
- `mytp_core/contracts/__init__.py` (`SCHEMA_MODELS`), `mytp_core/schemas/` (regenerate via `export_contract_schemas`), version in `pyproject.toml`, `mytp_core/__init__.py` (l.74 + docstring), `tests/test_hub.py`, README release paragraph. Templates: commits `9675c95`, `a3b2958`.
- Tests: `tests/test_remote_lists.py`, `tests/test_remote_access.py`, `tests/test_contracts.py`, new `tests/test_sale_orders.py`.

Portal (`/home/user/mytreatplan.com`):
- `integration/urls.py`, `integration/views.py` (`remote_pending_transfers` ~l.170 as template) -- new `remote/sale-orders` route (GET list, GET `?id=` read).
- `integration/remote.py` -- `remote_read` l.112, `remote_list` l.166: pass the record's home region to `decide`; for lists use the core list helper and hand the home-region set and the parsed query to the module's `load_all`.
- `integration/transfers.py` -- template module (`load_all`, `load`, `version`, `build`, `_time`); give it `home_region` support for the new REGIONS semantics.
- New `integration/sale_orders.py` -- query over `payments.models.Order` (l.38; `OrderLine` l.134), `select_related('user')`, `user.home_region` (`accounts/models.py:98`), `user.uid` as `client_uid`; lines only on single read.
- Tests: `integration/tests/test_transfers.py` (fixtures `admin_site`, `scope`), new `integration/tests/test_remote_sale_orders.py`, `integration/tests/test_vendored_core.py` (l.202 template). Vendoring: `scripts/vendor-mytp-core.sh`, `requirements.txt:63`.

Admin (`/home/user/mytp-admin`, master 380ed08):
- `orders/transfers.py` (`pending_transfers` l.137 multi-region loop, `can_change` l.88, `_write`, `_audit`, confirm/cancel views with `fresh_code_required`), `orders/urls.py`, `orders/templates/orders/pending_transfers.html`, `orders/tests/test_pending_transfers.py` -- replace the list page with the sales-orders list + file; keep and re-point the confirm/cancel views (redirect to the file).
- `interface/remote.py` -- `read_list` l.179, `read` l.147 (path may carry the query string).
- `interface/remote_sample.py:77` `readable_regions` -- REGIONS-scope roles now read every set-up region.
- `lists/filters.py` (`AdminFilterSet` date-range logic, `DateRangeCheck`) -- reuse the day-bounds/zone logic in a plain form; `lists/views.py` is ORM-only, not usable here.
- `clients/scope.py` (`visible_clients` l.11) -- REGIONS → `home_region__in` user region codes; fix docstring in `clients/views.py` l.13 and tests in `clients/tests/test_clients.py`, `clients/tests/test_subscriptions.py`.
- `permissions/matrix.py` (no grant change; docstrings), `audit/registry.py` (`AUDITED_VIEWS` for moved CHANGE views), `billing` `BillingCompany` for company names/filter choices.
- Core pins: `requirements.txt` l.43, `layout/tests/test_deploy.py` l.57, `interface/tests/test_vendored_core.py`.

## Tasks & Acceptance

**Execution:**
- [ ] mytp-core -- add `SALE_ORDER` resource + rules, `SaleOrderData`/`SaleOrderLineData`/`SaleOrderQuery`, home-region `REGIONS` semantics in `decide` + list helper, schemas, version bump, README, tests -- the contract both sites build on.
- [ ] mytp-core -- open PR, merge on green (CI tags), only after checking open core PRs.
- [ ] Portal `integration/sale_orders.py`, `remote.py`, `transfers.py`, `views.py`, `urls.py` + tests -- serve list/read with filters and home-region scope; pending transfers follow the new semantics.
- [ ] Admin `orders/` (list view + form, file view, templates, urls), `interface/remote_sample.py`, `clients/scope.py`, `audit/registry.py` + tests -- live list, file with mark-paid/cancel, home-region clients scope.
- [ ] Both sites -- re-vendor from the tag, update the three pins each side, admin PR merged before the portal PR.
- [ ] Tests for every I/O matrix row on the side that owns it (core decide, portal filters/scope, admin list/file/banners/roles).

**Acceptance Criteria:**
- Given a Financial Manager on staging, when they open Sales orders, then dev and dev-ae orders appear in one list filterable by state, payment method, company, date and region, with no export button.
- Given a pending bank-transfer order, when a Financial Manager opens its file and marks it paid with a fresh code, then the file shows it paid and the audit log names who and when.
- Given a Commercial Regional Manager for EU, when they open Sales orders or the clients list, then only EU home-region clients and their orders appear, from every portal.
- Given the old pending-transfers URL, when visited, then the Sales orders list opens (the menu entry `sales_orders` is the list), with a quick link filtering pending bank transfers.

## Implementation Notes

- Baselines: portal `86dfd9d8ff4781e7ff9794674410bc54fea136b6` (branch `claude/gallant-goldberg-3yuwxl`), mytp-core `4c2b03f76c6f7ee288b92ad503f92afb933e1541`, mytp-admin `380ed08aec1e4d277a00941d2f5aa03fccf71383` (both on new local branch `feat/13-1-sale-orders`).
- Implementation is local only: no push, no PR, no tag. Bump core to 0.44.0 locally; to test the sites, build the core wheel locally (`python -m build` or `pip wheel` in /home/user/mytp-core) and install it into each site's environment, and update the three version pins on each side to 0.44.0. The GitHub release and re-vendoring from the tag happen at finalize.
- Portal venv: /home/user/mytreatplan.com/.venv. PostgreSQL is running (user/password mytp/mytp; dbs mytreatplan, mytp_admin). Admin tests need the CI env listed in `../context-update-2026-11-30-8-10-5-18-done.md` (Cross-repo release recipe, item 4).
- House rules: do not import a `_private` name from another module (make it public). Commit nothing; leave changes in the working trees.

## Plan Change Log

## Review Triage Log

Pass 1 (quick lens, 2026-12-01): 5 findings: high 0, medium 2, low 3, false 0, maybe-false 0. Routes: patch 4, rejected 1.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | Admin fake portal (`conftest.py` `transfer_data` default `home_region='eu'`, `_home_ok`) lists an order with no client to an EU regional manager, and `test_a_regional_manager_lists_the_orders_of_their_home_region_from_every_portal` asserts it | medium | patch | Real portal never lists it (`in_home_regions` filters `user__home_region__in`; portal test `test_an_order_with_no_client_is_for_the_all_roles_only`). The admin test locks in the opposite of AC 3. Fix the fake (no client → `home_region` None, dropped for REGIONS) and the assertion. |
| 2 | `permissions/matrix.py` `READ_ONLY_RESOURCES` turns off the writer comparison in both directions | medium | patch | Only `changers - writers` needs ignoring; as written a future core rule giving `sale_order` writable fields would go unreported. Keep the `writers - changers` direction. |
| 3 | Payment-method filter is hard-coded and lacks the portal's `fake` gateway | low | rejected | `fake` is a test gateway outside core `BILLING_GATEWAYS` (the billing rules cannot offer it); only staging test orders show the raw code. Cosmetic, staging-only; adding a production filter choice for it is clutter. |
| 4 | `SaleOrderQuery._a_range_is_ordered` message says the opposite of the fault | low | patch | Direct one-line text correction. |
| 5 | Portal `integration/remote.py` module docstring still documents the old `remote_list` / `load_all(limit)` signatures | low | patch | Direct docstring correction. |

## Design Notes

- Why change `REGIONS` instead of adding a scope: the user's decision is "home region for every area"; one meaning avoids a matrix/core scope mismatch (`SCOPES` must equal on both sides). Only `pending_transfer` uses `REGIONS` in core today.
- Safe default: a REGIONS single read with no home region passed is refused, so a module that forgets it fails closed.
- Query sketch: `?state=paid&gateway=bank_transfer&company=ES01&placed_from=2026-11-01T00:00:00Z&placed_before=...&reference=AB12CD34E`; the portal validates with `SaleOrderQuery` (unknown key → 400).

## Verification

**Commands:**
- core: `python -m pytest -q` -- green; schema files regenerated with no diff afterwards.
- portal: `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan python -m pytest -q -p no:cacheprovider --tb=line` -- full suite green on PostgreSQL.
- admin: CI env from `context-update-2026-11-30-8-10-5-18-done.md` + `python manage.py makemigrations --check && python -m pytest -q` -- green on PostgreSQL.

**Manual checks (if no CLI):**
- Staging (user's colleague): the ticket's verify line.
