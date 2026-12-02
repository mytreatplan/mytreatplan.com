---
title: 'Accounting copy screens and export'
type: 'feature'
ticket: '7'
created: '2026-12-02'
status: 'built'
baseline_revision: '30493b04aa3d00bed718ef0959d0a09a98bc7e17'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The admin site has held the accounting copy (invoices, credit notes, payments, refunds from every portal, 7.8) since November, but no screen shows it: the Accounting menu item is a placeholder, so finance cannot review or export what the portals issued and collected.

**Approach:** mytp-admin only. Replace the `accounting` placeholder with three list tabs over the local accounting rows (Invoices and credit notes, Payments, Refunds), each with company, region, type and date filters (From/To days and a Month shortcut) and a CSV export, plus a document page for an invoice or credit note. No core or portal change.

## Boundaries & Constraints

**Always:**
- Access from the existing matrix: area `accounting` (view, export) — Financial Manager and Sysadmin, scope all. Every other role gets 403 and no menu item. No matrix change.
- Built on `lists.AdminListView` (paging, htmx filters, `SafeCSVExport` with CSV-injection guard, 10,000-row cap, BOM, `no-store`), `central_data=True`, export as POST to `<url_name>_export`, like `vouchers/`.
- Read-only: the rows are append-only; no form on these screens writes anything.
- Patient codes only: lines show `patient_code`; no screen or CSV carries a patient name (none exists in the copy). The doctor is shown by `client_uid`, linked to the client page when a `ClientRecord` with that UUID exists (erased doctors show the UUID only).
- Date filters are whole days in the staff user's time zone (`AdminFilterSet`); Month (YYYY-MM) means that month's first to last day in the same zone. Invoices filter on `issued_at`, payments on `confirmed_at`, refunds on `completed_at`. Newest first.
- Filters: company (`company_code`, choices from the codes present), region (all set-up regions), type: invoices `kind` (order / manual sale / credit note), payments `gateway`, refunds `manual` (gateway / by hand) and `reason`. Amounts shown with their currency; no cross-currency totals.
- Document page (invoice or credit note): number, kind, company, seller and buyer as issued (decrypted, shown in full: only fiscal roles reach it), lines (code, name, patient code, quantity, net, VAT %, discount, voucher share), VAT groups and totals; a credit note links its original, an invoice lists its credit notes, payments and refunds by `invoice_id`/`credit_note_id`. Payment and refund rows link to their invoice document.

- Decision (user, 2026-12-02): the invoices CSV has one row per invoice line: the invoice's columns (number, kind, issue date, company, region, original number for a credit note, currency, invoice totals) repeated on each line, then the line's position, code, name, patient code, quantity, net, discount, voucher share, VAT % and VAT text. An invoice with no lines still gives one row with the line columns empty. Payments and refunds export one row per record.
- Decision (user, 2026-12-02): the invoices CSV includes the buyer as issued: kind, name (first and last, or legal name), tax id, VAT id and country.
**Never:**
- No change to the accounting ingest, models or retention; no audit of views or exports (none exists for any list; adding one is its own story).
- No cross-region live reads (AD-2: this is the local copy), no edits, no PDFs, no accounting-package formats.
- No Commercial or clinical access.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Filter company + month | FM, rows of ES and IE companies in Nov and Dec | only ES rows issued in that Nov (staff zone) listed | — |
| Month boundary | invoice at 23:30 UTC 30 Nov, staff in Europe/Madrid | listed under December | — |
| Export | FM, filtered list | CSV of the filtered rows with patient codes, no patient names, injection-guarded cells | over 10,000 → back with warning |
| Commercial Manager | any accounting URL or export | 403, no menu item | — |
| Clinical roles, regional manager | same | 403 | — |
| Credit note document | credit note row | page links to the original invoice; the invoice page lists the credit note | — |
| Erased doctor | `client_uid` with no `ClientRecord` | UUID shown, no link; buyer as issued still shown | — |
| Missing document | unknown uid | 404 | — |
| Empty | no rows | empty text | — |

</frozen-after-approval>

## Code Map

- `accounting/models.py` -- `AccountingInvoice` (kind, number, company_code, issued_at, buyer_* encrypted, totals, `lines`/`vat_groups` JSON), `AccountingPayment` (confirmed_at, gateway, invoice_id), `AccountingRefund` (completed_at, manual, reason, invoice_id, credit_note_id). Do not change.
- Line keys (mytp-core 0.44.0 `payload_invoice_issued.json` `InvoiceLine`): code, name, patient_code (optional), position, quantity, list_amount, net, discount_amount/percent, voucher_share, ice, vat_percent, vat_text, tax_category, included_case. VAT group: base, percent, text, vat.
- `lists/views.py` -- `AdminListView` (:96-311; `area`, `model`, `table_class`, `filterset_class`, `region_field`, `region_filter_field`, `date_field`, `central_data`), `export()` (:292), `get_region_choices` (:179). `lists/filters.py:45-70` `AdminFilterSet` (From/To in staff zone; add Month here or in the accounting filterset).
- `vouchers/views.py:80-102,209-233`, `vouchers/urls.py`, `vouchers/templates/vouchers/detail.html` -- the list + detail + export pattern to copy. `billing/views.py:153-177` -- tabs as subclasses with their own `url_name`.
- `permissions/urls.py:11` `IMPLEMENTED_AREAS` (add `accounting`); `mytp_admin/urls.py:39-53` (include `accounting.urls` before `permissions.urls`); `permissions/decorators.py:8` `area_required`; matrix `permissions/matrix.py:108` (no change).
- `permissions/tests/test_matrix.py:213` `implemented` tuple (add `accounting`), :325-342 placeholder and active-menu tests (`/accounting/` must render for FM).
- The invoices export cannot use `AdminListView.export()`'s one-row-per-object as is: override the row building so one invoice yields one CSV row per line, through the same `SafeCSVExport`, BOM, headers and filename; the 10,000 cap counts invoices.
- A manual-sale line's `name` is typed by staff and cannot be checked for patient names by contract (7.8 README note): the export carries it as issued.
- `clients/models.py` `ClientRecord` -- lookup by UUID for the doctor link.
- `conftest.py` -- `make_staff_user`, `staff_user` (per role), `login`, `region`.

## Tasks & Acceptance

**Execution:**
- [ ] `accounting/filters.py` -- filtersets for the three tabs (company, region, type, From/To, Month) -- per Boundaries.
- [ ] `accounting/views.py`, `accounting/tables.py` -- three `AdminListView` tabs (`/accounting/` = invoices, `/accounting/payments/`, `/accounting/refunds/`), each with export; `document` view for an invoice/credit note (`area_required('accounting')`, 404 on unknown) -- the screens.
- [ ] `accounting/urls.py`, `mytp_admin/urls.py`, `permissions/urls.py` -- URL name `accounting` for the invoices tab, register before the placeholder, mark the area implemented.
- [ ] `accounting/templates/accounting/document.html` -- the document page, tabs header shared with the lists.
- [ ] `accounting/tests/test_screens.py` + `permissions/tests/test_matrix.py` -- one test per matrix row with seeded rows (encrypted buyer, lines with and without patient codes); every role's access by `staff_user`; CSV columns per the decisions (one row per line, buyer included, patient codes, an invoice with no lines) -- the ticket's verify line.
- [ ] `README.md` -- the Accounting area: tabs, filters, export columns, who has access.

**Acceptance Criteria:**
- Given seeded feed rows of two companies and two months, when a Financial Manager filters one company and one month and exports, then the CSV holds exactly those rows, carries patient codes and no patient names.
- Given a Commercial Manager, when they open any accounting list, document or export URL, then they get 403 and see no Accounting menu item.
- Given a Sysadmin, then every tab, the document page and the exports work.

## Implementation Notes

## Plan Change Log

## Review Triage Log

Pass 1 (quick, 2026-12-02): high 0, medium 2, low 2, false 0, maybe-false 0. All patch.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | `document` view has no `never_cache`: decrypted buyer page cacheable | medium | patch | Confirmed: views.py `document` has only `area_required` + `require_safe`; clients/views.py:68-71 and orders/sales.py add `@never_cache`. Add it. |
| 2 | Cap test cannot tell invoices from CSV rows | medium | patch | Confirmed: `seeded` invoices have one line each, so rows = invoices. Use multi-line invoices so the CSV rows exceed the cap while the invoices do not. |
| 3 | Document shows "(0.00 %)" on every undiscounted line | low | patch | Confirmed: `discount_percent` is always a string such as "0.00" (contract pattern), truthy in the template. Show it only when the discount is non-zero. |
| 4 | AC tests seed rows directly, not through the feed ingest | low | patch | Confirmed: test_screens.py uses `objects.create`. Add one test that stores an invoice through `accounting.events` (as test_feed does) and checks the list, document and CSV row. |

## Verification

Work in `/home/user/mytp-admin` on branch `claude/gallant-goldberg-3yuwxl` (baseline is the admin repo's commit). Do not commit. PostgreSQL: user `mytp`, password `mytp`, db `mytp_admin`.

**Commands:**
- `cd /home/user/mytp-admin && DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytp_admin python -m pytest -q -p no:cacheprovider accounting permissions lists` -- expected: all pass.
- Full admin suite on PostgreSQL before the PR.
