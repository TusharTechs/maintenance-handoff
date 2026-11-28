"""Optional MaintainX delivery process for verified, approved notes."""

import argparse
import json
import logging
import os
from pathlib import Path
import time

import httpx

import store
from worksite import file_setting, valid_reference

BASE_URL = "https://api.getmaintainx.com/v1/"
HEARTBEAT = Path("/tmp/maintainx-worker.ready")
logger = logging.getLogger("maintenance.deliveries")


def load_order_map() -> dict[str, int]:
    if not os.environ.get("MAINTAINX_ORDER_MAP_FILE"):
        return {}
    mapping = json.loads(file_setting("MAINTAINX_ORDER_MAP_FILE"))
    if not isinstance(mapping, dict) or not mapping or not all(
        valid_reference(key) and type(value) is int and 0 < value < 2**53
        for key, value in mapping.items()
    ):
        raise RuntimeError("The MaintainX map must bind site work orders to numeric MaintainX order IDs.")
    if len(set(mapping.values())) != len(mapping):
        raise RuntimeError("Each site work order must have its own MaintainX order.")
    return mapping


def comment_body(delivery: dict) -> str:
    return f"{delivery['note']}\n\n[Maintenance Handoff {delivery['handoff_id']} / {delivery['note_id']}]"


def deliver(client: httpx.Client, record: dict) -> tuple[str, str, int | None]:
    """Send at most once. Unclear outcomes are left for read-only reconciliation."""
    try:
        response = client.post(f"workorders/{record['remote_order_id']}/comments",
                               json={"content": comment_body(record)})
        if response.status_code in (400, 401, 403, 404):
            return "rejected", f"MaintainX rejected the request (HTTP {response.status_code}).", None
        if response.status_code == 201:
            comment_id = response.json()["id"]
            if type(comment_id) is int and comment_id > 0:
                return "confirmed", "MaintainX returned a comment ID.", comment_id
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        pass
    return "reconcile", "Delivery could not be confirmed. Check the work-order history before any resend.", None


def find_comment(client: httpx.Client, record: dict, author_id: int) -> int | None:
    cursor = None
    matches = set()
    expected = comment_body(record)
    for _ in range(5):
        params = {"limit": 100} if cursor is None else {"limit": 100, "cursor": cursor}
        response = client.get(f"workorders/{record['remote_order_id']}/comments", params=params)
        response.raise_for_status()
        page = response.json()
        for comment in page["comments"]:
            if comment.get("authorId") == author_id and comment.get("content") == expected:
                comment_id = comment.get("id")
                if type(comment_id) is int and comment_id > 0:
                    matches.add(comment_id)
        cursor = page["nextCursor"]
        if not cursor:
            return next(iter(matches)) if len(matches) == 1 else None
    return None


def delivery_client() -> httpx.Client:
    org = os.environ.get("MAINTAINX_ORGANIZATION_ID", "")
    if not org.isdecimal() or not 0 < int(org) < 2**53:
        raise RuntimeError("Set the approved numeric MaintainX organization ID.")
    return httpx.Client(
        base_url=BASE_URL,
        headers={"Authorization": "Bearer " + file_setting("MAINTAINX_API_KEY_FILE"), "x-organization-id": org},
        follow_redirects=False,
        timeout=httpx.Timeout(15.0, connect=5.0),
    )


def run_worker(client: httpx.Client) -> None:
    while True:
        HEARTBEAT.touch()
        record = store.next_delivery()
        if record is None:
            time.sleep(2)
            continue
        status, detail, comment_id = deliver(client, record)
        store.resolve_delivery(record["note_id"], status, detail, comment_id)
        logger.info("Note %s MaintainX status %s", record["note_id"], status)


def reconcile(client: httpx.Client, note_id: str) -> bool:
    author = os.environ.get("MAINTAINX_AUTHOR_ID", "")
    if not author.isdecimal() or not 0 < int(author) < 2**53:
        raise RuntimeError("Set the numeric MaintainX API integration user ID before reconciling.")
    record = store.pending_reconciliation(note_id)
    if record is None:
        logger.warning("No delivery requiring reconciliation matches this note.")
        return False
    try:
        comment_id = find_comment(client, record, int(author))
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        logger.warning("MaintainX could not verify the comment history.")
        return False
    if not comment_id:
        logger.warning("No unique matching comment was verified. The delivery remains on hold.")
        return False
    store.resolve_delivery(note_id, "confirmed", "Matching comment verified in MaintainX history.", comment_id)
    logger.info("Note %s reconciled with MaintainX comment %s", note_id, comment_id)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("worker", "reconcile", "health"))
    parser.add_argument("note_id", nargs="?")
    args = parser.parse_args()
    if args.action == "reconcile" and not args.note_id:
        parser.error("reconcile expects a note ID")
    if args.action == "health":
        if not HEARTBEAT.is_file() or time.time() - HEARTBEAT.stat().st_mtime > 60:
            raise SystemExit(1)
        return
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    store.initialize()
    with delivery_client() as client:
        if args.action == "worker":
            run_worker(client)
        elif not reconcile(client, args.note_id):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
