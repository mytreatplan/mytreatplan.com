---
type: epic
title: "Doctors and staff get help"
parent: initiative-mytreatplan-portal-admin
covers: [P13]
after: []
assignee: ""
risk: medium
---

# Doctors and staff get help

## Description

The support area on the doctor site (FAQ, knowledge base, tickets with attachments stored in the region; follow up and close) and in the admin site (handling and answering doctor tickets and admin-user tickets, kept apart).

## Outcome

Doctors solve or report problems without email; the signal is a ticket opened on staging with an attachment, answered from the admin site and closed by the doctor.

## Requirements

Completed at inception from the initiative's P13 and the source.

## Done when

1. A doctor reads the FAQ and the knowledge base (videos) in their language.
2. A doctor opens a ticket with a screenshot; the attachment stays in the region and is viewed remotely from the admin site.
3. Staff answer and change status; the doctor is notified and can close it.
4. Admin users open tickets of their own, listed apart from doctors' tickets.

## Boundaries

Support only. The knowledge base may start with little content.

## References

- parent — _bmad-output/initiative-mytreatplan-portal-admin/initiative-mytreatplan-portal-admin.md, section Requirements (P13)
- reqs — ../MyTP_Reqs_Def_V1_21Oct2026_v3.docx (parent folder of the repo)
- architecture — the part-2 architecture document (bmad-architecture), once written

## Notes

- Handoff (2026-10-30, epic-doctor-profile inception): this epic adds a "change my country / login email" ticket type and the Sysadmin action that carries it out over a remote write: country only within the doctor's home region and never banned; login email only after the doctor confirms a code sent to the new address; both audited.
- Handoff (2026-11-16, epic-doctor-profile entry 4): when a support ticket is opened, staff will be able to see the doctor's profile photo (user's decision). 6.4 keeps the photo regional and owner-only. This epic adds the staff view through the logged download path (AD-9, a `RemoteAccess` row per view), served from the region and never copied to the admin site.
- Waits on epic 3 because: it needs admin users and roles.
- Waits on epic 4 because: it needs remote API for regional attachments.
- Decision (user, 2026-12-05, inception): the breakdown in tickets.toml (10 entries). 1a FAQ and knowledge-base content edited on the admin site per language and published to the regions like the catalogue snapshot; 2a knowledge-base videos are unlisted YouTube or Vimeo links, and the knowledge base replaces the portal's Tutorials placeholder; 3a every role but the Clinical User handles doctors' tickets, the Commercial Regional Manager only in their regions; 4a statuses Open, In progress, Waiting for you, Closed, the doctor closes at any time and a reply within 30 days reopens a closed ticket; 5a a category select (Using the portal, Orders and payments, Cases, Account changes, Other); 6a admin users' tickets are stored on the admin site and answered by the Sysadmin; 7b notifications by email only (no SMS fallback), never with the ticket's content; 8a images and PDF, at most 5 files of 10 MB per message, staff may attach too; 9a attachments deleted 90 days after the ticket closes, the ticket text kept until the doctor's account is erased; 10a the client page's "Support tickets" section is this epic's (entry 8).
- AD-2 needs rows before entry 1 builds: admin users' tickets (admin site), FAQ and knowledge-base content (admin-owned, published to the regions).
