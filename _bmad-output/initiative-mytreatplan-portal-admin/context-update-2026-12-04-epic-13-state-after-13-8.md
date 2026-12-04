# Context update 2026-12-04: epic 13 (sales and finance) after 13.8

For the next session in the epic-sales-finance lane. Read it first, then `coordination.md`. The container's
`.handoff/` folder is not in git and may be gone.

## Session rules (user)
- The user gave full delegation (2026-12-04) to push, merge and run staging steps as far as possible. Merge only with
  green CI and after the pre-merge checklist in coordination.md section 3.
- The site branches are `claude/gallant-goldberg-3yuwxl`. GitHub deletes them on merge, so the next push needs `-u`.
  The core branch is `feat/<ref>-<slug>`. Docs-only changes go straight to master.
- Sonnet implements and runs searches; Opus plans, reviews and judges findings. The review lens is quick.
- Run full suites on PostgreSQL. Start the server with `service postgresql start`; the password is `mytp`.
- The admin needs the CI env from `.github/workflows/ci.yml`. Never let two runs share one test database: a
  reviewer's test run broke ours on 2026-12-04, so give review agents their own `DATABASE_URL`.
- Run `manage.py compilemessages -l es` locally after a pull that brings new Spanish strings: a stale `.mo` fails the
  Spanish tests, while CI compiles its own.
- Vendor core with `MYTP_CORE_REPO=https://github.com/mytreatplan/mytp-core.git scripts/vendor-mytp-core.sh vX.Y.Z`
  in each site, then `.venv/bin/pip install -r requirements.txt`.
- Staging needs SSH, which this cloud session lacks. Write read-only check scripts. Steps needing the dev user on the
  servers go to the user's colleague. A story is `done` only when the user reports its check passed.

## Epic 13 state
- Done: 13.10.
- Built, staging check owed: 13.1, 13.2, 13.3, 13.4, 13.7, 13.11, 13.8. Each plan's `## Staging` says what. On
  13.8, the user ran the baseline (admindev: 9 eu invoices, no costs). New order, `resend_invoices` on dev and dev-ae,
  and the rerun are with the colleague. The script `check_138_admin.py` is with the user (a copy was in `.handoff/`).
- To build, all ready now: 13.9 (admin only, no core release), 13.5, 13.16, 13.12, 13.17.
- Then: 13.6 (after 13.5) and 13.13 (after 13.12).
- Last: 13.14 and 13.15, after everything.
- Suggested order: 13.9; then 13.5, 13.6 and 13.16 one at a time (all change the cancel and refund code); 13.12 then
  13.13; 13.17 once agreed with the colleague, whose 11.9 adds sections to the same client page (11.9 is unblocked).
- Core releases are queued in coordination.md's ledger. At this update, 0.59.0 (13.8) is released, 0.58.0 is still
  reserved for 12.7, and the next free version is 0.60.0 unless another row took it.

## 13.8 notes for 13.9
- Each line in the admin's `AccountingInvoice.lines` JSON carries `provider_cost` (an amount in the invoice currency)
  and `cost_complete`. Lines stored before the backfill lack both keys: treat a missing key as incomplete.
- A credit note's cost is the original's, negated. Manual lines carry `0.00` with complete `false`. Subscription lines
  carry `0.00` with complete `true`. Included-case lines carry their real cost.
