from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
import os

import httpx

import agent
import store


ALLOW = {"event_id": "audit-fixture-allowed", "allowed": True, "result": "success", "terminal_stage": "upstream"}
DENY = {"event_id": "audit-fixture-denied", "allowed": False, "result": "denied", "terminal_stage": "intent"}


class PublicationRecoveryTest(IsolatedAsyncioTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, {"HANDOFF_DB": str(Path(directory.name) / "recovery.sqlite3")})
        environment.start()
        self.addCleanup(environment.stop)
        store.initialize()
        self.handoff_id = store.new_handoff()
        store.save_draft(self.handoff_id, 0, "Observation [SL-018] and pending follow-up [WO-1042].", "test")
        self.digest = store.get_state(self.handoff_id)["handoff"]["digest"]
        store.accept(self.handoff_id, self.digest)

    async def test_recovers_original_note_when_audit_arrives_late_and_never_resends(self):
        async def tracker_wrote_then_connection_closed(handoff_id, handoff, evidence, subject, actor):
            pending, active = store.publication_attempt(handoff_id, evidence["request_id"])
            self.assertTrue(active)
            self.assertEqual(pending["task_id"], evidence["task_id"])
            self.assertEqual(pending["status"], "pending")
            store.append_note(evidence["work_order_id"], handoff_id, handoff["digest"], evidence["request_id"])
            return False

        with (
            patch.object(agent, "call_work_order", side_effect=tracker_wrote_then_connection_closed),
            patch.object(agent, "runtime_receipt", new=AsyncMock(return_value=None)),
        ):
            initial = await agent.run_work_order(self.handoff_id, "publish", remote_order_id=2401)
        self.assertEqual((initial["status"], initial["before"], initial["after"], initial["note_id"]),
                         ("unverified", 0, 1, None))
        original_note = store.get_state(self.handoff_id)["notes"][0]
        with (
            patch.object(agent, "runtime_receipt", new=AsyncMock(return_value=ALLOW)) as read_audit,
            patch.object(agent.agntid, "AgntidMCPClient", side_effect=AssertionError("Must not call MCP")),
            patch.object(store, "authorize_publication", side_effect=AssertionError("Must not reserve a write")),
        ):
            recovered = await agent.reconcile_publication(self.handoff_id, initial["request_id"])
            checked_again = await agent.reconcile_publication(self.handoff_id, initial["request_id"])
        read_audit.assert_awaited_once_with(initial["task_id"], initial["resource"])
        self.assertEqual(recovered, checked_again)
        self.assertEqual((recovered["status"], recovered["note_id"], recovered["after"]),
                         ("written", original_note["id"], 1))
        self.assertEqual(store.get_state(self.handoff_id)["notes"], [original_note])
        self.assertEqual(store.get_state(self.handoff_id)["decisions"], [recovered])
        self.assertIsNone(store.next_delivery())

    async def test_mismatched_note_does_not_confirm_the_original_attempt(self):
        request_id = "original"
        receipt = {
            "request_id": request_id, "mode": "publish", "task_id": "original-task", "status": "pending",
            "work_order_id": store.WORK_ORDER, "revision": 1, "before": 0, "after": None, "note_id": None,
        }
        store.authorize_publication(self.handoff_id, 1, self.digest, request_id, attempt=receipt)
        with patch.object(agent, "runtime_receipt", new=AsyncMock(return_value=ALLOW)) as audit:
            self.assertEqual(await agent.reconcile_publication(self.handoff_id, request_id), receipt)
            audit.assert_not_awaited()
        store.close_publication(request_id)

        other_case = store.new_handoff()
        with self.assertRaisesRegex(store.Conflict, "No publication attempt matches"):
            await agent.reconcile_publication(other_case, request_id)

        store.authorize_publication(self.handoff_id, 1, self.digest, "other-attempt")
        store.append_note(store.WORK_ORDER, self.handoff_id, self.digest, "other-attempt")
        with patch.object(agent, "runtime_receipt", new=AsyncMock(return_value=ALLOW)):
            recovered = await agent.reconcile_publication(self.handoff_id, request_id)
        self.assertEqual((recovered["status"], recovered["note_id"]), ("unverified", None))
        self.assertEqual(store.count_notes(self.handoff_id, store.WORK_ORDER), 1)

    async def test_recovery_records_original_denial_without_writing(self):
        request_id = "denied"
        store.authorize_publication(self.handoff_id, 1, self.digest, request_id, attempt={
            "request_id": request_id, "mode": "publish", "task_id": "denied-task", "status": "pending",
            "work_order_id": store.WORK_ORDER, "revision": 1, "before": 0, "after": None, "note_id": None,
        })
        store.close_publication(request_id)
        with patch.object(agent, "runtime_receipt", new=AsyncMock(return_value=DENY)):
            result = await agent.reconcile_publication(self.handoff_id, request_id)
        self.assertEqual((result["status"], result["before"], result["after"]), ("runtime_rejected", 0, 0))
        self.assertEqual(store.count_notes(self.handoff_id, store.WORK_ORDER), 0)

    async def test_drafting_normalizes_an_explicit_parenthesized_source_id(self):
        handoff_id = store.new_handoff()

        def model(request):
            self.assertIn(b"Use both exact citations [SL-018] and [WO-1042]", request.content)
            draft = "Alignment drift was recorded [SL-018]. The open order (WO-1042) needs follow-up."
            return httpx.Response(200, json={"choices": [{"message": {"content": draft}}]})

        client = httpx.AsyncClient(transport=httpx.MockTransport(model))
        with patch.object(agent.httpx, "AsyncClient", return_value=client):
            await agent.prepare(handoff_id)
        self.assertIn("open order [WO-1042]", store.get_state(handoff_id)["handoff"]["draft"])
