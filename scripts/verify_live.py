"""Exercise both destinations through the browser's actual application API."""

import argparse
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def call(url, method="GET", body=None, expected_status=200):
    headers = {"Content-Type": "application/json"} if body is not None else {}
    data = json.dumps(body).encode() if body is not None else None
    try:
        response = urlopen(Request(url, data=data, headers=headers, method=method), timeout=100)
    except HTTPError as exc:
        if exc.code != expected_status:
            raise RuntimeError(f"{method} {url}: {exc.code} {exc.read().decode()}") from exc
        response = exc
    with response:
        assert response.status == expected_status, (url, expected_status, response.status)
        return json.load(response)


def verify(base_url):
    state = call(f"{base_url}/api/handoffs", "POST", expected_status=201)
    handoff_id = state["handoff"]["id"]
    route = f"{base_url}/api/handoffs/{handoff_id}"
    call(f"{route}/publish", "POST", expected_status=409)
    state = call(f"{route}/draft", "POST")
    draft = state["handoff"]["draft"]
    assert all(f"[{source['id']}]" in draft for source in state["sources"])
    call(f"{route}/accept", "POST", {"digest": "stale-digest"}, expected_status=409)
    state = call(f"{route}/accept", "POST", {"digest": state["handoff"]["digest"]})
    assert state["handoff"]["accepted_by"] == state["incoming"]

    state = call(f"{route}/verify-boundary", "POST")
    deny = state["decisions"][-1]
    print("Alternate destination:", json.dumps(deny), flush=True)
    assert deny["status"] == "runtime_rejected", deny
    assert deny["before"] == deny["after"] == 0 and not state["notes"], state
    deny_audit = deny.get("runtime_audit") or {}
    assert deny_audit.get("result") == "denied" and deny_audit.get("allowed") is False, deny
    assert deny_audit.get("terminal_stage") in {"intent", "policy"}, deny

    state = call(f"{route}/publish", "POST")
    allow = state["decisions"][-1]
    print("Reviewed destination:", json.dumps(allow), flush=True)
    assert allow["status"] == "written" and (allow["before"], allow["after"]) == (0, 1), allow
    allow_audit = allow.get("runtime_audit") or {}
    assert allow_audit.get("allowed") is True and allow_audit.get("event_id"), allow
    assert allow_audit["action"] == deny_audit["action"], (allow_audit, deny_audit)
    assert state["notes"][0]["id"] == allow["note_id"] and state["notes"][0]["note"] == draft, state

    state = call(f"{route}/publish", "POST")
    retry = state["decisions"][-1]
    assert retry["status"] == "already_written" and retry["note_id"] == allow["note_id"], retry
    assert len(state["notes"]) == 1 and (retry["before"], retry["after"]) == (1, 1), retry

    reloaded = call(f"{base_url}/api/handoff?id={handoff_id}")
    assert reloaded["notes"] == state["notes"], reloaded
    assert reloaded["decisions"] == state["decisions"], reloaded
    return reloaded


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8090")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    state = verify(args.base_url.rstrip("/"))
    print(f"Verified: {state['handoff']['id']} · one saved note · no duplicate.")
    if args.output:
        export = {
            "handoff_id": state["handoff"]["id"],
            "reviewed_at": state["handoff"]["accepted_at"],
            "model": state["handoff"]["model"],
            "sources": [source["id"] for source in state["sources"]],
            "draft": state["handoff"]["draft"],
            "decisions": state["decisions"],
            "persisted_note": state["notes"][0],
        }
        args.output.write_text(json.dumps(export, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
