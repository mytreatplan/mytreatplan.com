---
id: 1
type: bug
title: "Country groups: the two catch-alls look like they overlap"
parent: none
covers: []
after: []
assignee: ""
refined: true
hitl: false
risk: low
severity: P3
---

# Country groups: the two catch-alls look like they overlap

## Description

On the admin site, Catalogue → Country groups shows "Rest of world" and "Rest of Middle East". Both are catch-alls with an empty country list, and they share the same help text, which ends in "(Rest of world)". So staff cannot tell which countries "Rest of Middle East" takes, and the two groups look like they overlap.

They do not overlap. Each group belongs to one region, and the country map puts each country in exactly one region. A catch-all takes only the countries of its own region that no other group of that region lists. The page should make this visible.

## Reproduction

Admindev (user, 2026-12-05):
1. Open Catalogue → Country groups.
2. Open "Rest of Middle East" (ae).

What happens: its countries are empty, and the help text names Rest of world, so nothing shows which countries it serves. What should happen: the region and the countries the catch-all actually takes are visible.

## Cause Hypothesis

`catalogue/views.py` `CountryGroupForm.catch_all` help text says "(Rest of world)" for every catch-all. The list and detail pages show a catch-all's stored list, which is empty by design. Its effective countries are not derived from the country map (the countries of its region minus the other active groups of that region).

## Acceptance Criteria

1. **The region is visible.**
   **Given** the country groups list,
   **When** staff open it,
   **Then** each group shows its region.
2. **A catch-all shows what it takes.**
   **Given** an active catch-all group,
   **When** staff view it in the list or open it,
   **Then** they see "Catches every <region> country in no other <region> group:" followed by the ISO codes. The codes are derived live from the country map (the countries of its region minus the other active groups of that region). An empty result says "none".
3. **The help text is neutral.**
   **Given** the group form,
   **When** staff read the Catch-all help text,
   **Then** it describes the region rule without naming Rest of world.
4. **Tests cover it.**
   **Given** the suite,
   **When** it runs,
   **Then** the derived list is tested for:
   - an eu catch-all and an ae catch-all with disjoint results;
   - a country moved to another group, which drops out of the derived list;
   - an inactive group, whose countries return to the catch-all.

## Notes

- Decision (user, 2026-12-05): log it and build it alongside 11.16, admin only. Full delegation as for 11.16 (push, PR, merge after the coordination.md §3 checks, a staging look on admindev).
