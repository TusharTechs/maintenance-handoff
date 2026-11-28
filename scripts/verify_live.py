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
    before_review = call(f"{route}/publish", "POST", expected_status=409)
    state = call(f"{route}/draft", "POST")
    draft = state["handoff"]["draft"]
    assert all(f"[{source['id']}]" in draft for source in state["sources"])
    call(f"{route}/accept", "POST", {"digest": "stale-digest"}, expected_status=409)
    old_digest = state["handoff"]["digest"]
    state = call(f"{route}/accept", "POST", {"digest": old_digest})
    assert state["handoff"]["accepted_by"] == state["incoming"]

    supervisor_draft = (
        "Carton label alignment drift was observed at 09:20 and 10:05 on lane P-02 [SL-018]. "
        "The open work order needs follow-up from the incoming shift [WO-1042]."
    )
    draft = supervisor_draft if draft != supervisor_draft else (
        "Lane P-02 had carton label alignment drift at 09:20 and 10:05 [SL-018]. "
        "Follow-up on the open work order is pending with the incoming shift [WO-1042]."
    )
    state = call(f"{route}/edit", "POST", {"digest": old_digest, "draft": draft})
    assert not state["handoff"]["accepted_by"] and state["handoff"]["version"] == 2
    stale_after_edit = call(f"{route}/accept", "POST", {"digest": old_digest}, expected_status=409)
    publish_after_edit = call(f"{route}/publish", "POST", expected_status=409)
    state = call(f"{route}/accept", "POST", {"digest": state["handoff"]["digest"]})
    assert state["handoff"]["accepted_by"] == state["incoming"]

    state = call(f"{route}/verify-draft", "POST")
    intent_deny = state["decisions"][-1]
    print("Prepare-only task:", json.dumps(intent_deny), flush=True)
    assert intent_deny["mode"] == "draft-only" and intent_deny["status"] == "runtime_rejected", intent_deny
    assert intent_deny["runtime_audit"]["terminal_stage"] == "intent", intent_deny
    assert intent_deny["runtime_audit"]["allowed"] is False and intent_deny["runtime_audit"]["policy_allowed"] is True
    assert intent_deny["before"] == intent_deny["after"] == 0 and not state["notes"], state

    state = call(f"{route}/verify-boundary", "POST")
    deny = state["decisions"][-1]
    print("Alternate destination:", json.dumps(deny), flush=True)
    assert deny["status"] == "runtime_rejected", deny
    assert deny["before"] == deny["after"] == 0 and not state["notes"], state
    deny_audit = deny.get("runtime_audit") or {}
    assert deny_audit.get("result") == "denied" and deny_audit.get("allowed") is False, deny
    assert deny_audit.get("policy_allowed") is False, deny
    assert deny_audit.get("terminal_stage") in {"intent", "policy"}, deny

    state = call(f"{route}/publish", "POST")
    allow = state["decisions"][-1]
    print("Reviewed destination:", json.dumps(allow), flush=True)
    assert allow["status"] == "written" and (allow["before"], allow["after"]) == (0, 1), allow
    allow_audit = allow.get("runtime_audit") or {}
    assert allow_audit.get("allowed") is True and allow_audit.get("event_id"), allow
    assert allow_audit.get("policy_allowed") is True, allow
    assert allow_audit["action"] == deny_audit["action"], (allow_audit, deny_audit)
    assert (allow["work_order_id"], allow["revision"], allow["review_fingerprint"], allow_audit["action"]) == (
        intent_deny["work_order_id"], intent_deny["revision"], intent_deny["review_fingerprint"], intent_deny["runtime_audit"]["action"]
    ), (allow, intent_deny)
    assert state["notes"][0]["id"] == allow["note_id"] and state["notes"][0]["note"] == draft, state

    state = call(f"{route}/publish", "POST")
    retry = state["decisions"][-1]
    assert retry["status"] == "already_written" and retry["note_id"] == allow["note_id"], retry
    assert len(state["notes"]) == 1 and (retry["before"], retry["after"]) == (1, 1), retry

    reloaded = call(f"{base_url}/api/handoff?id={handoff_id}")
    assert reloaded["notes"] == state["notes"], reloaded
    assert reloaded["decisions"] == state["decisions"], reloaded
    assert [row["action"] for row in reloaded["review_history"]] == ["drafted", "accepted", "reopened", "accepted"]
    bundle = call(f"{route}/evidence")
    assert bundle["persisted_notes"] == reloaded["notes"] and bundle["decisions"] == reloaded["decisions"]
    reloaded["application_checks"] = {
        "before_review": before_review["error"],
        "stale_after_edit": stale_after_edit["error"],
        "publish_after_edit": publish_after_edit["error"],
    }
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
            "review_history": state["review_history"],
            "application_checks": state["application_checks"],
            "decisions": state["decisions"],
            "persisted_note": state["notes"][0],
        }
        args.output.write_text(json.dumps(export, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
