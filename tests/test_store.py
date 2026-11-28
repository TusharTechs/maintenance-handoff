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
            store.save_draft(self.handoff_id, 1, "new draft", "test")
        with self.assertRaises(store.Conflict):
            store.append_note(store.OTHER_ORDER, self.handoff_id, self.digest(), "r2")
        self.assertEqual(store.get_state(self.handoff_id)["notes"], [])

    def test_concurrent_retries_create_one_note(self):
        digest = self.digest()
        store.accept(self.handoff_id, digest)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(
                lambda request_id: store.append_note(store.WORK_ORDER, self.handoff_id, digest, request_id),
                ("r1", "r2", "r3", "r4"),
            ))
        self.assertEqual([result["status"] for result in results].count("saved"), 1)
        self.assertEqual(len({result["note_id"] for result in results}), 1)
        self.assertEqual(store.count_notes(self.handoff_id, store.WORK_ORDER), 1)
