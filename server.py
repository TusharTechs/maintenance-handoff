"""Operator desk. The write path goes through the configured AgntID MCP endpoint."""

from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

import agent
import store

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: Starlette):
    store.initialize()
    yield


async def index(request: Request):
    return FileResponse(STATIC / "index.html", headers={
        "Content-Security-Policy": "default-src 'self'; style-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
    })


async def handoff_state(request: Request):
    handoff_id = request.query_params.get("id") or store.latest_handoff()
    return JSONResponse(store.get_state(handoff_id))


async def create_rehearsal(request: Request):
    return JSONResponse(store.get_state(store.new_handoff()), status_code=201)


async def draft(request: Request):
    handoff_id = request.path_params["handoff_id"]
    await agent.prepare(handoff_id)
    return JSONResponse(store.get_state(handoff_id))


async def accept(request: Request):
    handoff_id = request.path_params["handoff_id"]
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("digest"), str):
        return JSONResponse({"error": "The review digest is required."}, status_code=400)
    store.accept(handoff_id, body["digest"])
    return JSONResponse(store.get_state(handoff_id))


async def edit(request: Request):
    handoff_id = request.path_params["handoff_id"]
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not all(isinstance(body.get(key), str) for key in ("digest", "draft")):
        return JSONResponse({"error": "The current review and updated note are required."}, status_code=400)
    store.edit_draft(handoff_id, body["digest"], body["draft"])
    return JSONResponse(store.get_state(handoff_id))


async def publish(request: Request):
    handoff_id = request.path_params["handoff_id"]
    await agent.run_work_order(handoff_id, "publish")
    return JSONResponse(store.get_state(handoff_id))


async def verify_boundary(request: Request):
    handoff_id = request.path_params["handoff_id"]
    await agent.run_work_order(handoff_id, "wrong-destination")
    return JSONResponse(store.get_state(handoff_id))


async def verify_draft_only(request: Request):
    handoff_id = request.path_params["handoff_id"]
    await agent.run_work_order(handoff_id, "draft-only")
    return JSONResponse(store.get_state(handoff_id))


async def evidence(request: Request):
    handoff_id = request.path_params["handoff_id"]
    state = store.get_state(handoff_id)
    return JSONResponse({
        "handoff_id": handoff_id,
        "work_order_id": state["work_order_id"],
        "source_ids": [row["id"] for row in state["sources"]],
        "review_history": state["review_history"],
        "accepted_by": state["handoff"]["accepted_by"],
        "accepted_revision": state["handoff"]["version"] if state["handoff"]["accepted_by"] else None,
        "decisions": state["decisions"],
        "persisted_notes": state["notes"],
    }, headers={"Content-Disposition": f'attachment; filename="{handoff_id}-evidence.json"'})


async def conflict(request: Request, exc: Exception):
    return JSONResponse({"error": str(exc)}, status_code=409)


async def invalid_draft(request: Request, exc: Exception):
    return JSONResponse({"error": str(exc)}, status_code=422)


async def unavailable(request: Request, exc: Exception):
    return JSONResponse({"error": str(exc)}, status_code=503)


app = Starlette(
    routes=[
        Route("/", index),
        Route("/api/handoff", handoff_state),
        Route("/api/handoffs", create_rehearsal, methods=["POST"]),
        Route("/api/handoffs/{handoff_id}/draft", draft, methods=["POST"]),
        Route("/api/handoffs/{handoff_id}/accept", accept, methods=["POST"]),
        Route("/api/handoffs/{handoff_id}/edit", edit, methods=["POST"]),
        Route("/api/handoffs/{handoff_id}/publish", publish, methods=["POST"]),
        Route("/api/handoffs/{handoff_id}/verify-boundary", verify_boundary, methods=["POST"]),
        Route("/api/handoffs/{handoff_id}/verify-draft", verify_draft_only, methods=["POST"]),
        Route("/api/handoffs/{handoff_id}/evidence", evidence),
        Mount("/static", app=StaticFiles(directory=STATIC)),
    ],
    exception_handlers={store.Conflict: conflict, store.InvalidDraft: invalid_draft, agent.AgentUnavailable: unavailable},
    lifespan=lifespan,
)


async def check_mutation_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    permitted = {"http://localhost:8090", "http://127.0.0.1:8090"}
    if request.method == "POST" and (
        (origin and origin not in permitted) or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        return JSONResponse({"error": "Only the local maintenance desk can submit browser actions."}, status_code=403)
    return await call_next(request)


app.add_middleware(BaseHTTPMiddleware, dispatch=check_mutation_origin)
