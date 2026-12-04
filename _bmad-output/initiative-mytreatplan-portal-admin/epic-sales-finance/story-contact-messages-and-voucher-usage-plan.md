---
title: 'Contact messages and voucher usage'
type: 'feature'
ticket: '10'
created: '2026-12-03'
status: 'built'
baseline_revision: '849e1fdfe90bb8377fdcd12429994639fc7301e2' # mytp-admin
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

**Problem:** The admin site stores every region's contact messages (4.9) and voucher redemptions (8.4), but there is no screen for either one. Commercial staff cannot read a contact message or see who used a voucher, or on which order.

**Approach:** Admin only, with no mytp-core release and no portal change. The plan adds a contact-messages list and detail page in the `contact_messages` area. It also adds a voucher-usage list, reached from the vouchers area, which can be filtered by voucher or by doctor. The voucher's detail page gets a usage section. Both screens read only the admin's stored rows. A Commercial Regional Manager sees a row only when its region is one of theirs. For a contact message, that region is the home region of the client whose email matches the message, or else the portal the message came from. For a redemption, it is the doctor's home region.

## Boundaries & Constraints

**Always:**
- Every list, detail page and usage section filters its rows through the role's scope. The detail views return 404 for a row outside that scope.
- Contact-message pages are `never_cache`. Names, email and phone show only on the detail page; the list shows only the name, never the email or phone.
- Every view is guarded with `VIEW` only, so it needs no `AUDITED_VIEWS` entry.
- A doctor whose `ClientRecord` is missing shows as "doctor record removed". A Commercial Regional Manager never sees that doctor's rows, because the home region is unknown.

**Never:**
- No CSV export on either screen. Contact messages are personal data, and the accounting copy is the only CSV source (decision 2026-12-01).
- No change actions: no deleting or replying to a message, and no editing a redemption.
- No client-page sections. 13.11 builds the client's contact messages and voucher uses.
- No change to the contracts, the event appliers or `vouchers` scoping of the voucher list itself.
- No audit row for reading a message, because local screens have no read-audit precedent.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| CM filters | Commercial Manager, Region = EU, From/To dates | Messages whose scope region is EU, sent within those days (user's zone), newest first | No error expected |
| Doctor's message | Message from dev-ae whose email matches an EU-home client | Scope region EU: seen by an EU Commercial Regional Manager, not by an AE one; detail links to the client page | No error expected |
| Visitor's message | No client matches the email, sent on dev-ae | Scope region = portal (AE) | No error expected |
| Out-of-scope detail | Commercial Regional Manager opens another region's message or usage URL | 404 | Not found, nothing shown |
| Usage per voucher | Voucher detail of a used voucher | Section: doctor, order reference (link to the sales-order file), state, amount, date; out-of-scope doctors left out | No error expected |
| Usage per doctor | Usage list filtered by doctor email (blind index) or a doctor link | That doctor's redemptions across vouchers | Unknown email → empty list |
| Erased doctor | Redemption whose `client_uid` has no ClientRecord | "doctor record removed" for all-scope roles; hidden for regional ones | No error expected |
| No access | Financial Manager / clinical roles on contact messages | Not in menu; 403 by `area_required` | Standard 403 |

</frozen-after-approval>

## Code Map

Admin (`/home/user/mytp-admin`, branch `claude/gallant-goldberg-3yuwxl` = master 849e1fd):
- `contact_messages/models.py`: `ContactMessageRecord` has `region` FK, encrypted names, email, phone and country, `email_index`, the answers and `sent_at`. It has no `created`, `status` or `get_absolute_url`. Add `get_absolute_url`. `apps.py` has the docstring "No page here", which needs updating.
- `clients/models.py`: `ClientRecord.home_region` (l.41, a 2-character code) and `email_index` (l.47). `clients/scope.py` has `visible_clients(user)` (all / home_region__in / none) and `full_name(record)`.
- `lists/views.py` `AdminListView`: `area`, `model`, `table_class`, `filterset_class`, `region_field`, `date_field`, `region_filter_field` and `get_base_queryset`, at l.110-191. `scope_queryset` filters `f'{region_field}__in'` on region codes, so an annotation of a code works. `lists/tables.py` `AdminTable` needs the `id`, `created`, `status` and `view_more` columns. Use `CreatedColumn(accessor='sent_at'/'at')`, and map the status column to `state` or "—".
- Template to copy: `vouchers/views.py` (`VoucherListView` ~l.46-100, `voucher_detail` l.221-234) with `vouchers/templates/vouchers/` and `vouchers/urls.py`. Do not set `central_data`.
- `vouchers/models.py` `VoucherRedemption` (~l.97): `voucher_id` and `client_uid` are indexed, `order_id`, `order_reference`, `state`, `amount`, `currency`, `at`, `region` FK.
- Doctor names: the `orders/sales.py` `_names` pattern (~l.181) and the client link `clients_detail` (~l.232). Order link: `reverse('sales_order_file', args=[region.code, order_id])` (`orders/urls.py:19`). The live file applies its own home-region rule.
- `permissions/urls.py` `IMPLEMENTED_AREAS` (l.12): add `contact_messages`. `permissions/tests/test_matrix.py:211-216` hard-codes the tuple, so update it with the set. `test_every_area_url_per_role` (l.319) expects a 200 and the area heading.
- `permissions/matrix.py`: grants already exist (Commercial Manager all, Commercial Regional Manager regions, Sysadmin; no Financial Manager on contact messages; vouchers also includes the Financial Manager). Change only docstrings if they mention "no page".
- `mytp_admin/urls.py`: include the new `contact_messages.urls`.

## Tasks & Acceptance

**Execution:**
- [ ] `contact_messages/scope.py` (new) -- `scoped_messages(user)`: annotate `scope_region` as `Coalesce(Subquery(ClientRecord home_region where email_index = OuterRef('email_index'))[:1], F('region__code'))`, then `scope_queryset(..., region_field='scope_region')`. Also annotate the matching `client_uid` for the detail link. -- one source for list and detail scope.
- [ ] `contact_messages/views.py`, `urls.py`, `templates/contact_messages/{list,detail}.html`, `models.py`, `apps.py` -- List: an `AdminListView` with `area='contact_messages'`, `date_field='sent_at'`, and a Region filter on `scope_region` limited to the user's regions. Columns: sent, name, portal, region and the three answers. Detail: every field decrypted, the portal, and a "client" link when the email matches a visible client. Both views `never_cache` and `VIEW`. -- S2.
- [ ] `vouchers/usage.py` (new), `vouchers/views.py`, `vouchers/urls.py`, `vouchers/templates/vouchers/{usage,detail}.html` -- `scoped_redemptions(user)` = redemptions whose `client_uid` is in `visible_clients(user)` (all-scope roles also keep the uids with no record). Add a usage list at `vouchers/usage/`. Its filters are voucher code, doctor email (blind index → uids), state, region and dates on `at`. Each doctor cell links to the list filtered on that doctor (`?client=<uid>`). Columns: date, voucher code (link to the voucher), doctor, order reference (link to the sales-order file), state, amount, currency. Add a "Usage" section to the voucher detail with the same scope, plus a "Voucher usage" link from the vouchers list. -- S6.
- [ ] `permissions/urls.py`, `permissions/tests/test_matrix.py` -- implement the area and update the hard-coded tuple.
- [ ] `contact_messages/tests/test_pages.py`, `vouchers/tests/test_usage.py` (new) -- cover each row of the I/O matrix, plus N+1-safe name lookups (one ClientRecord query per page).

**Acceptance Criteria:**
- Given a Commercial Manager, when they open Contact messages, filter by region and dates and open a row, then they see the message with its answers and the portal it came from.
- Given a used voucher, when a Commercial Manager opens it, then they see each doctor who used it, with links to that doctor's usage and to the order.
- Given a Commercial Regional Manager for EU, when they open either screen, then they see no row whose scope region is not EU, and the out-of-scope detail URLs return 404.
- Given the full admin suite on PostgreSQL with the CI env, when it runs, then it passes.

## Implementation Notes

- Built on admin `claude/gallant-goldberg-3yuwxl` from master 849e1fd: PR mytreatplan/mytp-admin#71 (6ad486f), master merged in after 12.1 (core 0.54.0, 7522bdb), merged 2026-12-04 as eda435c. Sonnet implemented; review fixes went to the same implementer.
- The usage list's Region filter means the doctor's home region, the same rule as the scope (redemptions have no region column of their own).
- A GET to the usage list carries only `?client=<uid>`, from the doctor links, as a hidden filter field. `lists/templates/lists/list.html` now renders hidden filter fields without a label, which is a shared-template change.
- Order links appear only for roles with `sales_orders` access. The order file applies its own home-region rule.
- Full admin suite on PostgreSQL with the CI env: 2,367 passed; after merging master (12.1), 2,414 passed. CI green.

## Plan Change Log

## Review Triage Log

Pass 1 (Quick lens): 5 findings. 0 high, 1 medium, 4 low, 0 false, 0 maybe-false. All 5 routed to patch, sent to the same implementer.

| # | Finding | Verdict | Route | Evidence / action |
|---|---|---|---|---|
| 1 | The usage list shows a raw voucher UUID when the voucher belongs to another region than the user's | medium | patch | `voucher_labels` scopes by `Voucher.region` while rows are scoped by home region (EU-home doctor on an AE voucher). Show the code always; link only in scope. |
| 2 | `UsageListView.get` reads `?voucher=` though no link uses it | low | patch | Lists carry filters in POST only (`lists/views.py` docstring). Read only `client`. |
| 3 | The usage page's title and heading are "Vouchers" | low | patch | It inherits `lists/list.html`'s `area.label`. Give it its own heading and a back link. |
| 4 | The doctor UUID renders as a visible "Doctor UUID" filter | low | patch | A declared `UUIDFilter` renders in the form. Render it as a hidden input. |
| 5 | `scoped_redemptions` mixes the `vouchers` scope with `visible_clients` (`clients` scope) | low | patch | Correct today (`_commercial` grants both alike) but couples two areas. Filter on home regions in the user's regions. |

## Design Notes

A contact message carries no client uid in its contract, so the blind-index match on email is the only link to a doctor. One person can write before and after signing up. Their earlier messages then move into the client's home region, which is the intended reading of "limited by home region". `ClientRecord.email_index` is indexed but not unique on the admin site, so two records in different regions may share an email. The subquery orders by `pk` so the match is deterministic. The detail page links to the client from that same match.

## Verification

**Commands:**
- `cd /home/user/mytp-admin && <CI env from .github/workflows/ci.yml> python -m pytest -q -p no:cacheprovider contact_messages vouchers permissions lists clients` -- expected: pass
- Full admin suite on PostgreSQL with the CI env -- expected: pass, with no other suite running on the same test database.

**Manual checks (if no CLI):**
- On admindev: a Commercial Manager filters contact messages by region and date and opens one, then opens a used voucher and sees its doctors and orders.

## Staging

- Deploy: admin master eda435c deployed to admindev by CI on merge (2026-12-04: test and deploy-staging success). No core release and no portal change, so dev and dev-ae need nothing.
- Check script (read only, prints counts, region codes and status codes, no personal data): `.handoff/check_1310_admin.py`, run on admindev through `manage.py shell` (command in its header). Dry-run locally on seeded rows (rolled back): every page 200, and the Commercial Regional Manager saw only their region's messages and redemptions.
- By hand (the ticket's verify line): as a Commercial Manager, open Contact messages, filter by region and dates and open one; open a used voucher, see its doctors and orders, and follow a doctor link to that doctor's usage.
- Script run on admindev (2026-12-04, by the user): 4 messages (portal eu 3, ae 1; region of scope eu 3, ae 1; 1 matched to a client), 3 redemptions (2 consumed, 1 released). AE Commercial Regional Manager: 1 message, 0 redemptions, every page 200. Sysadmin: 4 messages, 3 redemptions, every page 200 including a used voucher's page. No active Commercial Manager or Financial Manager on admindev, so those rows were skipped (the Sysadmin covers the all-scope reading).
- Still owed: the by-hand screen check above.
- Done when the user reports the check passed.
