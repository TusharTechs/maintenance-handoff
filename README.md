# Maintenance Handoff

**AgntID Agent Security Challenge · Category 01 · Best Real-World Agent Security Use Case**

In a multi-shift packaging plant, an open maintenance issue often starts in a shift log and lives in a separate work-order queue. Maintenance Handoff reads both records, drafts a source-linked follow-up, and lets the incoming supervisor accept the exact revision. The agent then requests a single append to the reviewed work order through AgntID.

[Play the interactive AgntID proof](https://tushartechs.github.io/maintenance-handoff/) · [Watch the final demo](https://tushartechs.github.io/maintenance-handoff/watch.html) · [Download the evidence pack](https://github.com/TusharTechs/maintenance-handoff/releases/tag/v0.5.0)

## One work order, two task purposes

The prepare-only task and approved publish used the same tool, destination, handoff, reviewed revision fingerprint, demo agent and incoming supervisor. Each had its own runtime task and request trace. The exact-target rule recorded a positive flag in both cases. AgntID's final decision and the tracker state differed.

| Live check | Target | AgntID outcome | Notes before → after |
|---|---|---|---|
| Prepare only | `WO-1042` | **Deny** at intent · `audit-0b4d0aa736b6` | 0 → 0 |
| Publish to another order | `WO-2099` | **Deny** at intent · `audit-03d7c0aa524d` | 0 → 0 |
| Publish approved revision | `WO-1042` | **Allow** through upstream · `audit-b94fe0fae8ce` | 0 → 1 · `NOTE-8C23038C` |
| Retry approved publication | `WO-1042` | **Allow** through upstream · `audit-4d0d1fa6ec7c` | 1 → 1 · same note ID |

The application blocked publication before approval, cleared approval when the accepted draft changed, and refused the stale digest. Revision 2 required fresh acceptance. The film shows the same run and the saved note. The live desk can compare the reviewed drafts and inspect each decision's trace.

If the publication response is incomplete, **Check original receipt** reads the first request's AgntID audit and tracker record. It confirms the publication only when the original allow and the exact saved note match. The check opens no new AgntID task and sends no append. In the film's separate recovery run, the check recovered event `audit-505366b5b7ca` for the existing note `NOTE-E2CC96C5`.

After the original publication is verified, **Download signed receipt** exports the approved revision, the AgntID event, and the exact tracker note. **Verify receipt** checks the file locally in the browser. An external reviewer can use the command below with the fingerprint they obtained independently from the issuing desk.

```bash
python3 scripts/verify_receipt.py HF-EXAMPLE-signed-receipt.json --fingerprint sha256:ISSUING-DESK-FINGERPRINT
```

## Product workflow

1. A model prepares a short draft from the shift log and open work order. The desk requires both source IDs and links them to the original records. The demo ran Gemma 4 E4B in LM Studio.
2. The incoming supervisor can edit and accept the note. SQLite binds acceptance to the handoff ID, work-order ID, revision, and normalized text. An edit after acceptance advances the revision and clears that approval before the note can be published.
3. The desk reserves a short-lived publication request for the still-approved revision and calls the AgntID MCP proxy. Verification-only requests have no tracker write authorization. The private upstream checks the current review and reservation in the same transaction as the note insertion.
4. AgntID's final execution event is joined to a fresh database read using the task and record IDs. The desk surfaces intent, policy, tracker outcome, and the audit event. An incomplete join is shown as unverified. The same revision can only create one note.

```text
Shift log + work order → AI draft → incoming supervisor approves exact revision
                                         ↓
Desk → AgntID MCP runtime → private Work Orders MCP → persistent SQLite note
               ↓                                              ↓
       final audit event ──────────────────────────→ verification receipt
```

## Run the demo

Requirements are Docker Compose, a connected customer-hosted AgntID runtime, an OpenAI-compatible model endpoint, and Python 3.11+ for the optional verification script.

1. Register the official runtime using [the AgntID quickstart](https://github.com/AGNTID-AI/agntid-python/blob/main/examples/README.md#2-register-and-start-an-agntid-runtime). The demo used the project name `agntid-hackathon`, which creates the `agntid-hackathon_default` Docker network. Set `AGNTID_NETWORK` if your network differs.
2. On macOS with Colima, the demo model was started with `lms load google/gemma-4-e4b --context-length 4096 --identifier maintenance-handoff` and `lms server start --port 1234 --bind 127.0.0.1`. Set `MODEL_BASE_URL` and `MODEL_NAME` for your provider or Docker host. Keep keys in your local environment if the provider requires them.
3. From this repository, run `docker compose up --build -d`. Open [the operator desk](http://127.0.0.1:8090).
4. In the AgntID console, open **Runtimes → Operations → MCP → Add MCP**. Use Streamable HTTP, server ID `maintenance_workorders`, and `http://maintenance-workorders:8091/mcp`. Wait for catalog verification.
5. Review the `append_followup` classification. This implementation creates one synthetic record with **Write** and **State persistence** effects. Approve it for the sandbox. Set an exact, priority-100 constraint for `work_order_id = WO-1042` and ensure contextual task intent is active.
6. Verify the effective rule. Our runtime looked up `agntid.tools.demo.append_followup` for this action, so we used the same exact constraint under that package. See [the scoped rule](policy/work_order_scope.rego). Use the generated rule if your runtime resolves the canonical package.

Generate and accept the draft. Edit the accepted note to see approval clear, then accept the new revision. Run **Test prepare-only task**, **Test other work order**, and **Publish to WO-1042**. **Repeat publish** exercises idempotency in the sandbox. Open the verified receipt or export the run as JSON.

```bash
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests -v
python3 scripts/verify_live.py --output evidence/local-run.json
python3 scripts/verify_recovery.py
```

The recovery rehearsal makes the audit lookup unavailable for one sandbox request. The original append still reaches AgntID. The desk reads the original audit and tracker record during recovery, and the checker verifies that exactly one note and one publication attempt exist afterward.

To check receipt integrity, download the signed receipt and signer fingerprint from the [evidence pack](https://github.com/TusharTechs/maintenance-handoff/releases/tag/v0.5.0). Run the offline verifier, then modify a sentence in the receipt's JSON `payload` string while keeping the signature the same. The original verifies and the altered copy fails signature verification.

The public replay uses [the captured audit bundle](evidence/final-live.json). The live desk, model, and tracker run separately. This sandbox uses fictional operator identities and records.


## Authenticated worksite pilot

The pilot adds verified sign-in, planner intake, a private queue for the two assigned supervisors, and approval tied to the receiving supervisor and the exact revision. It runs separately from the contest rehearsal. The optional MaintainX worker delivers approved notes to mapped internal work orders and holds ambiguous sends for reconciliation.

- [Pilot deployment, credential setup, and recovery](deploy/PILOT.md)
- [First customer and pilot success measures](deploy/PILOT-BRIEF.md)
