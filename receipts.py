"""Sign and verify portable publication receipts using a worksite Ed25519 key."""

import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import tempfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


FORMAT = "maintenance-handoff.signed-receipt.v1"
PURPOSE = (FORMAT + "\n").encode("ascii")
MAX_PACKET_BYTES = 128 * 1024


class ReceiptUnavailable(Exception):
    """The handoff has no verified original publication."""


class InvalidReceipt(ValueError):
    """A portable receipt cannot be trusted as provided."""


def signing_key() -> Ed25519PrivateKey:
    configured = os.environ.get("HANDOFF_RECEIPT_KEY_FILE")
    if not configured:
        raise ReceiptUnavailable("Receipt signing is unavailable on this desk.")
    path = Path(configured)
    try:
        if not path.exists():
            key = Ed25519PrivateKey.generate()
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".receipt-", delete=False) as writable:
                temporary = Path(writable.name)
                try:
                    writable.write(key.private_bytes_raw())
                    writable.flush()
                    os.fsync(writable.fileno())
                    try:
                        os.link(temporary, path)
                    except FileExistsError:
                        pass
                finally:
                    temporary.unlink()
        if path.stat().st_mode & 0o077:
            raise ReceiptUnavailable("The receipt signing key must be readable only by the desk user.")
        with path.open("rb") as key_file:
            return Ed25519PrivateKey.from_private_bytes(key_file.read(33))
    except (OSError, ValueError) as exc:
        raise ReceiptUnavailable("The receipt signing key could not be loaded.") from exc


def fingerprint(public_key: bytes) -> str:
    return "sha256:" + hashlib.sha256(public_key).hexdigest()


def publication_receipt(state: dict) -> dict:
    handoff = state["handoff"]
    target = state["work_order_id"]
    notes = state["notes"]
    if not handoff["accepted_by"] or len(notes) != 1:
        raise ReceiptUnavailable("A signed receipt requires one saved note and an approved revision.")
    note = notes[0]
    original = next((row for row in state["decisions"] if row["request_id"] == note["request_id"]), None)
    audit = (original or {}).get("runtime_audit") or {}
    digest = handoff["digest"]
    if (
        original is None or original.get("mode") != "publish" or original.get("status") != "written"
        or original.get("note_id") != note["id"] or original.get("revision") != handoff["version"]
        or note["version"] != handoff["version"] or original.get("review_fingerprint") != digest[:12]
        or note["note"] != handoff["draft"] or note["work_order_id"] != target or original.get("work_order_id") != target
        or audit.get("allowed") is not True or audit.get("result") != "success" or audit.get("terminal_stage") != "upstream"
        or not audit.get("event_id") or not audit.get("action") or not original.get("task_id")
        or (original.get("resource") and original["resource"] != audit["action"])
    ):
        raise ReceiptUnavailable("The original AgntID allow and exact saved note must be verified before signing.")
    return {
        "handoff_id": handoff["id"],
        "work_order_id": target,
        "sources": [source["id"] for source in state["sources"]],
        "review": {
            "revision": handoff["version"],
            "digest": digest,
            "accepted_by": handoff["accepted_by"],
            "accepted_at": handoff["accepted_at"],
        },
        "publication": {
            "request_id": original["request_id"],
            "task_id": original["task_id"],
            "audit_event_id": audit["event_id"],
            "action": audit["action"],
            "decision": "allow",
            "terminal_stage": audit["terminal_stage"],
            "event_timestamp": audit.get("timestamp"),
        },
        "tracker": {"note_id": note["id"], "text": note["note"], "saved_at": note["created_at"]},
    }


def sign_receipt(payload: dict, key: Ed25519PrivateKey) -> dict:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    public_key = key.public_key().public_bytes_raw()
    signature = key.sign(PURPOSE + text.encode("utf-8"))
    return {
        "format": FORMAT,
        "algorithm": "Ed25519",
        "fingerprint": fingerprint(public_key),
        "public_key": base64.b64encode(public_key).decode("ascii"),
        "signature": base64.b64encode(signature).decode("ascii"),
        "payload": text,
    }


def verify_receipt(packet: dict, expected: str | None = None) -> tuple[dict, str]:
    if not isinstance(packet, dict) or packet.get("format") != FORMAT or packet.get("algorithm") != "Ed25519":
        raise InvalidReceipt("Unsupported receipt format.")
    try:
        raw = base64.b64decode(packet["public_key"], validate=True)
        signature = base64.b64decode(packet["signature"], validate=True)
        payload = packet["payload"]
        if not isinstance(payload, str) or len(payload.encode("utf-8")) > MAX_PACKET_BYTES:
            raise InvalidReceipt("Invalid receipt payload.")
        actual = fingerprint(raw)
        if packet.get("fingerprint") != actual or (expected is not None and actual != expected):
            raise InvalidReceipt("The fingerprint does not match the expected signer.")
        Ed25519PublicKey.from_public_bytes(raw).verify(signature, PURPOSE + payload.encode("utf-8"))
        contents = json.loads(payload)
        if not isinstance(contents, dict):
            raise InvalidReceipt("Invalid receipt payload.")
    except InvalidReceipt:
        raise
    except InvalidSignature as exc:
        raise InvalidReceipt("Signature failed. The signed contents may have changed.") from exc
    except (binascii.Error, KeyError, TypeError, ValueError) as exc:
        raise InvalidReceipt("Malformed receipt.") from exc
    return contents, actual
