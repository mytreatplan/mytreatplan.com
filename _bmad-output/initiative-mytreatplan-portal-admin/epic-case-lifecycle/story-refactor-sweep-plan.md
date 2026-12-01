---
title: 'Refactor sweep (epic-case-lifecycle)'
type: 'refactor'
ticket: '12'
created: '2026-12-01'
status: 'done'
baseline_revision: 'a62d9c11c28127b91cd7f868fda1ef3cca48c1cd'
route: 'full'
route_source: 'auto'
risk: 'low'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** epic-case-lifecycle left cleanup behind. The order emails (9.20) still use their own send path (`cart.emails` + `cart.tasks`, a `run_once` mark, a failure only in the log) beside 10.2's notification service. `notifications.E001` misses an `SMS_SENDER` that cannot be imported (dev, 10.3). One browser test is flaky (`test_chooser.py:64`). Several `deferred-work.md` entries are already done by later stories but not marked.

**Approach:** One portal PR. Move the order emails onto the notifications service as `Message` rows, add an import check for `SMS_SENDER`, steady the flaky test, and mark the settled deferred-work entries. epic-ordering's unfinished entries (9.10, 9.13) have no plans yet, so they deferred nothing here.

**Decisions (user, 2026-12-01):**
- 1a: full move. Order emails become `notifications.Message` rows (nullable `order_id`; `work_order_id`/`work_order_version` nullable; kinds `order_confirmation`/`payment_receipt`; one row per order and kind). `notifications.send` sends them and keeps `sent`/`failed` + reason on the row. No SMS fallback. `cart.emails` keeps the rendering; `cart.tasks.send_order_email` goes. One migration.
- 2a: the portrait's missing version/actor stays deferred to its own story (a version raise makes an open page's save stale: a visible change).

## Boundaries & Constraints

**Always:** the doctor gets the same two order emails as today: same subject, body, language, bank details, PDF attachment and once-per-order rule. Patients by code only; logs carry UUIDs and exception types only (AD-23). An email problem never touches the order or payment. Case-message behaviour (rows, SMS fallback, 10.13 callback) is unchanged.

**Never:** an SMS for order emails; changes to subscription emails (`subscriptions/emails.py`, `subscriptions/tasks.py`); a mytp-core change; deploy or nginx changes; the portrait's version/actor; a data migration for past orders (their `run_once` marks stay; the hooks never fire again for them).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Transfer approved | service order with patient lines | one confirmation, as today; row `sent` | — |
| Paid | service order with its invoice | one receipt with the PDF, as today; row `sent` | — |
| Replay | the hook fires twice | one row, one email | — |
| SMTP refuses | send raises | row `failed` with the exception type; no SMS row; no retry | never raised into the payment |
| Row not written | the insert fails in the hook | the payment still commits; `message not written: kind <k> order <uuid> (<Type>)` logged | savepoint, caught |
| Not due at hook | subscription order, or no patient lines | no row, nothing sent | — |
| Not due at send | confirmation after the order left `pending_payment` or its transfer payment closed | nothing sent; row `failed`, reason `not_due` | — |
| Bad sender | `SMS_SENDER='notifications.sms.TwilioSmsSender.'` | `manage.py check` fails with `notifications.E002` naming the setting, not its value | — |

</frozen-after-approval>

## Code Map

- `cart/emails.py` -- `TEMPLATES`, `should_email`, `_render`, `build_confirmation`, `build_receipt`, hooks `on_transfer_approved`/`on_paid` (registered in `cart/apps.py:20-23`).
- `cart/tasks.py` -- `send_order_email(kind, order_id)`: due checks (confirmation only while `PENDING_PAYMENT` with an open bank-transfer payment), `run_once(kind, order.pk, send)`, failure logged `order email not sent: <kind> order <uuid> (<Type>)`.
- `notifications/models.py` -- `Message`: `work_order_id`/`work_order_version` required; unique (`work_order_id`, `work_order_version`, `channel`); case kinds only.
- `notifications/service.py` -- `case_message` (row + `enqueue_on_commit(send_message)`), `send` (row lock, once, outcome, SMS fallback for a failed email), `_send_email`, `_outcome`.
- `notifications/checks.py` -- E001 fires only when `SMS_SENDER == TWILIO_SENDER`; `sms.get_sender` (`notifications/sms.py:133`) uses `import_string`.
- `patients/tests/browser/test_chooser.py:63-65` -- `search.fill('zzz')`.
- Tests: `cart/tests/test_order_emails.py` (mail.outbox), `notifications/tests/`.

## Tasks & Acceptance

**Execution:**
- [ ] `notifications/models.py` + `notifications/migrations/0005_order_messages.py` -- add `order_id` (UUID, null, db_index); make `work_order_id`/`work_order_version` null; add kinds `ORDER_CONFIRMATION`/`PAYMENT_RECEIPT`; a unique constraint (`order_id`, `kind`) where `order_id` is not null, and a check that exactly one of `work_order_id`/`order_id` is set. Keep the existing constraint.
- [ ] `notifications/service.py` -- `order_message(order, kind)` like `case_message` (own savepoint, `get_or_create` on order and kind, `enqueue_on_commit(send_message)`, never raises; recipient `order.user_id`). `_send_email` builds order kinds through `cart.emails.build(kind, order)` (None = not due → `failed`/`not_due`). `send` never queues an SMS for an order kind. Docstring: re-send by hand = row back to `pending`, then `send_message(<row uuid>)`.
- [ ] `cart/emails.py` -- hooks call `order_message` only when `should_email(order)`; add `build(kind, order)` with the due checks from `cart/tasks.py`; keep the builders and templates; update the docstring.
- [ ] `cart/tasks.py` -- delete; remove its references.
- [ ] `notifications/checks.py` -- `notifications.E002` when `SMS_SENDER` cannot be imported, naming the setting, never its value; hint at `deploy/README.md`.
- [ ] `patients/tests/browser/test_chooser.py:63` -- search `'#'`, a term no code or name holds.
- [ ] Tests -- port `cart/tests/test_order_emails.py` to the rows (every matrix row, PDF, language, codes only, no SMS row, the payment stays paid on a failure); E002 for a bad path and none for both real senders.
- [ ] `deferred-work.md` (planning worktree, with the completion) -- mark DONE: reassign (10.10), both Twilio status-callback entries (10.13), STL deletion with the patient (10.7), stage-history backfill (10.4 shows history from the first recorded change), E002 and the flaky test (10.12).

**Acceptance Criteria:**
- Given a bank-transfer order approved and later paid, when the tasks run, then the doctor has the same two emails as before and the order has two `Message` rows `sent`.
- Given the full suite, when it runs, then it passes; only `cart.tasks` tests are removed, their cases moved to the row tests.

## Implementation Notes

- Sonnet implementer built the plan as written; `cart/tasks.py` removed; migration `notifications/0005_order_messages`.
- Fixed at the diff read (before review): a row ended `failed`/`not_due` (the doctor switched to card before the confirmation went out) is set back to `pending` and queued again when `transfer_approved` fires again, as the old `run_once` path (which spent no mark on a not-due send) did; keeps the Always "same once-per-order rule". Test: the card switch, then the transfer again, sends one confirmation.
- Local runs need `compilemessages -l es` after other stories add Spanish strings (a stale `.mo` failed a subscriptions test).

## Plan Change Log

## Review Triage Log

Quick lens (Opus), 10 findings: medium 2, low 6, false 0, not a finding 1 (the reviewer had no venv), rejected 4; patched 6.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | An order in `pending_payment` at deploy with a `run_once` confirmation mark gets a second confirmation if the hook fires again | low | reject | Only staging data predates the deploy; production starts empty (user, 2026-11-26, 9.8's deferred entry). A legacy-mark guard would add a branch for state production never has. |
| 2 | `cart.tasks.send_order_email` tasks still queued at deploy fail to import | low | reject | Same: staging only; the queue drains within seconds of an approval. |
| 3 | A failed order email no longer logs an error (Sentry); only `info` | medium | patch | `send` logs `order email not sent: <kind> order <uuid> (<reason>)` at error for an order row that ends `failed` (not `not_due`); test asserts it. |
| 4 | Account purge never deletes `Message` rows; `recipient` is PROTECT, so a purge with message rows raises and rolls back the batch | medium | patch | Verified (`accounts/erasure.py` `purge_erased`): pre-existing since 10.2 for case messages, but order rows extend it to almost every ordering doctor. The purge deletes the accounts' rows; test with an order and a case row. |
| 5 | The not-due re-arm deviates from the plan without a change-log entry | low | reject | The fix is a plan edit; recorded in Implementation Notes above. |
| 6 | `subscriptions/tasks.py:2` docstring names the deleted `cart.tasks` | low | patch | Docstring only (no subscription-email change): now says the order emails were like this before 10.12. |
| 7 | E002 catches only three exception types; an importable non-class passes | low | patch | Any exception during import and any non-class value are E002; test with a constant, a missing module and an empty value. |
| 8 | `send` docstring still says every failed email queues an SMS | low | patch | Docstring updated. |
| 9 | The "row not written" test reads the order from memory; it raises before SQL, not a real database error | low | patch (first part) / reject (second) | Now reads the order from the database. A real database error inside the savepoint is the same savepoint pattern as `case_message` (10.2); low, and the fix would be new test scaffolding. |
| 10 | Verification not run by the reviewer (no `.venv` in the checkout) | — | not a finding | Run here: the suites below. |

## Design Notes

- The hooks run in the payment's transaction: the row write has its own savepoint and is caught, as `case_message`, so an email problem cannot roll back a payment.
- The row state replaces the `run_once` mark: once per order and kind by the unique constraint and `send`'s `pending` check.
- `cart.emails.build` keeps the cart-side knowledge (due rules, templates, PDF); `notifications` imports it inside `_send_email` to avoid an import cycle.

## Verification

**Commands:**
- `.venv/bin/python -m pytest -q -p no:cacheprovider` -- expected: the full suite passes (locally only the known WeasyPrint invoice failures).
- `.venv/bin/python manage.py makemigrations --check --dry-run` -- expected: no changes.

## Staging

- Portal PR #175 merged 2026-12-01 as 60431c4; master CI run 46616287102 green (test, deploy-staging dev and dev-ae; PR CI 18m29s). Migration `notifications.0005_order_messages` applied on deploy. No re-provision (no deploy changes).
- Dev checks, 2026-12-01: 1 `check --deploy` on dev shows no `notifications.E002` (only staging's known `mytp_publicsite.E001`) passed; 2 a shell with `SMS_SENDER='notifications.sms.TwilioSmsSender.'` gets E002, the real sender none passed; 3 in a rolled-back dev shell with the locmem backend, a dev bank-transfer order with patient lines: `order_message` wrote a pending row, `send` made it `sent` with one confirmation in the outbox, the patient codes in the body, no patient name (2 checked), no SMS row, nothing left after the rollback passed.
- deferred-work.md: 7 entries marked DONE or SETTLED (10.4, 10.7, 10.10, 10.12, 10.13). The portrait's version/actor stays deferred (decision 2a).
