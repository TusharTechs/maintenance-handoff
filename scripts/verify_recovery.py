"""Reproduce a missing audit response and read-only recovery in the local sandbox."""

import argparse
import json
from pathlib import Path
import subprocess

from verify_live import call

BASE = "http://127.0.0.1:8090"
DESK = Path(__file__).resolve().parents[1]
PUBLISH_WITHOUT_AUDIT = """
import asyncio
import json
import os
import sys
import agent

if os.environ.get("HANDOFF_PROFILE") != "demo":
    raise SystemExit("The recovery rehearsal requires the sandbox profile.")
print(json.dumps(asyncio.run(agent.run_work_order(sys.argv[1], "publish"))))
"""


def verify():
    assert call(f"{BASE}/api/worksite")["profile"] == "demo"
    created = call(f"{BASE}/api/handoffs", "POST", expected_status=201)
    handoff_id = created["handoff"]["id"]
    route = f"{BASE}/api/handoffs/{handoff_id}"
    drafted = call(f"{route}/draft", "POST")["handoff"]
    reviewed = call(f"{route}/accept", "POST", {"digest": drafted["digest"]})
    assert reviewed["handoff"]["accepted_by"] == reviewed["incoming"]

    # The original append still reaches real AgntID. Only its audit read is affected.
    output = subprocess.check_output([
        "docker", "compose", "exec", "-T", "-e", "AGNTID_AUDIT_URL=http://127.0.0.1:9",
        "desk", "python", "-c", PUBLISH_WITHOUT_AUDIT, handoff_id,
    ], cwd=DESK, text=True)
    unresolved = json.loads(output.splitlines()[-1])
    assert unresolved["status"] == "unverified" and unresolved["runtime_audit"] is None
    before = call(f"{BASE}/api/handoff?id={handoff_id}")
    [saved] = before["notes"]
    assert saved["request_id"] == unresolved["request_id"]
    assert saved["note"] == drafted["draft"]

    recovered = call(f"{route}/reconcile-publication", "POST", {"request_id": unresolved["request_id"]})
    [decision] = recovered["decisions"]
    assert decision["status"] == "written" and decision["runtime_audit"]["allowed"] is True
    assert decision["request_id"] == unresolved["request_id"]
    assert decision["task_id"] == unresolved["task_id"]
    assert decision["note_id"] == saved["id"] and recovered["notes"] == before["notes"]
    assert decision["reconciled_at"], decision
    return {"handoff_id": handoff_id, "unresolved": unresolved, "recovered": decision, "persisted_note": saved}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Save the original and recovered evidence as JSON")
    args = parser.parse_args()
    result = verify()
    if args.output:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(f"Verified {result['handoff_id']} · original task · one saved note · no new append.")


if __name__ == "__main__":
    main()
