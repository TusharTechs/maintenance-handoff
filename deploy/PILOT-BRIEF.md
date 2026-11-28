# First customer pilot

**Target buyer** — Maintenance or reliability lead at a multi-shift packaging plant. Start where shift notes live separately from the work-order system and the next supervisor re-enters follow-up details. The day-to-day users are the outgoing and incoming supervisors. The plant’s IT or OT owner controls the pilot environment.

**Workflow** — Start with open, low-risk maintenance observations. The outgoing shift hands over the evidence. The incoming supervisor accepts one exact note. An agent posts it to the existing order only after AgntID approves the scoped task. The operator can inspect the resulting record ID and the decision that allowed it.

**First two weeks** — Start with one line, two named supervisors, and a named owner for approval and reconciliation. Observe the existing process long enough to capture comparable eligible handoffs. Then use the pilot for the same kind of cases and compare the time spent preparing a note, time until the next shift acknowledges it, source completeness, duplicate notes, and discrepancies with the work-order log. Log volumes and exceptions alongside medians.

The planner can export 90 days of draft timings, elapsed time to acceptance, approval revisions, local save time, verified publication time, and MaintainX delivery status. The CSV omits names and note contents. Time active supervisor effort separately in both workflows.

**Decision** — Agree on baseline and success thresholds before the pilot. A starting target is 30% less active preparation time, with no wrong-order or duplicate writes, and the existing incoming review preserved. The timing target is a hypothesis. Use the pilot result to decide whether the site will pay for managed deployment and expand to a second line.

**Product boundary** — The pilot handles administrative maintenance follow-ups. Start with private work orders and a scoped integration account. Pilot delivery readiness depends on customer identity, AgntID and model integration, a test work order, and backup and reconciliation signoff. Move to a managed database and site isolation per customer before expanding to multiple sites under a shared service.
