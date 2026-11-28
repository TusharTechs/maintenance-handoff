import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts.backup import backup
import store


class BackupTest(TestCase):
    def test_online_snapshot_reopens_with_notes_and_refuses_overwrite(self):
        with TemporaryDirectory() as folder:
            source, destination = (Path(folder) / name for name in ("source.sqlite", "snapshot.sqlite"))
            with patch.dict(os.environ, {"HANDOFF_DB": str(source)}):
                store.initialize()
                handoff_id = store.new_handoff()
                store.save_draft(handoff_id, 0, "Review [SL-018] [WO-1042]", "test")
                digest = store.get_state(handoff_id)["handoff"]["digest"]
                store.accept(handoff_id, digest)
                store.authorize_publication(handoff_id, 1, digest, "backup-test")
                note = store.append_note(store.WORK_ORDER, handoff_id, digest, "backup-test")
                backup(source, destination)
                before = destination.read_bytes()
                with self.assertRaises(FileExistsError):
                    backup(source, destination)
                self.assertEqual(before, destination.read_bytes())
            with patch.dict(os.environ, {"HANDOFF_DB": str(destination)}):
                restored = store.get_state(handoff_id)
                self.assertEqual(restored["notes"][0]["id"], note["note_id"])
