# Handoff: 8.9 merged, 8.14 in PR, next 8.10 then 5.18 (2026-11-30)

For the next session after a `/clear`. Read this first.

## Standing delegations from the user (keep applying them)

- **Merge and stage every story built in the session** (user, 2026-11-29: "do merge and staging for all the stories in this session"). For each built story: open the PR from `claude/gallant-goldberg-3yuwxl` to `master` (`gh api repos/mytreatplan/mytreatplan.com/pulls ...`, REST only; no PR template in the repo), subscribe to its activity, merge with `gh api -X PUT .../pulls/<n>/merge -f merge_method=merge -f sha=<head>` once the `test` check is green and it is mergeable, then confirm the master run's `deploy-staging` jobs (dev and dev-ae) succeed (`gh api "repos/mytreatplan/mytreatplan.com/actions/runs?head_sha=<merge sha>"`, then its `/jobs`). Every push to master that passes CI deploys to https://dev.mytpdso.com and https://dev-ae.mytpdso.com (`deploy/README.md`).
- **Push**: commit and push to `claude/gallant-goldberg-3yuwxl` as work progresses (a Stop hook asks for it); while an implementation subagent is still editing code, commit only plan files. After a PR merges, fast-forward the branch to `origin/master` before the next story.
- **Workflow**: `/bmad-build <ref>`; review lens `quick` (pinned). The user answers Open Questions; their answers plus a go-ahead count as plan approval. The user has accepted keeping plans over 1,600 tokens as one plan for subscription stories.
- Commit trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_01FQpV8RZjV4wGDa81fKvY4b`.

## Where things stand

- **8.9** "Cancellation, downgrade and expiry": merged (PR #167, merge 1b21785), deployed to dev and dev-ae. Plan `epic-subscriptions/story-cancellation-downgrade-and-expiry-plan.md` (built). Decisions (user, 2026-11-30): cancel = auto-renew off with a per-period warning and confirmation; downgrade Premium → Advanced only, same period, at renewal (`renews_as`, migration 0009; annual paid early switches on the new term's first day via `switch_renewed_terms`); "subscription ended" email on every drop after auto-renew off; allowed after an 8.8 upgrade. Two low review findings rejected (wording when Advanced stops selling after it was chosen; "Renew now" URL names Premium).
- **8.14** "Hold a subscription's terms": PR #169 open (its head is the commit adding this note; CI reruns for it); subscribed to its activity; a safety-net check-in is scheduled at 12:39 UTC (trigger `trig_01N8FBgR34XXCEb1yj196t54`; delete it once merged). To do: when green, merge, confirm deploy-staging, unsubscribe. Plan `epic-subscriptions/story-hold-a-subscription-s-terms-for-a-running-commitment-plan.md` (built): `HeldTerms` copy per term (migrations 0010, 0011 backfill per user decision (a)), used only while the live row is missing or no longer matches; full suite 5,040 passed.
- Branch `claude/gallant-goldberg-3yuwxl` = PR #169's head. After #169 merges, fast-forward it to master.

## Next: plan 8.10, then 5.18 once 8.14 is merged

- **8.10** "Subscriptions on the admin site" (ready; after 9, 4.6, 3.8, 6.9): subscription in the client record events (4.8, after 6.9's extension); Sysadmin and Commercial Manager assign a manual special subscription (optional end date) through a versioned remote write (4.6), audited; applies at once, stops the paid subscription's auto-renew; refunds are staff decisions (epic-sales-finance). Verify: a Commercial Manager assigns 'Ormco Premium' to a paying Advanced doctor from admindev; dev shows it at once, hides upgrade buttons, auto-renew off; client record shows subscription and dates; audit log has it.
  - Portal side today: `subscriptions/service.py` `assign_manual` (reason `manual_assigned`) and `change()` have no production caller; no remote write for subscriptions in `integration/views.py`. `DoctorSubscription.CROSSES_SITES = True` (AD-5). 8.14's `_check` lets writes through a held copy only when the subscription id and dates match; a staff level change ends the hold.
  - Cross-repo: needs **mytp-admin** (and likely **mytp-core** for the contract). Both are cloned at `/home/user/mytp-admin` and `/home/user/mytp-core` (read for planning). Pushing/merging there needs them attached (`add_repo`, access "push"); merge order core, admin, portal (as earlier cross-repo stories).
- **5.18** "Live-subscription safeguards on the admin site" (epic-catalogue, ready, after 17): admin-side half of the 2026-11-29 hold decision (warn staff before changing/removing a row doctors hold). Plan after 8.14 is merged; 8.14's held copy is the portal behaviour it protects.

## Environment

- Setup script still fails (runs `scripts/web-setup.sh` from `/home/user`); the user should set it to `cd mytreatplan.com && bash scripts/web-setup.sh`. Run by hand at session start if `.venv` is missing (it was run this session).
- PostgreSQL: `service postgresql start` (role `mytp`/db `mytreatplan` exist); full suite: `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan python -m pytest -q -p no:cacheprovider --tb=line` (~24 min, run in background).
- GitHub: `gh api` REST only (GraphQL/porcelain refused); the GitHub MCP tools are retired.

## Still open (not this session's work)

- Manual checks on dev for 8.9 (cancelled annual stays to end then Basic; monthly charged to month 12; expiry keeps a paid case, VirtuaOrtho gone) and 8.14 (remove a held row on admindev, apply, doctor keeps offers and fee; Basic after `ends_on`), plus the older Redsys checks (8.5, 8.6, 8.7, 8.8, 8.13, 7.11).
- Spanish strings of 8.8 and 8.9 drafted by the agent: a fluent read.
