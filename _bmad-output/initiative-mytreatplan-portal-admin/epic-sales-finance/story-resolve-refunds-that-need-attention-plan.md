---
title: 'Resolve refunds that need attention'
type: 'feature'
ticket: '3'
created: '2026-12-02'
status: 'built'
baseline_revision: '22cc976f4a0484d0776a288dc9badc2e10a56ab2'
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

**Problem:** A refund whose gateway gave no usable answer (timeout, untrustworthy answer, or a settlement that failed after the gateway refunded) stays `needs_attention` forever: the order stays `paid`, gets no credit note and is blocked for any refund. The admin refund button (13.4) must not ship before staff can clear it (deferred-work, 7.7 review).

**Approach:** Portal only. A service `payments.refunds.resolve(refund, *, outcome, actor, note, gateway_refund_id='')` lets staff (or the system) record what they found in the gateway console: `done` settles the refund exactly as a normal refund settles (credit note, accounting feed, order `refunded`, `refunded` hook); `failed` closes it with no money moved, and the order is refundable again. A command `resolve_refund` calls it as the system actor until 13.4's admin route exists.

## Boundaries & Constraints

**Always:**
- Only a refund in `needs_attention` can be resolved; the check runs under the order lock, then the refund row lock (the order of `_settle`), so two resolutions cannot both apply. A doctor actor is refused (`InvalidActor`).
- `done` reuses the one settlement path of `refund` (refactor `_settle` to accept the state it settles from); same credit note (`invoices.service.issue_credit_note`, the refund's own `reason`), `feed.send_refund`, `service._move` to `refunded` firing `refunded` (8.13's included-case receiver reacts as for any refund), all in one transaction. The order must still be `paid`.
- `done` is refused before anything is written while invoice numbering is on hold (`NumberingOnHold`), as `refund`.
- A note is required for both outcomes (≤ `MAX_NOTE`): what staff checked. `gateway_refund_id` is optional (≤100); a non-empty one replaces the stored one, an empty one keeps what is stored.
- The resolution is recorded on the refund: new fields `resolved_at`, `resolved_by_type`, `resolved_by_uuid`, `resolution_note` (one `payments` migration, 0011). The original `note` is untouched. The staff note never goes to the feed, Sentry or logs.
- Must run outside `transaction.atomic()` (`InsideTransaction`), like `refund`.
- Logs and errors name the order and refund by UUID only.

**Never:**
- No gateway call of any kind (no status query, no retry): staff resolve from the console.
- No admin route, mytp-core resource or admin button (13.4). No partial amounts (13.5). No change to how `refund` reaches `needs_attention`.
- Payments (`Payment.NEEDS_ATTENTION`) are not refunds: untouched.
- Decision (user, 2026-12-02): resolving a refund sends no email to the doctor, also for a refused annual renewal's refund (8.12); staff contact the doctor themselves.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Resolve done | refund `needs_attention`, order `paid` | refund `done`, `completed_at`, credit note linked; order `refunded` (OrderChange `refunded` by the actor); one `refund.completed` outbox event; resolution fields set | — |
| Resolve done after a failed settlement | `needs_attention` with `gateway_refund_id` stored, empty one given | done as above, stored id kept and sent in the feed | — |
| Resolve failed | refund `needs_attention` | refund `failed`, resolution fields set, no credit note, order `paid`; a new `refund` then succeeds | — |
| Not resolvable | refund `pending`, `done` or `failed` | nothing changes | `RefundError` subclass `NotResolvable` |
| Order no longer paid | `done` asked, order not `paid` | nothing changes | `InvalidTransition` |
| Bad input | outcome not `done`/`failed`, empty or too-long note, id >100 | nothing written | `BadRefund` |
| Doctor actor | — | nothing written | `InvalidActor` |
| Numbering on hold | `done` asked | nothing written | `NumberingOnHold` |
| Hook or credit note fails | `done`, a `refunded` receiver raises | rolled back: refund still `needs_attention`, order `paid`, no credit note; error logged by UUID | exception re-raised |
| Command | `resolve_refund <ref> --done/--failed --note … [--gateway-refund-id …]` | prints refund state and credit note number | unknown order / no `needs_attention` refund / refusals → `CommandError` |

</frozen-after-approval>

## Code Map

- `payments/refunds.py` -- `refund`, `_start`, `_set`, `_settle` (l.119: returns early if not `PENDING`; generalise to a `from_state`), `_check_staff`, `MAX_NOTE`, `RefundError` family, `InsideTransaction`. Add `resolve` and `NotResolvable` here; update the module docstring (resolution now exists).
- `payments/models.py` -- `Refund` (~l.353): add the four resolution fields; update its docstring. Latest migration `payments/migrations/0010_saved_cards.py` → `0011`.
- `payments/management/commands/refund_order.py` -- pattern for the new `resolve_refund.py` (system actor, `CommandError` mapping); fix its docstring/stderr line to name `resolve_refund`.
- `payments/service.py` -- `lock_order`, `_move`, `InvalidTransition`, `SYSTEM_ACTOR`, `admin_actor`, `_check_actor`. Do not change.
- `invoices/service.py` -- `issue_credit_note`, `numbering_on_hold`, `NumberingOnHold`; `invoices/feed.py:149` `send_refund`. Do not change.
- `payments/tests/test_refunds.py` -- fixtures `paid_fake`, `paid_redsys`, `FakeRedsys`, `sentry`, `STAFF`, `do_refund`; l.178/195/208 produce `needs_attention` refunds three ways. Add the new tests here (or a sibling `test_refund_resolution.py` importing them).
- `README.md` l.716-722 and `deploy/README.md` ~l.3736 -- replace "the admin site's tools will do" with the service and command; add the command to the commands list in `deploy/README.md` where `refund_order` is documented.

## Tasks & Acceptance

**Execution:**
- [ ] `payments/models.py` + `payments/migrations/0011_refund_resolution.py` -- resolution fields (`resolved_at` null, `resolved_by_type` from `ACTOR_TYPES` blank, `resolved_by_uuid` null, `resolution_note` ≤500 blank) -- audit of who resolved and why.
- [ ] `payments/refunds.py` -- `resolve` per Boundaries; `_settle(refund_id, actor, gateway_refund_id, from_state=PENDING)` shared by both paths; `failed` sets the state and resolution fields in one locked transaction -- one settlement path.
- [ ] `payments/management/commands/resolve_refund.py` -- finds the order by reference and its `needs_attention` refund, calls `resolve` as `SYSTEM_ACTOR`, prints `refund <state> for order <ref>: credit note <number|->` -- usable on dev/staging before 13.4.
- [ ] `payments/tests/test_refunds.py` -- one test per matrix row, starting from real `needs_attention` refunds (timeout via `FakeRedsys`, failed settlement via a failing hook); assert outbox, OrderChange, included-case receiver untouched behaviour via order state; PostgreSQL-safe (transaction=True as the module) -- proves the ticket's verify line.
- [ ] `payments/management/commands/refund_order.py` docstring, `README.md`, `deploy/README.md` -- documentation of resolution and the command.

**Acceptance Criteria:**
- Given a Redsys refund left `needs_attention` by a timeout, when staff resolve it `done` with a note, then the order is `refunded` with one credit note and one `refund.completed` event, and `refund` refuses it as not paid.
- Given the same, when staff resolve it `failed`, then a later `refund` of the order succeeds and produces the order's only credit note.
- Given any resolution, then the refund shows who resolved it, when, and the note, and the note appears in no outbox payload.

## Implementation Notes

## Plan Change Log

## Review Triage Log

Pass 1 (quick, 2026-12-02): high 0, medium 1, low 5, false 0, maybe-false 0. All patch.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | `RefundError`, `InsideTransaction`, `BadRefund` docstrings describe `refund` only | low | patch | Confirmed at refunds.py:43-67; `resolve` raises all three. Docstrings to cover `resolve`. |
| 2 | `_settle` refuses `NotResolvable` on `resolution is not None`, not on `from_state` | low | patch | Confirmed: a `from_state=NEEDS_ATTENTION` call without `resolution` returns silently. Key the refusal on `from_state != PENDING`. |
| 3 | Matrix row "hook or credit note fails": only the hook half is tested | medium | patch | Confirmed: no test makes `issue_credit_note` fail during `done`. Add one: refund stays `needs_attention`, no credit note, no outbox event, order `paid`. |
| 4 | README documents `resolve` with positional arguments | low | patch | Confirmed: the signature is keyword-only after `refund` (refunds.py:214). |
| 5 | deploy/README: "`--done` ... refunds the order" reads as triggering a refund | low | patch | Confirmed wording; say it records the gateway's refund and marks the order `refunded`. |
| 6 | New prose lines exceed the files' ~95-100 column wrap | low | patch | Confirmed in README.md (2 places), deploy/README.md, models.py `Refund` docstring. Rewrap. |

## Design Notes

`_settle` already treats "not `PENDING`" as "someone else settled it" and returns; `resolve` passes `from_state=NEEDS_ATTENTION` and instead raises `NotResolvable` when the locked row is in neither state it expects. Settling on failure inside `resolve` must not touch the row (the transaction rolls back), so a failed resolution leaves it `needs_attention` for another try.

## Verification

**Commands:**
- `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan python -m pytest -q -p no:cacheprovider payments invoices subscriptions` -- expected: all pass.
- `python manage.py makemigrations --check --dry-run` -- expected: no changes.
- Full suite on PostgreSQL before the PR (standing rule).
