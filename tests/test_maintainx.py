import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import httpx

import maintainx
import store
from scripts.backup import backup


class DeliveryTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "pilot.sqlite3"
        env = patch.dict(os.environ, {"HANDOFF_DB": str(self.path)})
        env.start()
        self.addCleanup(env.stop)
        store.initialize()
        self.case = store.new_handoff()
        store.save_draft(self.case, 0, "Recorded observation [SL-018] with follow-up [WO-1042].", "test")
        digest = store.get_state(self.case)["handoff"]["digest"]
        store.accept(self.case, digest)
        store.authorize_publication(self.case, 1, digest, "local-write")
        self.note = store.append_note(store.WORK_ORDER, self.case, digest, "local-write")["note_id"]
        self.evidence = {"note_id": self.note, "status": "written", "runtime_audit": {
            "allowed": True, "result": "success", "terminal_stage": "upstream",
        }}

    def test_verified_execution_queues_exactly_one_comment(self):
        store.save_decision(self.case, "no-audit", {"note_id": self.note, "status": "written"}, 2401)
        self.assertIsNone(store.next_delivery())
        store.save_decision(self.case, "allowed-1", self.evidence, 2401)
        store.save_decision(self.case, "allowed-2", {**self.evidence, "status": "already_written"}, 2401)
        record = store.next_delivery()
        self.assertIsNone(store.next_delivery())

        def remote(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(str(request.url), "https://api.getmaintainx.com/v1/workorders/2401/comments")
            self.assertEqual(json.loads(request.content), {"content": maintainx.comment_body(record)})
            return httpx.Response(201, json={"id": 99})

        with httpx.Client(base_url=maintainx.BASE_URL, transport=httpx.MockTransport(remote)) as client:
            status, detail, comment_id = maintainx.deliver(client, record)
        self.assertEqual((status, comment_id), ("confirmed", 99))
        store.resolve_delivery(self.note, status, detail, comment_id)
        self.assertEqual(store.get_state(self.case)["notes"][0]["cmms_comment_id"], 99)

    def test_ambiguous_completion_stays_on_hold_until_exact_readback(self):
        store.save_decision(self.case, "allowed", self.evidence, 2401)
        record = store.next_delivery()
        requests = []

        def remote(request):
            requests.append(request.method)
            if request.method == "POST":
                raise httpx.ReadTimeout("test timeout", request=request)
            content = maintainx.comment_body(record)
            return httpx.Response(200, json={"comments": [
                {"id": 110, "authorId": 44, "content": content},
                {"id": 111, "authorId": 43, "content": content},
            ], "nextCursor": None})

        with httpx.Client(base_url=maintainx.BASE_URL, transport=httpx.MockTransport(remote)) as client:
            status, detail, comment_id = maintainx.deliver(client, record)
            store.resolve_delivery(self.note, status, detail, comment_id)
            self.assertEqual(status, "reconcile")
            self.assertIsNone(store.next_delivery())
            with patch.dict(os.environ, {"MAINTAINX_AUTHOR_ID": "44"}):
                self.assertTrue(maintainx.reconcile(client, self.note))
        self.assertEqual(requests, ["POST", "GET"])
        self.assertEqual(store.get_state(self.case)["notes"][0]["cmms_comment_id"], 110)

    def test_recovery_suspends_pending_delivery_and_revokes_sessions(self):
        store.save_decision(self.case, "allowed", self.evidence, 2401)
        store.save_session("old-session", "user", 120, 100)
        target = self.path.parent / "recovered.sqlite3"
        backup(self.path, target, recovery=True)
        with patch.dict(os.environ, {"HANDOFF_DB": str(target)}):
            self.assertIsNone(store.session_subject("old-session", 110))
            self.assertIsNone(store.next_delivery())
            self.assertIsNotNone(store.pending_reconciliation(self.note))
        self.assertEqual(store.get_state(self.case)["notes"][0]["cmms_status"], "queued")
