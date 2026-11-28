from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import store


class ReviewedWriteTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"HANDOFF_DB": str(Path(temp.name) / "test.sqlite3")})
        env.start()
        self.addCleanup(env.stop)
        store.initialize()
        self.handoff_id = store.new_handoff()
        store.save_draft(self.handoff_id, 0, "Source-reviewed note [SL-018] [WO-1042]", "test")

    def digest(self):
        return store.get_state(self.handoff_id)["handoff"]["digest"]

    def test_requires_acceptance_and_exact_review(self):
        with self.assertRaises(store.Conflict):
            store.append_note(store.WORK_ORDER, self.handoff_id, self.digest(), "r1")
        with self.assertRaises(store.Conflict):
            store.accept(self.handoff_id, "stale-digest")
        store.accept(self.handoff_id, self.digest())
        with self.assertRaises(store.Conflict):
            store.save_draft(self.handoff_id, 1, "New draft [SL-018] [WO-1042]", "test")
        with self.assertRaises(store.Conflict):
            store.append_note(store.OTHER_ORDER, self.handoff_id, self.digest(), "r2")
        self.assertEqual(store.get_state(self.handoff_id)["notes"], [])

    def test_concurrent_retries_create_one_note(self):
        digest = self.digest()
        store.accept(self.handoff_id, digest)
        for request_id in ("r1", "r2", "r3", "r4"):
            store.authorize_publication(self.handoff_id, 1, digest, request_id)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(
                lambda request_id: store.append_note(store.WORK_ORDER, self.handoff_id, digest, request_id),
                ("r1", "r2", "r3", "r4"),
            ))
        self.assertEqual([result["status"] for result in results].count("saved"), 1)
        self.assertEqual(len({result["note_id"] for result in results}), 1)
        self.assertEqual(store.count_notes(self.handoff_id, store.WORK_ORDER), 1)

    def test_prepare_only_cannot_write_even_if_forwarded(self):
        digest = self.digest()
        store.accept(self.handoff_id, digest)
        with self.assertRaisesRegex(store.Conflict, "authorization"):
            store.append_note(store.WORK_ORDER, self.handoff_id, digest, "probe")
        store.authorize_publication(self.handoff_id, 1, digest, "live")
        store.close_publication("live")
        with self.assertRaisesRegex(store.Conflict, "authorization"):
            store.append_note(store.WORK_ORDER, self.handoff_id, digest, "live")

    def test_revision_revokes_review_and_queued_write(self):
        first = self.digest()
        store.accept(self.handoff_id, first)
        store.authorize_publication(self.handoff_id, 1, first, "old-request")
        store.edit_draft(self.handoff_id, first, "Updated note [SL-018] [WO-1042]")
        current = store.get_state(self.handoff_id)["handoff"]
        self.assertIsNone(current["accepted_by"])
        self.assertEqual(current["version"], 2)
        with self.assertRaises(store.Conflict):
            store.accept(self.handoff_id, first)
        with self.assertRaises(store.Conflict):
            store.append_note(store.WORK_ORDER, self.handoff_id, first, "old-request")
        store.accept(self.handoff_id, current["digest"])
        with self.assertRaisesRegex(store.Conflict, "authorization"):
            store.append_note(store.WORK_ORDER, self.handoff_id, current["digest"], "old-request")
