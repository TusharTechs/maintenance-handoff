# Deploy a single-worksite pilot

This profile runs a private, authenticated handoff desk and a persistent, append-only ledger. It supports a separate, optional MaintainX delivery worker. Operate it as one instance per worksite with its own data volume, identity roster, private network, and AgntID runtime. Run the contest with the default `compose.yaml`.

## What has been verified

- The contest workflow was rerun against live AgntID with fictional records.
- Tests use signed OIDC ID tokens, provider discovery, PKCE, and a fixture JWKS. They cover session revocation, wrong-audience tokens, absent state, worksite roster membership, case isolation, cross-origin form rejection, and approval by the assigned incoming supervisor.
- MaintainX transport tests use the documented request and response shapes. An uncertain delivery stays on hold until a read-only lookup finds one matching comment by the configured integration user. [MaintainX REST API](https://api.getmaintainx.com/v1/docs)
- SQLite snapshot tests reopen a stored note, reject overwrite, revoke restored sessions, and hold ambiguous deliveries for reconciliation.

A real go-live still requires your site’s identity provider, an approved model and protected AgntID runtime, end-to-end checks on a customer test work order, and a designated operations owner. An enabled MaintainX connector also requires a test organization and verification of comment visibility under the site’s API key.

## Set up the environment

1. Register a confidential OIDC client for the pilot origin and use `https://YOUR-HOST/auth/callback` as its redirect URI. The app uses Authorization Code with PKCE S256 and restricts access to rostered issuer-and-subject identities. Use [the sample roster](worksite.example.json). Planners create cases and assign two different supervisors. Assigned supervisors can draft. Approval, editing, and publication require the assigned incoming supervisor. [Authlib OpenID Connect guide](https://docs.authlib.org/en/stable/oauth2/client/web/index.html)
2. Create a private Docker network containing only the pilot services, an approved model service if local, and the dedicated AgntID runtime. Add `http://maintenance-pilot-workorders:8091/mcp` as a Streamable HTTP server. Use server ID `maintenance_pilot_workorders`, approve the append-only action, and configure an explicit allowlist that matches the worksite roster’s work-order IDs. Verify the actual package that the configured runtime evaluates. Keep runtime intent, policy, and action classification active. The rehearsal rule is specific to `WO-1042`. [AgntID quickstart](https://github.com/AGNTID-AI/agntid-python/blob/main/examples/README.md)
3. Enable OAuth on the pilot AgntID runtime and use an approved workload token with the minimum MCP privileges. Supply a small host-side token directory with an `access-token` file kept current by your credential manager. The desk rereads the file for each write request. The runtime and audit endpoint must be reachable only on the trusted network. Verify that terminal audit events for the actual MCP action are visible to the desk.
4. Copy [the environment example](pilot.env.example) to a private location and populate its settings. Mount credentials and the roster as read-only files readable by the container’s UID 10001. Keep credentials out of shell arguments, image layers, and source control. Set a random session signing key of at least 32 characters. Approve the model endpoint for the source records that will be sent to it. A private OpenAI-compatible endpoint without a bearer token fits the supplied Compose profile. For an approved bearer-authenticated model, mount its key with an additional Compose override and set `MODEL_API_KEY_FILE`.
5. Deploy behind an existing HTTPS ingress that preserves the public Host header. The profile binds the desk to host loopback, leaves the work-order MCP service on the private network, and uses secure, revocable cookies. See [the Caddy example](Caddyfile.example). Disable query-string request logging at ingress so OIDC authorization codes stay out of logs.

```bash
docker compose --env-file /srv/handoff/pilot.env -f compose.pilot.yaml up -d --build --wait
curl --fail http://127.0.0.1:8095/healthz
```

Confirm anonymous worksite API calls return 401 and the HTTPS sign-in works. Create one test case with two separate supervisor accounts, demonstrate that the outgoing supervisor cannot approve, then verify an incoming approval, one AgntID-protected write, and a repeated request with the same note ID. The health endpoint checks database readiness. The protected write test is the check for model, workload OAuth, runtime, audit, and tracker integration.

If the model is unavailable, the assigned incoming supervisor can write the initial source-linked note manually. Acceptance and the AgntID publication check still apply. The review history identifies who wrote the draft.

If a publication response is incomplete, the assigned incoming supervisor can use **Check original receipt**. The desk retains the original task and request IDs before transmission. The check reads AgntID's audit and the tracker record, and updates the existing receipt once they match. The case stays unverified if either is unavailable. This operation sends no write and schedules no new external delivery. If a recovered local note has no MaintainX delivery, consult the worksite owner and check the remote work order before making another delivery decision.

The desk signs each export of a verified original publication with its worksite Ed25519 key. The signer attests to the desk's join of the original AgntID decision and saved content. Reviewers should obtain the desk's public fingerprint from the worksite owner through a trusted channel. The Compose profiles keep the private key in the desk-only `desk-receipt-key` volume. Back up that volume separately in encrypted storage and record the issued public fingerprint before a restore or rotation.

## Enable MaintainX only for approved internal orders

Use a dedicated integration account and a site-owned API key. Confirm the organization, the numeric MaintainX ID for each approved internal work order, the integration user’s numeric ID, and the visibility of REST-created comments on a test order. The map file contains the exact local work-order allowlist as JSON keys and their numeric MaintainX IDs as values. Create separate private environment entries for `MAINTAINX_ORGANIZATION_ID`, `MAINTAINX_AUTHOR_ID`, `MAINTAINX_ORDER_MAP_PATH`, and `MAINTAINX_API_KEY_PATH`. [MaintainX REST API](https://api.getmaintainx.com/v1/docs)

```bash
docker compose --env-file /srv/handoff/pilot.env -f compose.pilot.yaml -f compose.maintainx.yaml up -d --build --wait
```

The desk queues delivery after it joins a successful terminal AgntID event to a persisted note. The worker submits the reviewed text plus a stable local reference. It stores the returned comment ID. A timeout or interrupted send goes to reconciliation without another POST. Check the desk for the current state. A failed match stays on hold for the maintenance owner to resolve.

```bash
docker compose --env-file /srv/handoff/pilot.env -f compose.pilot.yaml -f compose.maintainx.yaml \
  exec delivery python maintainx.py reconcile NOTE-ID
```

## Back up and recover

Schedule online snapshots and move validated copies to encrypted, off-host storage. Retain them according to the customer’s policy. Test a restore in a fresh volume before taking real cases. An operator can create a snapshot with the SQLite backup command inside the running desk and copy it out afterward.

```bash
docker compose --env-file /srv/handoff/pilot.env -f compose.pilot.yaml \
  exec desk python backup.py /data/pilot.sqlite3 /data/pilot-snapshot.sqlite3
python3 scripts/backup.py /path/to/snapshot.sqlite3 /path/to/fresh-volume/pilot.sqlite3 --prepare-restore
```

The restore preparation clears active sessions and write reservations and holds pending integrations for reconciliation. Stop writers before switching volumes. Preserve the original volume and validate the restored case history, note IDs, OIDC sign-in, and a protected staging write. Rotate the session key if the backup or host may have been compromised.

Set alerts for a failed health check, missing terminal audit joins, stuck or rejected CMMS deliveries, and backup freshness. For a failed delivery, reconcile against the external order before authorizing any replacement. Operate the SQLite profile on one host with local persistent storage. Add a managed database, deployment redundancy, and customer-specific retention controls before committing to a multitenant availability SLA.
