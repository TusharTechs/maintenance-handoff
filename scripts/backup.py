"""Create a non-overwriting, online SQLite backup with an integrity check."""

import argparse
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


def backup(source: Path, destination: Path, *, recovery: bool = False) -> None:
    source = source.resolve(strict=True)
    target = destination.absolute()
    descriptor, name = tempfile.mkstemp(prefix=".handoff-backup-", dir=target.parent)
    os.close(descriptor)
    copied = Path(name)
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as current:
            with closing(sqlite3.connect(copied)) as snapshot:
                current.backup(snapshot)
                if snapshot.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise RuntimeError("SQLite integrity check failed.")
                snapshot.execute("SELECT id FROM handoffs LIMIT 1").fetchone()
                if recovery:
                    tables = {row[0] for row in snapshot.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    if "worksite_sessions" in tables:
                        snapshot.execute("DELETE FROM worksite_sessions")
                    if "publication_requests" in tables:
                        snapshot.execute("DELETE FROM publication_requests")
                    if "maintainx_outbox" in tables:
                        snapshot.execute("""UPDATE maintainx_outbox SET status = 'reconcile',
                                            detail = 'Verify remote delivery after restoring this snapshot.'
                                            WHERE status IN ('queued', 'sending')""")
                    snapshot.commit()
        with copied.open("rb") as handle:
            os.fsync(handle.fileno())
        os.link(copied, target)
    finally:
        copied.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--prepare-restore", action="store_true", help="Revoke sessions and hold ambiguous deliveries in the new copy.")
    args = parser.parse_args()
    backup(args.source, args.destination, recovery=args.prepare_restore)
    print(f"Verified backup created at {args.destination}")


if __name__ == "__main__":
    main()
