"""Private upstream MCP server for the sandbox work-order tracker."""

from fastmcp import FastMCP

import store

mcp = FastMCP("Maintenance Work Orders")


@mcp.tool(annotations={"title": "Append reviewed work-order follow-up", "readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def append_followup(
    work_order_id: str, handoff_id: str, review_digest: str, request_id: str
) -> dict:
    """Append one already accepted, source-linked maintenance handoff note.

    work_order_id is the exact sandbox destination. The reviewed contents are
    retrieved from the handoff ledger using handoff_id and review_digest.
    request_id identifies the attempt for the audit receipt.
    """
    try:
        return store.append_note(work_order_id, handoff_id, review_digest, request_id)
    except store.Conflict as exc:
        return {"status": "application_rejected", "reason": str(exc)}


if __name__ == "__main__":
    store.initialize()
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8091)
