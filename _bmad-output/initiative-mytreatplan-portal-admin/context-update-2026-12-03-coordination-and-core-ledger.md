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

## Update: 11.14 merged first (user's decision), and what 13.2 needs to do

- 11.14 is merged: core #19 (v0.51.0), admin #67 (2654054), portal #186 (3bc8e95). The user chose to merge 11.14 before 13.2.
- **13.2 core (`feat/13-2-late-transfer`):** the branch is one commit behind master and lacks 0.51.0. Merge master into it, keep the version at 0.52.0 (reserved in `coordination.md`), and keep both `case_file` and your reopen change in the contracts, the README and the tests.
- **13.2 admin #68:** merge master, then:
  - keep both stories' entries in `audit/registry.py`, `audit/tests/test_audit.py`, `conftest.py` (11.14 added `case-files` to `FakeWorkOrders`) and `README.md`;
  - in `interface/tests/test_vendored_core.py`, keep `case_file` in the `RESOURCE_WRITERS` set and keep `test_vendored_mytp_core_has_the_case_file_resource`;
  - re-vendor 0.52.0 from the tag once core merges.
- **13.2 portal:** the same applies to `integration/tests/test_vendored_core.py`, and to `integration/urls.py`/`views.py` if you add a route there.
