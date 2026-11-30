# Handoff: 8.8 merged, next 8.9 (2026-11-29)

For the next session, which builds epic-subscriptions 8.9 "Cancellation, downgrade and expiry"
(`/bmad-build 8.9`). Read this first, then follow the workflow as usual.

## Where things stand

- 8.8 "Upgrade to Premium mid-term" is merged to master (PR #165, merge commit 03514ee). Plan:
  `epic-subscriptions/story-upgrade-to-premium-mid-term-plan.md` (status `built`; its Decisions,
  Implementation Notes, Plan Change Log and Review Triage Log are the record).
- Branch `claude/gallant-goldberg-3yuwxl` = master (fast-forwarded after the merge; PR #165 merged, so
  a new PR from it is a new one).
- 8.9 is ready to start (after = [8]); it unblocks 8.10 → 8.11 → 8.12. Its plan file will be
  `epic-subscriptions/story-cancellation-downgrade-and-expiry-plan.md`; read the plans of 8.7 and 8.8
  beside it for continuity (the step-01 rule reads only the `after` plan, 8.8; 8.6/8.7 matter too).

## What 8.9 builds on (from 8.6, 8.7, 8.8)

- Record: `subscriptions/models.py` `DoctorSubscription` (`tier`, `subscription_id`, `started_on`,
  `ends_on`, `billing_period` monthly/upfront, `auto_renew`, `status` active/past_due/cancelled/expired,
  `manual`, `version`). Writes only through `subscriptions.service._write` (version-checked, a
  `SubscriptionChange` row per change). `cancelled`/`expired` statuses exist but nothing writes them yet.
- Change reasons in `service.py`: signup, backfill, manual_assigned, purchase, test_reset, renewal,
  renewal_unpaid, auto_renew, month_unpaid, month_paid, upgrade (8.8).
- Turning auto-renew off already exists (`set_auto_renew`, annual and monthly; the upgrade screen's
  renewal block): annual then drops to Basic the day after `ends_on` (`drop_unrenewed`); monthly keeps
  being charged to `ends_on`, then Basic (`_drop_monthly`). 8.9's "cancel" must be reconciled with this
  (is cancel = auto-renew off plus a status, or something else?) — likely an Open Question.
- Held terms (user decision 2026-11-29): a 12-month commitment binds both parts; the monthly fee is held
  (`_held_fee`: the term order's first line, or after an upgrade the `Upgrade` row's Premium fee).
  Stopping sales of a level blocks renewals only. Entry 14 (8.14) holds the full terms when a catalogue
  row is removed/changed — not built yet.
- 8.8 specifics: `Upgrade` model (migration 0008), annual upgrade = one prorated order applied in
  `activate`; monthly = Premium at once, `_monthly_upgrade` holds the fee; upgrade refused while
  past_due / renewal unpaid / no whole month left (`_months_left(day, ends_on)`). A downgrade in 8.9
  "takes effect at renewal": the renewal (`_renew`, `_prepare_month` renewal month) must then price the
  lower level, and an upgraded term's `_held_fee`/`Upgrade` row must not leak into the next term.
- Included cases (8.13): grants per term (`subscriptions/included.py`), source subscription_term and
  subscription_upgrade; unused cases end with the term; a drop to Basic ends them.
- Epic decisions that 8.9 implements (epic-subscriptions.md Notes, 2026-10-30): cancelling stops the
  next renewal, benefits to the end of the paid term, no refund; a monthly payer who cancels keeps paying
  until the commitment ends; downgrade at renewal; at expiry → Basic, cases already bought keep what was
  paid (order-line snapshots, AD-6).

## Environment (this cloud container)

- The environment's setup script fails: it runs `scripts/web-setup.sh` from `/home/user`, but the repo
  is `/home/user/mytreatplan.com`. The user should change it to
  `cd mytreatplan.com && bash scripts/web-setup.sh`. Until then run that by hand at session start
  (~5 min, background).
- master now vendors mytp-core 0.38.0: after a merge from master run
  `. .venv/bin/activate && pip install -q -r requirements-dev.txt`, or imports fail.
- PostgreSQL (as CI): `service postgresql start`; role/db once:
  `su postgres -c "psql -c \"create role mytp login superuser password 'mytp'\""` and
  `su postgres -c "createdb -O mytp mytreatplan"`; then
  `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan python -m pytest -q -p no:cacheprovider --tb=line`
  (~20 min serial; no pytest-xdist, `-n` fails). The server can stop between turns: "Connection refused"
  errors mean restart it, not test failures.
- A Stop hook asks to commit and push untracked/uncommitted/unpushed work at each turn end; commit only
  the plan file while a subagent is still editing code.

## Still open from 8.8 (not 8.9's work)

- Manual check on dev with Redsys's test terminal: an annual upgrade halfway, a monthly upgrade and its
  next charge (also pending for 8.5, 8.6, 8.7, 8.13, 7.11 — one session on dev could cover them).
- The Spanish strings of 8.8 were drafted by the agent; a person should read them.
- Rejected review findings (low): an upgrade order opened in a month's last day and paid after midnight
  charges the quoted months; no message on a typed URL when Premium is not sold; the plan's
  Implementation Notes first bullet still describes the old proration rule (Decisions are correct).
