"""Verify a signed publication receipt offline against a pinned fingerprint."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from receipts import InvalidReceipt, MAX_PACKET_BYTES, verify_receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--fingerprint", required=True, help="SHA-256 fingerprint obtained from the issuing desk")
    args = parser.parse_args()
    try:
        with args.receipt.open("rb") as document:
            data = document.read(MAX_PACKET_BYTES + 1)
        if len(data) > MAX_PACKET_BYTES:
            raise InvalidReceipt("The receipt exceeds the size limit.")
        contents, signer = verify_receipt(json.loads(data), args.fingerprint)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Receipt verification failed. {exc}\n")
    print(json.dumps({"verified_signer": signer, "receipt": contents}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
