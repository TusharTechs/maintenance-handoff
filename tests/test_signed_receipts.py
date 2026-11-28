from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.testclient import TestClient

import receipts
import server
import store


class SignedReceiptTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name)
        self.key = path / "worksite.ed25519"
        env = patch.dict(os.environ, {
            "HANDOFF_DB": str(path / "receipts.sqlite3"),
            "HANDOFF_RECEIPT_KEY_FILE": str(self.key),
        })
        env.start()
        self.addCleanup(env.stop)
        store.initialize()
        self.handoff = store.new_handoff()
        store.save_draft(self.handoff, 0, "Alignment drift observed [SL-018]. Follow-up needed [WO-1042].", "test")
        digest = store.get_state(self.handoff)["handoff"]["digest"]
        store.accept(self.handoff, digest)
        self.request_id = "original-receipt-request"
        self.decision = {
            "request_id": self.request_id, "task_id": "task-fixture",
            "mode": "publish", "status": "pending", "work_order_id": store.WORK_ORDER,
            "revision": 1, "review_fingerprint": digest[:12], "before": 0,
        }
        store.authorize_publication(self.handoff, 1, digest, self.request_id, attempt=self.decision)
        self.note_id = store.append_note(store.WORK_ORDER, self.handoff, digest, self.request_id)["note_id"]
        store.close_publication(self.request_id)

    def confirm(self):
        store.finish_publication(self.handoff, {
            **self.decision, "status": "written", "note_id": self.note_id, "after": 1,
            "runtime_audit": {"allowed": True, "result": "success", "terminal_stage": "upstream",
                              "event_id": "audit-fixture", "action": "maintenance_workorders.append_followup"},
        })

    def test_authenticated_tracker_content_is_signed_only_after_original_verification(self):
        route = f"/api/handoffs/{self.handoff}/signed-receipt"
        with TestClient(server.create_app(None)) as desk:
            blocked = desk.get(route)
            self.assertEqual(blocked.status_code, 409)
            self.assertFalse(self.key.exists())
            self.confirm()
            response = desk.get(route)
            self.assertEqual(response.status_code, 200)
            self.assertIn("attachment", response.headers["content-disposition"])
            expected = desk.get("/api/receipt-signer").json()["fingerprint"]
        packet = response.json()
        contents, signer = receipts.verify_receipt(packet, expected)
        self.assertEqual(expected, signer)
        self.assertEqual(contents["tracker"]["note_id"], self.note_id)
        self.assertEqual(contents["publication"]["request_id"], self.request_id)
        self.assertEqual(contents["publication"]["audit_event_id"], "audit-fixture")
        self.assertIn("[WO-1042]", contents["tracker"]["text"])

    def test_note_mutation_and_signer_substitution_fail(self):
        self.confirm()
        payload = receipts.publication_receipt(store.get_state(self.handoff))
        packet = receipts.sign_receipt(payload, receipts.signing_key())
        changed = json.loads(packet["payload"])
        changed["tracker"]["text"] += " Changed."
        altered = {**packet, "payload": json.dumps(changed)}
        with self.assertRaisesRegex(receipts.InvalidReceipt, "Signature failed"):
            receipts.verify_receipt(altered, packet["fingerprint"])
        forgery = receipts.sign_receipt(changed, Ed25519PrivateKey.generate())
        with self.assertRaisesRegex(receipts.InvalidReceipt, "fingerprint"):
            receipts.verify_receipt(forgery, packet["fingerprint"])

    def test_concurrent_desk_workers_share_one_private_key(self):
        with ThreadPoolExecutor(max_workers=4) as workers:
            public_keys = list(workers.map(lambda _: receipts.signing_key().public_key().public_bytes_raw(), range(4)))
        self.assertEqual(len(set(public_keys)), 1)
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
