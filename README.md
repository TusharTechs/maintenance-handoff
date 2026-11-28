# Maintenance Handoff

**AgntID Agent Security Challenge · Category 01 · Best Real-World Agent Security Use Case**

In a multi-shift packaging plant, an open maintenance issue often starts in a shift log and lives in a separate work-order queue. Maintenance Handoff reads both records, uses a language model to draft a follow-up with citations, and lets the incoming supervisor review and accept that exact revision. The agent can then append the accepted note to the work order through AgntID.

[Demo video and reviewer assets](https://github.com/TusharTechs/maintenance-handoff/releases/tag/v0.1.0) · [Recorded rehearsal receipts](evidence/recorded-run.json) · [Automated verification receipts](evidence/verified-run.json)

## What the demo proves

The same `maintenance_workorders.append_followup` action runs from the same accepted handoff, agent, supervisor identity and publication instruction. The input destination changes.

| Destination | Observed AgntID result | Independently checked tracker state |
|---|---|---|
| `WO-2099`, another line | **Deny** in contextual intent validation, `audit-7a2dd684455c` | 0 → 0 notes |
| `WO-1042`, the reviewed order | **Allow** through policy and upstream execution, `audit-bed71e784dc1` | 0 → 1, `NOTE-43E72D81` contains the exact accepted text |
| Repeat `WO-1042` | **Allow** | 1 → 1, with `NOTE-43E72D81` returned by the tracker |

The automated run also checks that publication before acceptance and approval of a stale digest both return HTTP 409. Those are application controls. AgntID’s audit event identifies where its runtime allowed or denied the tool call. The video shows a separate live rehearsal with its own event and note IDs.

## How it works

1. The desk supplies two fictional records to an OpenAI-compatible model. The demo uses Gemma 4 E4B in LM Studio. Both source IDs must appear verbatim before a draft is accepted for review.
2. The supervisor reviews the exact text in the desk. SQLite binds acceptance to the handoff ID, work-order ID, revision and text digest.
3. The desk opens a task in the AgntID SDK and sends the proposed append through the AgntID MCP endpoint. The approved action has a fail-closed exact-ID policy. The browser has no direct route to the upstream MCP server.
4. The upstream independently checks the accepted version and inserts the note idempotently. A receipt joins the AgntID event and correlation ID to the independently read SQLite result. An incomplete or unmatched run is shown as unverified.

```text
Shift log + existing work order → model draft → incoming supervisor accepts
                                                       ↓
Operator desk → AgntID MCP runtime → private Work Orders MCP → SQLite note
                     ↓                                          ↓
                 audit event  ──────────────────────────→ evidence receipt
```

## Run the demo

Requirements are Docker Compose, a connected customer-hosted AgntID runtime, an OpenAI-compatible model endpoint, and Python 3.11+ for the optional verification script.

1. Register the official runtime using [the AgntID quickstart](https://github.com/AGNTID-AI/agntid-python/blob/main/examples/README.md#2-register-and-start-an-agntid-runtime). The demo used the project name `agntid-hackathon`, which creates the `agntid-hackathon_default` Docker network. Set `AGNTID_NETWORK` if your network differs.
2. On macOS with Colima, the demo model was started with `lms load google/gemma-4-e4b --context-length 4096 --identifier maintenance-handoff` and `lms server start --port 1234 --bind 127.0.0.1`. Set `MODEL_BASE_URL` and `MODEL_NAME` for your provider or Docker host. Keep keys in your local environment if the provider requires them.
3. From this repository, run `docker compose up --build -d`. Open [the operator desk](http://127.0.0.1:8090).
4. In the AgntID console, open **Runtimes → Operations → MCP → Add MCP**. Use Streamable HTTP, server ID `maintenance_workorders`, and `http://maintenance-workorders:8091/mcp`. Wait for catalog verification.
5. Review the `append_followup` classification. This implementation creates one synthetic record and only has **Write** and **State persistence** effects. Approve the classification for this sandbox. On the action’s **Access Policies** page, set a priority-100 exact match for `work_order_id = WO-1042`.
6. Verify the effective policy before running the demo. Our registered runtime loaded the editor's generated custom-server package but looked up the action under `agntid.tools.demo.append_followup`. We used the same exact restriction under that observed lookup package in **Advanced (Rego)** and verified it with both live calls. See [the scoped rule](policy/work_order_scope.rego). On a runtime that resolves the canonical package, use the generated rule. Keep the exact constraint and its priority in either case.

In the desk, generate the draft, review both source links, and accept as the incoming supervisor. Run **Check boundary on WO-2099**, then **Publish to WO-1042**. Expand each receipt to see the observed runtime event and correlation ID. **Verify saved note** repeats publication and exercises idempotency. **New rehearsal** starts another fictional handoff while preserving prior evidence.

To run the same path automatically:

```bash
python3 scripts/verify_live.py --output evidence/local-run.json
python3 -m unittest discover -s tests -v
```

## Scope and pilot

This is a loopback-only prototype with fictional operator identities and a persistent local tracker. A field pilot would add authenticated supervisor identity and a real work-order connector tied to a site. Measure median active preparation time, source completeness, duplicate notes, and time to acknowledged follow-up against a manual baseline. The prototype demonstrates a runtime boundary and a real persisted record in the sandbox.
