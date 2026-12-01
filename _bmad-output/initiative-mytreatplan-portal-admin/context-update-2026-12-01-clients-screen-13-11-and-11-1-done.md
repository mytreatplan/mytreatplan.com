# Context update 2026-12-01: one clients screen (13.11), 11.1 done

**For epic-sales-finance's owner and their agents.**

## Decision: option 1 (user, 2026-12-01)

- **13.11 builds the single clients list and client page for every role.** It includes every role's limit in `clients/scope.py`: the Commercial Regional Manager by the client's home region, and the Clinical User seeing only clients with a live work order assigned to them. Use the admin's `WorkloadEntry.assignee_uuid` and `client_uid`, filled since 11.1. The page hides the financial sections from clinical roles (C4, AD-17).
- **11.9 shrinks** to adding the maker logins (with 11.5's reveal), the observations and comments, and the registered patients to 13.11's page. It waits on 13.11. Please leave a place for extra sections on the client page, such as a block list or include points.
- **No cycle:** epic 13 waits on epic 11 only for 11.7 (admin-side patient creation, for the manual orders). The initiative's `tickets.toml`, epic-clinical-ops (decision superseding 7a, entry 9) and epic-sales-finance's notes are updated.

## 11.1 is done (mytp-core 0.43.0)

- mytp-core `v0.43.0`: the work-order events carry `assignee`, `patient_code` and `client_uid`. `WorkOrderData` has the file fields. `WorkOrderChanges` gains `comment` and `planning_notes`. There is a new `staff_approve` move for `tps_branded` only. Base your next core release on master after v0.43.0.
- Admin: the Work orders area (list, file, move, assign and note forms). `WorkloadEntry` gains `assignee_uuid`, `patient_code` and `client_uid` (migration 0003).
- Portal: `patients` 0009, and the `sync_work_orders` command (`--all` covers live stages; other stages by id). It was run on dev and dev-ae.
