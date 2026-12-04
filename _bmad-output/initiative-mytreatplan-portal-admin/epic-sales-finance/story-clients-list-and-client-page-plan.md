---
title: 'Clients list and client page'
type: 'feature'
ticket: '11'
created: '2026-12-04'
status: 'built'
baseline_revision: '13b94398b0b2e4fda42059e12b6ca87d48a9e380'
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

**Problem:** The admin's Clients area is 8.10's stand-in: find by exact email, and a page with name, region and Subscription. Every role needs one clients list and one client page, which 11.9 then extends with clinical sections.

**Approach:** Admin only, no core release:
- Grow `clients` into a scoped list (filters, email and tax-id search) and a client page built from a section registry. Each section has its own visibility rule, so 11.9 can add sections.
- `visible_clients` gains the Clinical User scope.
- A blind index on the fiscal entity's tax and VAT ids backs the search.
- Ids are masked for roles without fiscal duties.

## Boundaries & Constraints

**Always:**
- One list and one page for all six roles, scoped by `visible_clients`. A page outside the scope is a 404.
  - All clients: Sysadmin, Financial Manager, Commercial Manager, Clinical Manager.
  - Home region: Commercial Regional Manager.
  - Clinical User: clients with a work order assigned to them, not deleted, in core's `LIVE_STAGES` (decision 4).
- Email and tax-id searches are POSTed, as the lists' filters are, so a value never reaches a URL or log.
- Sections: contact data, fiscal entities, shipping addresses, subscription with included cases, contact messages, voucher uses.
  - Clinical roles see contact data, shipping addresses and the subscription. Fiscal entities are always hidden from them (decision 2).
  - Contact messages and voucher uses render only with the `contact_messages` and `vouchers` areas.
- Tax and VAT ids:
  - Shown in full to Sysadmin, Financial Manager and Commercial Manager (decision 1).
  - Every other role sees `•` plus the last 4 characters, applied server-side.
- Fiscal entities and shipping addresses show active rows by default; "Show archived" adds the archived rows.
  - Active rows order by default first, then `used_at` descending, then id.
  - Archived rows order by `archived_at` descending.
- `no-store` on both pages. The 8.10 subscription forms work unchanged.

**Never:**
- No editing client data (AD-2).
- No SQL name search: names are encrypted.
- No orders section: it was split out (decision 3, deferred-work).
- No core or portal change.
- No 11.9 content: maker logins, observations, patients.

**Decisions (user, 2026-12-04):**
1. The full tax and VAT ids go to Sysadmin, Financial Manager and Commercial Manager.
2. The clinical view is contact data, shipping addresses and the subscription.
3. The orders section (needing core `SaleOrderQuery.client_uid`) is split into a later ticket.
4. "Live" means `LIVE_STAGES` and not deleted.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Tax-id search | An EU Commercial Regional Manager types `b-1234 5678`. An EU client's entity has `B12345678`. | The client is listed. Spaces, hyphens and case are ignored, and archived entities and VAT ids match too. | A client of another home region is not listed. |
| Masking | A Commercial Regional Manager opens the page. | Tax id `•••••5678`, and the VAT id likewise. | An empty id shows "—". |
| Full id | The Financial Manager or Commercial Manager opens the page. | Full ids. | — |
| Clinical User | Has a live work order of client A. Client B's work order is approved. | The list shows A only. B's page is a 404. | A work order without `client_uid` is ignored. |
| Clinical page | The Clinical Manager opens a page. | Contact data, addresses and subscription only. | — |
| Show archived | A client has one archived address. | Hidden by default. After the toggle it is shown with its archived date. | — |
| No match | A search matches nothing in scope. | An empty list with a message. | — |

</frozen-after-approval>

## Code Map

Admin (`/home/user/mytp-admin`, master 13b9439). The venv has core 0.54.0, so run `pip install -r requirements.txt` first.

- `clients/scope.py:11` `visible_clients`:
  - The ASSIGNED branch now returns `none()`.
  - Use `WorkloadEntry.objects.live()` (`work_orders/models.py:12`) `.filter(stage__in=LIVE_STAGES, assignee_uuid=user.pk, client_uid__isnull=False).values('client_uid')`.
  - Precedent: the `lists/scopes.py:9` assignee filter.
- `clients/models.py` `ClientFiscalEntity`:
  - Add `tax_id_index` and `vat_id_index` (blank, `db_index`), set in `save()` with `update_fields` handling as `ClientRecord.save` does (`:77-90`).
  - Normalise to uppercase and drop whitespace and `-`, as the portal does (`accounts/models.py:311`), then hash with `mytp_core.crypto.blind_index`. Blank when the id is empty.
  - The migration backfills in `RunPython`: the admin holds its own keys, so no portal re-sync. Fix the docstring at `:125`.
- `interface/events.py:171` `_sync_children` saves each row, so later events keep the index.
- `clients/views.py`, `clients/urls.py`, `clients/templates/clients/`:
  - Replace `find` with an `AdminListView` (`lists/views.py:107`) under URL name `clients`. Keep the `<h1>` "Clients": `permissions/tests/test_matrix.py:319` walks every role.
  - Set `region_field='home_region'` and override the region filter, as `vouchers/views.py:111-143` `UsageFilter` does (`filter_doctor` is the blind-index filter pattern).
  - Columns: name (decrypted per row on the page), email, home region, country, active, joined. Templates to copy: `UsageListView`, `WorkOrderListView`.
  - Remove `find.html` and `FindForm`.
- New `clients/sections.py`:
  - A registry modelled on `permissions/widgets.py` (`register_widget`, `widgets_for`; rendered in `layout/home.html:11`).
  - Each entry is `(key, order, template, visible(user, record), context(request, record))`. Built-ins sit at 10, 20, …; `detail.html` loops over them.
- Clinical roles: `mytp_core.access.CLINICAL_ROLES`. Fiscal precedent: `providers/views.py:49`.
- Contact messages: `contact_messages/scope.py` `scoped_messages(user).filter(email_index=record.email_index)`, linked to each message's page.
- Voucher uses: `vouchers/usage.py` `scoped_redemptions(user).filter(client_uid=uid)`, `order_url`, `voucher_labels`, `usage_url`.
- Subscription: keep `clients/subscriptions.py` `page_context` and `_subscription.html` as one section.
- Tests:
  - `clients/tests/test_clients.py` (41) and `test_subscriptions.py` (40). `:221` `test_the_clinical_user_finds_nobody` must flip.
  - `conftest.py`: `make_staff_user`, `login`, `client_envelope`, `send`, `work_order_data`.
  - `audit/registry.py`: no new change views.

## Tasks & Acceptance

**Execution:**
- [ ] `clients/models.py` + migration -- tax and VAT indexes set on save and backfilled -- the search.
- [ ] `clients/scope.py` -- Clinical User scope, `sees_full_fiscal_ids(user)`, `mask_id(value)`, `is_clinical(user)` -- scope and masking in one place.
- [ ] `clients/sections.py` (new) -- registry and the six built-in sections with their rules -- the include points for 11.9.
- [ ] `clients/views.py`, `urls.py`, `tables.py`, `filters.py`, templates -- the list:
  - Filters: home region, active, joined date range, subscription level, email (exact) and tax id.
  - The page renders sections and a "Show archived" GET flag.
- [ ] `clients/tests/` -- every matrix row per role, the backfill, and a section registered from a test module -- edge cases.
- [ ] Docstrings in `clients/apps.py` and `views.py` -- describe the new area.

**Acceptance Criteria:**
- Given each of the six roles, when they open Clients, then they see exactly their scope's clients, and every row opens a page.
- Given a section registered from another app, when a permitted user opens a page, then it appears in its order with no `clients` template edit.
- Given fiscal entities stored before the migration, when it runs, then a tax-id search finds them.

## Implementation Notes

- Implemented by a Sonnet subagent; admin commit 8913f34 on `claude/gallant-goldberg-3yuwxl`.
- Clinical roles have no tax-id filter (not in their form, ignored if posted): they never see fiscal ids, so the search would be an oracle.
- The subscription level filter matches only clients with a stored `ClientSubscription` row.
- Form errors from the subscription review reach the sections through `request.client_page_state` (documented in `clients/sections.py`).
- Verification (2026-12-04, PostgreSQL 16, CI env): `makemigrations --check` clean; full admin suite 2,574 passed, 1 failed: `calendars/tests/test_holds.py::test_restore_does_not_take_back_a_time_given_away_meanwhile`, which fails the same on untouched master 13b9439 (pre-existing, 12.5's; deferred-work). An earlier run clashed with another pytest on the same test database and is void.

## Review Triage Log

### Pass 1 (quick lens, 2026-12-04): high 0, medium 1, low 0, false 1, maybe-false 0

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `clients/sections.py` `_archive_toggle` builds the "Show archived" link from `request.path`; on a subscription form-error re-render (`subscriptions._page` inside the POST-only `review`) it points at the review URL and answers 405 | medium | patch | Confirmed: `_page` now renders through `views.page_response`, so the sections render inside `review` (`@require_POST`). Fix: link from `record.get_absolute_url()`, plus a test; sent to the implementer. |
| 2 | `clients/scope.py` `mask_id` masks an id of 4 characters or fewer completely, where the plan says "the last 4 characters" | false | reject | Showing the last 4 of such an id would show the whole id, which the masking rule exists to prevent; real tax and VAT ids are longer. No bad outcome. |

## Design Notes

Masking happens in the section's context builder, so a full id never reaches the template of a role that may not see it. A user who opens the archived toggle sees the same masking.

## Verification

**Commands:**
- From `/home/user/mytp-admin`, with the CI env from `.github/workflows/ci.yml`, run `.venv/bin/python -m pytest -q -p no:cacheprovider` on PostgreSQL -- expected: all pass.
- `.venv/bin/python manage.py makemigrations --check --dry-run` -- expected: no changes.

## Staging

- Deploy: admin #74 merged (22f76c7, with admin master and the 12.5 holds-test fix from #75 merged in), deployed to admindev by CI on merge (2026-12-04: test and deploy-staging success). Migration `clients 0005` backfills the fiscal-id indexes. No core release and no portal change.
- Check script (read only, prints counts, True/False and status codes, no personal data): `.handoff/check_1311_admin.py`, run on admindev through `manage.py shell` (command in its header). Dry-run locally on seeded rows (rolled back): every status 200; full id only for Sysadmin, Financial Manager and Commercial Manager, masked for the Commercial Regional Manager; no fiscal section and no tax-id filter for the clinical roles; the Clinical User saw exactly their live assigned clients.
- By hand (the ticket's verify line, without orders: split to a later ticket): as an EU Commercial Regional Manager find an EU doctor by tax id typed with spaces or hyphens and see masked ids, Show archived, contact messages and voucher uses; as a Financial Manager see the full tax id; as a Clinical User see only the clients of your assigned live cases.
- Script run on admindev (2026-12-04, by the user): 4 fiscal entities, all indexed (0 and 0 without index), a typed variant matches. Sysadmin, Financial Manager, Commercial Manager: 7 clients, full id shown, masked not, tax-id search finds the doctor. Commercial Regional Manager (AE only): 2 clients, every page 200; the sample (EU) client is out of their scope, so masking was not exercised. Clinical Manager: 7 clients, no fiscal section, no tax-id filter. Clinical User: 1 client, equal to their live assigned clients. Every status 200.
- Still owed: the by-hand screen check, as a Commercial Regional Manager holding EU (masked ids, the tax-id search with spaces or hyphens, Show archived, contact messages and voucher uses) and as a Financial Manager (full id).
- Done when the user reports the screen check passed.
