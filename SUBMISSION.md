# AgntID submission

## Project title

Maintenance Handoff — One Reviewed Work-Order Write at Shift Change

## Project description

Category 01 · Best Real-World Agent Security Use Case

Maintenance Handoff helps an incoming shift supervisor take over an unresolved maintenance issue without assembling the follow-up from scratch. A model reads a shift log and an existing work order, drafts a note citing both, and shows the exact revision for human acceptance. The accepted note is published through AgntID to the existing work order.

We verified the same append action from the same accepted handoff and publication task. AgntID denied WO-2099 at contextual intent validation and the tracker stayed at zero notes. AgntID allowed WO-1042 through policy and upstream execution, and the tracker persisted exactly one copy of the reviewed note. A retry returned the same note ID. The application separately rejected publication before acceptance and a stale review digest.

The project includes a runnable local desk, an isolated MCP tracker, the exact-target policy, a live verification script, and timestamped AgntID audit receipts joined to the stored note. The prototype uses fictional packaging records and simulated supervisor identities with a functioning persistent tracker.

## Reviewer links

- [GitHub project](https://github.com/TusharTechs/maintenance-handoff)
- [Demo video](https://github.com/TusharTechs/maintenance-handoff/releases/download/v0.1.0/maintenance-handoff-demo.mp4)
- [Official submission form](https://docs.google.com/forms/d/e/1FAIpQLScKFrIeHf56iyybDLAzGpvITOEdV0piJar22AAPlxUlrf0PDg/viewform)
