from contextlib import ExitStack
import csv
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx
from joserfc import jwt
from joserfc.jwk import RSAKey
from starlette.testclient import TestClient

import server
import store
import worksite


class IdentityFixture:
    """OIDC protocol fixture with a real, ephemeral signing key and no network."""

    def __init__(self, site):
        self.site = site
        self.key = RSAKey.generate_key(parameters={"kid": "fixture"})
        self.nonce = ""
        self.audience = site.client_id
        self.expected_challenge = ""
        self.exchanges = 0

    def handle(self, request):
        issuer = self.site.issuer
        if str(request.url).endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json={
                "issuer": issuer,
                "authorization_endpoint": issuer + "/authorize",
                "token_endpoint": issuer + "/token",
                "jwks_uri": issuer + "/keys",
                "id_token_signing_alg_values_supported": ["RS256"],
                "token_endpoint_auth_methods_supported": ["client_secret_basic"],
            })
        if str(request.url) == issuer + "/keys":
            return httpx.Response(200, json={"keys": [self.key.as_dict()]})
        if str(request.url) == issuer + "/token":
            self.exchanges += 1
            data = parse_qs(request.content.decode())
            verifier = data["code_verifier"][0]
            from base64 import urlsafe_b64encode

            observed = urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            if observed != self.expected_challenge:
                return httpx.Response(400, json={"error": "invalid_grant"})
            current = int(time())
            token = jwt.encode({"alg": "RS256", "kid": "fixture"}, {
                "iss": issuer, "sub": data["code"][0], "aud": self.audience,
                "nonce": self.nonce, "iat": current, "exp": current + 300,
            }, self.key)
            return httpx.Response(200, json={
                "id_token": token, "access_token": "fixture-access-token", "token_type": "Bearer",
            })
        raise AssertionError("Unexpected identity fixture request")


class AuthenticatedPilotTest(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        temporary = stack.enter_context(TemporaryDirectory())
        self.path = Path(temporary) / "pilot.sqlite3"
        stack.enter_context(patch.dict(os.environ, {"HANDOFF_DB": str(self.path)}))
        self.site = worksite.Site.from_config(
            origin="https://handoff.example.test",
            issuer="https://identity.example.test/worksite",
            client_id="pilot-client", client_secret="fixture-secret", session_key="fixture-session-signing-key-at-least-32",
            config={
                "name": "Pilot Line",
                "work_orders": ["CMMS-2401"],
                "members": {
                    "planner": {"name": "Planner", "roles": ["planner"]},
                    "eli": {"name": "Eli", "roles": ["supervisor"]},
                    "maya": {"name": "Maya", "roles": ["supervisor"]},
                    "alex": {"name": "Alex", "roles": ["supervisor"]},
                },
            },
        )
        self.identity = IdentityFixture(self.site)
        oauth = worksite.create_oauth(self.site, transport=httpx.MockTransport(self.identity.handle))
        self.app = server.create_app(self.site, oauth_client=oauth)
        self.client = stack.enter_context(TestClient(self.app, base_url=self.site.origin))
        self.intake = {
            "title": "Loose carton guide", "area": "Line 4", "work_order_id": "CMMS-2401",
            "shift_ref": "LOG-112", "shift_text": "Operators logged intermittent movement at 14:15.",
            "work_order_text": "The work order is open and assigned to the next shift.",
            "outgoing_subject": "eli", "incoming_subject": "maya",
        }

    def login(self, subject, *, audience=None, tamper_state=False):
        self.identity.audience = audience or self.site.client_id
        response = self.client.get("/auth/login", follow_redirects=False)
        self.assertEqual(response.status_code, 302, response.text)
        auth = parse_qs(urlsplit(response.headers["location"]).query)
        self.assertEqual(auth["redirect_uri"], [self.site.origin + "/auth/callback"])
        self.assertEqual(auth["code_challenge_method"], ["S256"])
        self.identity.nonce = auth["nonce"][0]
        self.identity.expected_challenge = auth["code_challenge"][0]
        return self.client.get("/auth/callback", params={
            "code": subject, "state": "invalid" if tamper_state else auth["state"][0],
        }, follow_redirects=False)

    def post(self, url, body=None, *, origin=None):
        csrf = self.client.get("/api/worksite").json()["csrf"]
        return self.client.post(url, json=body, headers={"Origin": origin or self.site.origin, "X-CSRF-Token": csrf})

    def test_requires_oidc_signature_state_audience_and_roster(self):
        self.assertEqual(self.client.get("/api/worksite").status_code, 401)
        self.assertEqual(self.client.get("/", follow_redirects=False).headers["location"], "/signin")
        self.assertEqual(self.login("maya", tamper_state=True).status_code, 401)
        self.assertEqual(self.identity.exchanges, 0)
        self.assertEqual(self.login("maya", audience="another-client").status_code, 401)
        self.assertEqual(self.login("unknown-subject").status_code, 403)
        verified = self.login("maya")
        self.assertEqual(verified.status_code, 303)
        self.assertIn("__Host-maintenance=", verified.headers["set-cookie"])
        for attribute in ("httponly", "secure", "samesite=lax"):
            self.assertIn(attribute, verified.headers["set-cookie"].lower())
        self.assertEqual(self.client.get("/api/worksite").json()["viewer"], "Maya")

    def test_assignment_roles_and_scope_checks(self):
        self.assertEqual(self.login("planner").status_code, 303)
        self.assertEqual(self.client.post("/api/worksite/handoffs", json=self.intake).status_code, 403)
        self.assertEqual(self.post("/api/worksite/handoffs", self.intake, origin="https://unrelated.test").status_code, 403)
        self.assertEqual(self.post("/api/worksite/handoffs", {**self.intake, "work_order_id": "OTHER"}).status_code, 422)
        self.assertEqual(self.post("/api/worksite/handoffs", {**self.intake, "incoming_subject": "eli"}).status_code, 422)
        created = self.post("/api/worksite/handoffs", self.intake)
        self.assertEqual(created.status_code, 201, created.text)
        handoff_id = created.json()["handoff"]["id"]
        route = f"/api/handoffs/{handoff_id}"
        self.assertEqual(self.post("/api/handoffs").status_code, 404)
        self.assertEqual([row["id"] for row in created.json()["sources"]], ["LOG-112", "CMMS-2401"])
        store.save_draft(handoff_id, 0, "Movement was logged at 14:15 [LOG-112]. The order is open [CMMS-2401].", "test", 820)
        original = store.get_state(handoff_id)["handoff"]["digest"]

        self.assertEqual(self.login("alex").status_code, 303)
        self.assertEqual(self.client.get(f"/api/handoff?id={handoff_id}").status_code, 404)
        self.assertEqual(self.client.get(route + "/evidence").status_code, 404)
        self.assertEqual(self.client.get(route + "/signed-receipt").status_code, 404)
        self.assertEqual(self.client.get("/api/worksite").json()["cases"], [])

        self.assertEqual(self.login("eli").status_code, 303)
        self.assertFalse(self.client.get(f"/api/handoff?id={handoff_id}").json()["capabilities"]["review"])
        self.assertEqual(self.post(route + "/accept", {"digest": original}).status_code, 403)
        self.assertEqual(self.post(route + "/publish").status_code, 403)
        self.assertEqual(self.post(route + "/reconcile-publication", {"request_id": "other-request"}).status_code, 403)

        self.assertEqual(self.login("maya").status_code, 303)
        self.assertEqual(self.post(route + "/accept", {"digest": original}).json()["handoff"]["accepted_by"], "Maya")
        self.assertEqual(self.post(route + "/reconcile-publication", {"request_id": "other-request"}).status_code, 409)
        self.assertEqual(self.post(route + "/verify-draft").status_code, 404)
        changed = self.post(route + "/edit", {
            "digest": original, "draft": "Observed movement at 14:15 [LOG-112]. Follow-up is pending [CMMS-2401]."
        })
        self.assertIsNone(changed.json()["handoff"]["accepted_by"])
        self.assertEqual(self.post(route + "/accept", {"digest": original}).status_code, 409)
        revision = changed.json()["handoff"]
        self.assertEqual(self.post(route + "/accept", {"digest": revision["digest"]}).status_code, 200)
        with patch("server.agent.run_work_order", new_callable=AsyncMock) as send:
            self.assertEqual(self.post(route + "/publish").status_code, 200)
        send.assert_awaited_once_with(handoff_id, "publish", subject="maya", runtime_actor=self.site.actor_id("maya"), remote_order_id=None)
        store.authorize_publication(handoff_id, 2, revision["digest"], "validated-request", "maya")
        with self.assertRaises(store.Conflict):
            store.append_note("OTHER", handoff_id, revision["digest"], "validated-request")
        result = store.append_note("CMMS-2401", handoff_id, revision["digest"], "validated-request")
        self.assertEqual(result["status"], "saved")
        self.assertEqual(self.client.get(route + "/evidence").json()["persisted_notes"][0]["id"], result["note_id"])
        self.assertEqual(self.client.get("/api/worksite").json()["cases"][0]["status"], "Needs runtime verification")

        store.save_decision(handoff_id, "validated-request", {
            "status": "written", "note_id": result["note_id"],
            "runtime_audit": {"allowed": True, "result": "success", "terminal_stage": "upstream"},
        })
        self.assertEqual(self.client.get("/api/worksite").json()["cases"][0]["status"], "Verified in local tracker")
        self.assertEqual(self.client.get("/api/worksite/metrics").status_code, 403)
        self.assertEqual(self.login("planner").status_code, 303)
        metrics = self.client.get("/api/worksite/metrics")
        self.assertEqual(metrics.status_code, 200)
        self.assertIn("attachment", metrics.headers["content-disposition"])
        [row] = csv.DictReader(metrics.text.splitlines())
        self.assertEqual(row["handoff_id"], handoff_id)
        self.assertEqual(row["initial_model_ms"], "820")
        self.assertEqual(row["approvals_reopened"], "1")
        self.assertTrue(row["publication_verified_at"])
        self.assertNotIn("Movement", metrics.text)
        self.assertNotIn("Maya", metrics.text)

    def test_signout_revokes_the_server_session(self):
        self.assertEqual(self.login("maya").status_code, 303)
        cookie = self.client.cookies.get("__Host-maintenance")
        self.assertEqual(self.post("/api/signout").status_code, 200)
        self.client.cookies.set("__Host-maintenance", cookie, domain="handoff.example.test", path="/")
        self.assertEqual(self.client.get("/api/worksite").status_code, 401)

    def test_manual_draft_requires_sources_and_separate_acceptance(self):
        self.assertEqual(self.login("planner").status_code, 303)
        handoff_id = self.post("/api/worksite/handoffs", self.intake).json()["handoff"]["id"]
        route = f"/api/handoffs/{handoff_id}/manual-draft"
        note = {"draft": "Movement was logged [LOG-112]. Follow-up is open [CMMS-2401]."}
        self.assertEqual(self.login("eli").status_code, 303)
        self.assertEqual(self.post(route, note).status_code, 403)
        self.assertEqual(self.login("maya").status_code, 303)
        self.assertEqual(self.post(route, {"draft": "Missing the required references."}).status_code, 422)
        saved = self.post(route, note)
        self.assertEqual(saved.status_code, 200, saved.text)
        state = saved.json()
        self.assertIsNone(state["handoff"]["accepted_by"])
        self.assertIsNone(state["handoff"]["model"])
        self.assertEqual(state["review_history"][0]["action"], "manual")
        self.assertEqual(state["review_history"][0]["actor"], "Maya")
        self.assertEqual(self.post(route, note).status_code, 409)
