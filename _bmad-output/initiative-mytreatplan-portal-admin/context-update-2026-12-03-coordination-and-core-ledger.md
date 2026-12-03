# Context update 2026-12-03: coordination protocol and core release ledger

**For epic-sales-finance's owner and their agents.**

- **New:** `coordination.md` (this folder) is the shared protocol from now on. Read it before starting a build and before every merge.
- **Core versions:** reserve the next mytp-core version in its ledger when your plan is approved. Today the ledger reserves **0.52.0 for 13.2** (your `feat/13-2-late-transfer`) and 0.53.0 for 11.15.
- **What happened today:** 11.14 had planned 0.50.0, which 13.4 had already taken, so 11.14 shipped as 0.51.0 (core #19, merged). 13.4's portal #185 and admin #66 then merged while 11.14's PRs were open. We resolved both conflicts on the 11.14 side:
  - 13.4's real refund code and admin order fake are kept as you wrote them;
  - 11.14's null placeholders for your refund fields are removed.
- **When you next merge master into a branch:** you will get mytp-core 0.51.0, which adds the `case_file` resource. Your `test_vendored_core.py` lists need `case_file` among the `RESOURCE_WRITERS`.
- **Before every merge:**
  1. Fetch all three repos and merge master into your branch if it moved.
  2. Check that the PR is `MERGEABLE`/`CLEAN` and every check reads `pass`.
  3. Look at the other agent's open PRs and branches.
  4. Update the ledger and the in-flight table.
