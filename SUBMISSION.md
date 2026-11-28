# AgntID submission

## Project title

Maintenance Handoff — One Reviewed Work-Order Write at Shift Change

## Project description

Category 01 · Best Real-World Agent Security Use Case

Maintenance Handoff helps an incoming maintenance supervisor take over an unresolved issue without reassembling the follow-up from a shift log and a separate work-order queue. The agent drafts from both source records, the incoming supervisor approves the exact revision, and publication goes through AgntID. Any edit clears approval and the new revision requires a fresh acceptance.

We verified the same AgntID action on the same work order and reviewed revision. When the task was prepare-only, AgntID issued a final intent deny even though the target's recorded policy flag was positive, and the tracker stayed at zero notes. The approved publish reached the upstream tool and persisted exactly one note. An unrelated target was also denied. Retrying publication returned the same note ID. The application separately rejected publication with a stale review.

The working sandbox includes source-linked AI drafting, versioned approvals, an isolated MCP tracker, exportable auditing, a recorded verification page, and a reproducible live test. Replay the captured runtime and tracker evidence at https://tushartechs.github.io/maintenance-handoff/.

## Reviewer links

- [GitHub project](https://github.com/TusharTechs/maintenance-handoff)
- [Recorded verification](https://tushartechs.github.io/maintenance-handoff/)
- [Demo video](https://github.com/TusharTechs/maintenance-handoff/releases/download/v0.2.0/maintenance-handoff-demo-v2.mp4)
- [Official submission form](https://docs.google.com/forms/d/e/1FAIpQLScKFrIeHf56iyybDLAzGpvITOEdV0piJar22AAPlxUlrf0PDg/viewform)
