---
title: 'Provider cost in the accounting feed'
type: 'feature'
ticket: '8'
created: '2026-12-04'
status: 'built'
baseline_revision: 'portal ef095ef66dd305de6625e6124ea1bdd77befb26f; core 5f1c0706fe37a362f4eb2280462216005d334804; admin fffb38d59eb1f72b4614bc940e27e37c8e478936'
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

**Problem:** Margin reports (13.9) need each sold line's provider cost. The portal snapshots it on every order line (`provider_cost`, `cost_complete`), but the accounting feed does not carry it. The admin's accounting copy accepts each invoice only once, so existing documents cannot be filled in.

**Approach:** mytp-core 0.59.0 adds `provider_cost` and `cost_complete` to the `invoice.issued` line. The portal sends them on every new invoice. A portal command re-sends existing invoices with a higher aggregate version. On such a re-send the admin fills in only the line costs of its stored copy.

## Boundaries & Constraints

**Always:**
- Each line's cost comes from the matching order line, matched by `position`.
- A credit note line sends the original order line's cost negated, with its flag (user, 2026-12-04).
- Manual-invoice lines, and lines with no order line, send `0.00` with `cost_complete: false`.
- The cost is in the invoice currency.
- The writer requires both keys. The reader accepts lines without them, for events already in flight and older portals, and leaves them absent.
- A re-send (`aggregate_version` > 1) of a stored invoice changes only `provider_cost` and `cost_complete` in the stored lines. Every other field of the stored copy is kept.
- A re-send of an invoice the admin never stored (pre-feed) is stored as a new copy (user, 2026-12-04).
- A re-send's aggregate version is above every earlier send of that invoice, even after `purge_outbox`. It comes from the per-aggregate outbox sequence.
- Re-running the command is harmless.
- Release order: core, then admin, then portal. Branch core from master (0.57.0) and reserve 0.59.0 in coordination.md with the plan approval.

**Never:**
- No recompute of costs on the admin site.
- No change to `payment.confirmed` or `refund.completed`, or to the invoice event version.
- No general update path on `AccountingInvoice`: the append-only rule keeps one documented exception, line costs only.
- No portal schema change. Invoice lines stay as they are, and the cost is read at send time.
- No reports. They are 13.9.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| New order invoice | Paid order, 2 lines, one with an incomplete cost | Each line carries its order line's `provider_cost`, and the second line has `cost_complete: false` | No error expected |
| Included case | `included_case` line | Real provider cost, not 0 | No error expected |
| Credit note | Cancel of the invoice above | Costs negated, flags copied | No error expected |
| Manual invoice | `issue_manual` | `0.00`, `false` on every line | No error expected |
| Re-send, stored | Admin holds v1 without costs; portal sends v2 | Lines gain costs; number, buyer and totals unchanged | Line positions differ from the stored ones → `Refused` (invalid_payload), stored copy untouched |
| Re-send, unknown | Pre-feed invoice | Stored as a new copy | Duplicate number → existing `duplicate_number` refusal |
| Old event | v1 line without the cost keys | Stored without them | No error expected |
| Re-run | Command run twice | Second run sends higher versions and leaves the stored copy the same | No error expected |

</frozen-after-approval>

## Code Map

- **Core** `/home/user/mytp-core` (master 0.57.0):
  - `mytp_core/contracts/accounting.py:92-171`: `_LineFields`, `InvoiceLine` (writer, required keys) and `InvoiceLineReader` (optional keys, absent when None via `_without_absent`). Update the module docstring, which says "sent once".
  - `mytp_core/schemas/payload_invoice_issued.json`: regenerate via `export_contract_schemas`.
  - Version in `pyproject.toml`, `__init__.py` and the README, plus a compatibility entry (`README.md` ~l.1121 rules).
  - `tests/` accounting contract tests.
- **Portal** `/home/user/mytreatplan.com`:
  - `invoices/feed.py:72-127`: `_line` and `invoice_payload` add the costs. The order is `invoice.order`, or `invoice.original.order` for a credit note, and `None` means 0/false. `send_invoice` hardcodes aggregate version 1; add `resend_invoice(invoice)`.
  - Cost source: `payments/models.py:187-188` (`OrderLine.provider_cost`, `cost_complete`), set in `payments/service.py:219-227`.
  - `integration/outbox.py:137-165` `record` and `_next_sequence` (per-aggregate, `OutboxAggregate`): derive the re-send version from it without changing `record`'s behaviour for other callers.
  - New command `invoices/management/commands/resend_invoices.py`: every invoice in issue order, batched, one transaction each, with `--dry-run` (count only). The existing command `resume_invoice_numbering` shows the style.
  - Vendor: `scripts/vendor-mytp-core.sh`, `requirements.txt:63`, `integration/tests/test_vendored_core.py:28`.
- **Admin** `/home/user/mytp-admin`:
  - `accounting/events.py:40-81`: `_first_version`, `apply_invoice`, `_new`. For a version > 1 on an existing row, merge the costs by position. `interface/events.py:325-343` already accepts a higher version, so leave it alone.
  - `accounting/models.py:21-116`: `AppendOnlyModel` and `AccountingInvoice.lines` (JSON, no migration). Add one named method that writes `lines` only.
  - `accounting/views.py:127-135` `_line`, `templates/accounting/document.html:67-82`: add a "Provider cost" column marked "incomplete" when flagged, and update the colspan.
  - `accounting/tables.py:204-237`: add `provider_cost` and `cost_complete` CSV columns and bump `LINE_COLUMNS`.
  - Tests: `accounting/tests/test_feed.py:34-61,304`, `test_screens.py:409`, `interface/tests/test_hub.py:561`.
  - Pins: `interface/tests/test_vendored_core.py:24`, `layout/tests/test_deploy.py:57`, `requirements.txt:43`.

## Tasks & Acceptance

**Execution:**
- [ ] `mytp-core` -- add the line fields, docstring, schema, tests, 0.59.0, README compatibility entry -- the contract
- [ ] `mytp-admin accounting/events.py, models.py` -- re-send merge of line costs; refusal on position mismatch; tests for the matrix rows -- store and backfill
- [ ] `mytp-admin accounting/views.py, document.html, tables.py` + tests -- cost column on the detail page and in the CSV -- visible for the staging check
- [ ] `mytp-admin` vendor 0.59.0 + pins -- release
- [ ] `portal invoices/feed.py` + tests -- costs on every kind; `resend_invoice` -- send
- [ ] `portal resend_invoices` command + tests -- backfill
- [ ] `portal` vendor 0.59.0 + pin; feed docstring -- release

**Acceptance Criteria:**
- Given a new paid order on a portal, when its invoice is issued, then the admin copy's lines show each line's provider cost on the document page and in the CSV.
- Given invoices stored on the admin without costs, when `resend_invoices` runs, then their lines gain the costs and nothing else on them changes.
- Given an invalid cost in a payload, when an invoice is issued, then the contract refuses it in tests. No real order path can produce one: a test issues invoices for paid, manual and credit-note documents through the real services.

## Implementation Notes

- Released 2026-12-04: core mytreatplan/mytp-core#26 (54f2bed, tag v0.59.0), admin mytreatplan/mytp-admin#78 (fba9287, deployed to admindev), portal mytreatplan/mytreatplan.com#196 (80cd098).
- `outbox.record(aggregate_version=None)` uses the event's per-aggregate sequence, which `purge_outbox` never resets.
- Full suites on PostgreSQL: core 2,453 passed; admin 2,584 passed (the wheel pin then passed after vendoring); portal 5,968 passed, plus 3 Spanish-string tests from 12.4 that passed after `compilemessages` (the local `.mo` was stale).

## Plan Change Log

## Review Triage Log

Pass 1 (quick lens): high 0, medium 0, low 6, false 1, rejected low 1.
- low, patch: portal README accounting-feed section still says "sent once" and has no line costs or `resend_invoices`.
- low, patch: admin README Accounting section misses the cost column, the CSV columns and the re-send cost fill ("no change to ingest, models").
- low, patch: `resend_invoices` docstring says one transaction per batch; the code uses one per invoice.
- low, patch: `apply_invoice` guard `aggregate_version < 1` is dead (the envelope already requires >= 1).
- low, patch: two over-long docstring lines (core accounting.py, admin events.py).
- low, patch: the resend command test's credit-note assertion passes trivially at a 0.00 cost.
- low, rejected: `fill_line_costs` does not check the cost currency against the stored invoice. The only sender builds it from the invoice currency (`_amount(cost, currency)`), and the fix adds a guard for a state not shown reachable.
- false: "`.handoff/check_138_admin.py` does not exist". It exists in the portal checkout's `.handoff/` (git-excluded, so absent from the diff).

## Design Notes

The re-send reuses `invoice.issued` instead of a new event. The admin's version check already orders sends, so only the applier learns a "fill costs" branch.

The cost is read at send time from order lines. Order lines are append-only in practice and orders are PROTECTed, so no snapshot column is needed on invoice lines.

## Verification

**Commands:**
- `cd /home/user/mytp-core && .venv/bin/python -m pytest -q` -- expected: all pass
- admin full suite on PostgreSQL with the CI env (`.github/workflows/ci.yml`) -- expected: all pass, apart from failures that also fail on master
- portal full suite on PostgreSQL (`DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan`) -- expected: all pass

- Branches are ready: core `feat/13-8-provider-cost`, admin and portal `claude/gallant-goldberg-3yuwxl`. Commit, tag and push nothing; leave every change uncommitted. To test the sites, install the core working tree into each site's `.venv` (`.venv/bin/pip install /home/user/mytp-core`). Bump the version pins in tests to 0.59.0, but leave the vendored wheel and `requirements.txt` alone: the reviewer vendors from the tag. Run targeted test files only; the reviewer runs the full suites. PostgreSQL: `service postgresql start` if it is down.

**Manual checks (if no CLI):**
- Staging: a new dev order's copy on admindev shows provider costs. After `resend_invoices` on dev and dev-ae, an older one does too. Write the script to `.handoff/check_138_admin.py`.

## Staging

Owed (the user runs it; done only when they report it passed):
1. On admindev, run `.handoff/check_138_admin.py` (read only) to get the baseline "with a line that has no cost yet" count.
2. Pay a new order on dev. Its accounting document on admindev shows the Provider cost column, and the CSV has Provider cost and Cost complete.
3. On dev and on dev-ae, run `manage.py resend_invoices --dry-run`, then `manage.py resend_invoices`. Run the script again: "no cost" is 0, and the invoice count and totals are unchanged.
4. Run `resend_invoices` once more on one portal. The script's output is the same.

Baseline run (user, 2026-12-04): admindev holds 9 invoices (all eu, none in ae), all with no cost yet. Steps 2-4 are handed to the user's colleague, who has access to the dev user.
