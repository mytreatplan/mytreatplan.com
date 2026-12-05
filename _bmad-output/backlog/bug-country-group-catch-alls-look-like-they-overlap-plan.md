---
title: 'Country groups: the two catch-alls look like they overlap'
type: 'bugfix'
ticket: '1'
created: '2026-12-05'
status: 'done'
route: 'oneshot'
risk: 'low'
review: 'inline'
repos: ['mytp-admin']
---

## Implementation Notes

- `CountryGroup.catch_all_countries()` is the single source of truth. It returns the country-map codes of the group's region, minus the other ACTIVE groups of that region.
- The detail page shows "Catches every <region> country in no other <region> group: …". The list cuts this after 12 codes and adds the count.
- The help text no longer names a group. The region was already shown on the list and the detail page.
- 5 tests; no migration. Suite: 2786 passed, 13 skipped.
- Inline review (main session):
  - The change is correct.
  - Not changed: `billing.BillingRule.group_country_codes` still treats a catch-all as its whole region when it validates billing-rule countries. Raised with the user.

## Staging

- **Merged:** admin #85 (da83fed) after #84. CI and the admindev deploy passed.
- **Read-only check on admindev (2026-12-05):**
  - The list shows the catch-all text for both groups.
  - Rest of world (eu) takes 145 countries and Rest of Middle East (ae) 14 (BH, EG, IQ, JO, KW, LB, MA, OM, PS, QA, SA, TR, YE, ZA), with no overlap.
