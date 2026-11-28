"""Operator desk and authenticated single-worksite pilot."""

from contextlib import asynccontextmanager
import csv
import hmac
from io import StringIO
import json
from pathlib import Path
from urllib.parse import urlsplit

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

import agent
import maintainx
import receipts
import store
import worksite

STATIC = Path(__file__).parent / "static"
BRAND = Path(__file__).parent / "docs" / "brand"
CSP = "default-src 'self'; style-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"


@asynccontextmanager
async def lifespan(app: Starlette):
    store.initialize()
    yield


async def index(request: Request):
    if request.app.state.site and request.state.member is None:
        return RedirectResponse("/signin", status_code=303)
    return FileResponse(STATIC / "index.html")


async def signin(request: Request):
    if not request.app.state.site or request.state.member:
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC / "signin.html")


async def signout(request: Request):
    if not request.app.state.site:
        raise HTTPException(404)
    worksite.drop_session(request)
    return JSONResponse({"signed_out": True})


async def health(request: Request):
    with store.database() as conn:
        conn.execute("SELECT 1 FROM handoffs LIMIT 1").fetchone()
    return JSONResponse({"status": "ready"})


async def payload(request: Request) -> dict:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 48_000:
            raise HTTPException(413, "Request exceeds the worksite form limit.")
        data.extend(chunk)
    try:
        body = json.loads(data)
    except ValueError as exc:
        raise HTTPException(400, "A JSON object is required.") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "A JSON object is required.")
    return body


def require_access(request: Request, handoff_id: str, action: str = "read") -> str | None:
    site = request.app.state.site
    assignment = store.worksite_membership(handoff_id)
    if not site:
        if assignment:
            raise HTTPException(404, "Handoff not found.")
        return None
    subject, member = worksite.require_member(request)
    if not assignment or (subject not in assignment and not member.planner):
        raise HTTPException(404, "Handoff not found.")
    if action == "draft" and (subject not in assignment or not member.supervisor):
        raise HTTPException(403, "An assigned supervisor must prepare this handoff.")
    if action == "review" and (subject != assignment[1] or not member.supervisor):
        raise HTTPException(403, "Only the assigned incoming supervisor can approve or publish.")
    return subject


def case_state(request: Request, handoff_id: str) -> dict:
    state = store.get_state(handoff_id)
    if request.app.state.site:
        subject, member = worksite.require_member(request)
        assignment = store.worksite_membership(handoff_id)
        state["capabilities"] = {
            "draft": member.supervisor and subject in assignment,
            "review": member.supervisor and subject == assignment[1],
            "checks": False,
            "external_delivery": state["work_order_id"] in request.app.state.maintainx_map,
        }
    return state


async def workspace(request: Request):
    site = request.app.state.site
    if not site:
        return JSONResponse({"profile": "demo"})
    subject, member = worksite.require_member(request)
    return JSONResponse({
        "profile": "pilot",
        "site": site.name,
        "viewer": member.name,
        "csrf": request.session["csrf"],
        "can_create": member.planner,
        "cases": store.list_worksite_cases(subject, member.planner),
        "work_orders": sorted(site.work_orders) if member.planner else [],
        "supervisors": [
            {"id": identifier, "name": person.name} for identifier, person in site.members.items()
            if member.planner and person.supervisor
        ],
    })


async def metrics(request: Request):
    if not request.app.state.site:
        raise HTTPException(404)
    _, member = worksite.require_member(request)
    if not member.planner:
        raise HTTPException(403, "Only the worksite planner can export pilot metrics.")
    report = StringIO(newline="")
    writer = csv.writer(report)
    writer.writerow((
        "handoff_id", "created_at", "initial_model_ms", "seconds_to_accepted_revision", "approvals_reopened",
        "note_saved_at", "publication_verified_at", "cmms_status",
    ))
    writer.writerows(store.worksite_metrics())
    return Response(report.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="maintenance-handoff-pilot-metrics.csv"',
    })


def text_field(body: dict, field: str, label: str, maximum: int) -> str:
    value = body.get(field)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise HTTPException(422, f"{label} must contain 1–{maximum} characters.")
    return value.strip()


async def create_worksite_case(request: Request):
    site = request.app.state.site
    if not site:
        raise HTTPException(404)
    _, planner = worksite.require_member(request)
    if not planner.planner:
        raise HTTPException(403, "Only a worksite planner can assign a handoff.")
    body = await payload(request)
    order = text_field(body, "work_order_id", "Work-order ID", 48)
    shift_ref = text_field(body, "shift_ref", "Shift log reference", 48)
    outgoing_subject = text_field(body, "outgoing_subject", "Outgoing supervisor", 255)
    incoming_subject = text_field(body, "incoming_subject", "Incoming supervisor", 255)
    outgoing = site.members.get(outgoing_subject)
    incoming = site.members.get(incoming_subject)
    if order not in site.work_orders:
        raise HTTPException(422, "Use a work order in the site's approved list.")
    if shift_ref == order or not worksite.valid_reference(shift_ref):
        raise HTTPException(422, "Use a distinct shift document reference with letters, numbers, dots, underscores or hyphens.")
    if (
        outgoing_subject == incoming_subject or not outgoing or not incoming
        or not outgoing.supervisor or not incoming.supervisor
    ):
        raise HTTPException(422, "Assign two different worksite supervisors.")
    record = store.WorksiteCase(
        title=text_field(body, "title", "Handoff title", 120),
        area=text_field(body, "area", "Area or line", 80),
        work_order_id=order,
        shift_ref=shift_ref,
        shift_text=text_field(body, "shift_text", "Shift note", 4_000),
        work_order_text=text_field(body, "work_order_text", "Work-order context", 4_000),
        outgoing_subject=outgoing_subject,
        outgoing_name=outgoing.name,
        incoming_subject=incoming_subject,
        incoming_name=incoming.name,
    )
    return JSONResponse(case_state(request, store.new_worksite_case(record)), status_code=201)


async def handoff_state(request: Request):
    handoff_id = request.query_params.get("id")
    if not handoff_id and request.app.state.site:
        raise HTTPException(400, "Choose a handoff from your worksite queue.")
    handoff_id = handoff_id or store.latest_handoff()
    require_access(request, handoff_id)
    return JSONResponse(case_state(request, handoff_id))


async def create_rehearsal(request: Request):
    if request.app.state.site:
        raise HTTPException(404)
    return JSONResponse(store.get_state(store.new_handoff()), status_code=201)


async def draft(request: Request):
    handoff_id = request.path_params["handoff_id"]
    require_access(request, handoff_id, "draft")
    await agent.prepare(handoff_id)
    return JSONResponse(case_state(request, handoff_id))


async def manual_draft(request: Request):
    if not request.app.state.site:
        raise HTTPException(404)
    handoff_id = request.path_params["handoff_id"]
    subject = require_access(request, handoff_id, "review")
    body = await payload(request)
    draft = text_field(body, "draft", "Note", 750)
    store.save_draft(handoff_id, 0, draft, None, manual_subject=subject)
    return JSONResponse(case_state(request, handoff_id))


async def accept(request: Request):
    handoff_id = request.path_params["handoff_id"]
    subject = require_access(request, handoff_id, "review")
    body = await payload(request)
    digest = text_field(body, "digest", "Review digest", 64)
    store.accept(handoff_id, digest, subject)
    return JSONResponse(case_state(request, handoff_id))


async def edit(request: Request):
    handoff_id = request.path_params["handoff_id"]
    subject = require_access(request, handoff_id, "review")
    body = await payload(request)
    digest = text_field(body, "digest", "Review digest", 64)
    text = text_field(body, "draft", "Note", 750)
    store.edit_draft(handoff_id, digest, text, subject)
    return JSONResponse(case_state(request, handoff_id))


async def publish(request: Request):
    handoff_id = request.path_params["handoff_id"]
    subject = require_access(request, handoff_id, "review")
    site = request.app.state.site
    if site:
        target = store.get_state(handoff_id)["work_order_id"]
        if target not in site.work_orders:
            raise HTTPException(409, "This work order is no longer in the site's approved list.")
        await agent.run_work_order(handoff_id, "publish", subject=subject, runtime_actor=site.actor_id(subject),
                                   remote_order_id=request.app.state.maintainx_map.get(target))
    else:
        await agent.run_work_order(handoff_id, "publish")
    return JSONResponse(case_state(request, handoff_id))


async def reconcile_publication(request: Request):
    handoff_id = request.path_params["handoff_id"]
    require_access(request, handoff_id, "review")
    body = await payload(request)
    request_id = text_field(body, "request_id", "Publication request ID", 64)
    await agent.reconcile_publication(handoff_id, request_id)
    return JSONResponse(case_state(request, handoff_id))


async def verification(request: Request):
    if request.app.state.site:
        raise HTTPException(404)
    handoff_id = request.path_params["handoff_id"]
    require_access(request, handoff_id)
    mode = "wrong-destination" if request.url.path.endswith("/verify-boundary") else "draft-only"
    await agent.run_work_order(handoff_id, mode)
    return JSONResponse(store.get_state(handoff_id))


async def evidence(request: Request):
    handoff_id = request.path_params["handoff_id"]
    require_access(request, handoff_id)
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


async def signed_receipt(request: Request):
    handoff_id = request.path_params["handoff_id"]
    require_access(request, handoff_id)
    try:
        payload = receipts.publication_receipt(store.get_state(handoff_id))
    except receipts.ReceiptUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    try:
        packet = receipts.sign_receipt(payload, receipts.signing_key())
    except receipts.ReceiptUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    return JSONResponse(packet, headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="{payload["handoff_id"]}-signed-receipt.json"',
    })


async def receipt_signer(request: Request):
    try:
        public_key = receipts.signing_key().public_key().public_bytes_raw()
    except receipts.ReceiptUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    return JSONResponse({"fingerprint": receipts.fingerprint(public_key)}, headers={"Cache-Control": "no-store"})


async def receipt_verifier(request: Request):
    return FileResponse(STATIC / "verify-receipt.html")


async def http_error(request: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=exc.headers)


async def conflict(request: Request, exc: Exception):
    return JSONResponse({"error": str(exc)}, status_code=409)


async def invalid_draft(request: Request, exc: Exception):
    return JSONResponse({"error": str(exc)}, status_code=422)


async def unavailable(request: Request, exc: Exception):
    return JSONResponse({"error": str(exc)}, status_code=503)


async def request_guard(request: Request, call_next):
    site = request.app.state.site
    request.state.member = worksite.active_member(request, site) if site else None
    origin = request.headers.get("origin")
    if site and request.url.path.startswith("/api/") and not request.state.member:
        return JSONResponse({"error": "Sign in to the worksite."}, status_code=401, headers={"Cache-Control": "no-store"})
    if request.method == "POST":
        if site:
            token = request.session.get("csrf")
            supplied = request.headers.get("x-csrf-token", "")
            if origin != site.origin or not isinstance(token, str) or not hmac.compare_digest(token.encode(), supplied.encode()):
                return JSONResponse({"error": "This worksite request could not be verified."}, status_code=403)
        elif (
            (origin and origin not in {"http://localhost:8090", "http://127.0.0.1:8090"})
            or request.headers.get("sec-fetch-site") == "cross-site"
        ):
            return JSONResponse({"error": "Only the local maintenance desk can submit browser actions."}, status_code=403)

    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if site:
        response.headers["Cache-Control"] = "no-store"
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


def create_app(site: worksite.Site | None, oauth_client=None) -> Starlette:
    app = Starlette(
        routes=[
            Route("/", index),
            Route("/signin", signin),
            Route("/auth/login", worksite.login),
            Route("/auth/callback", worksite.callback),
            Route("/api/signout", signout, methods=["POST"]),
            Route("/healthz", health),
            Route("/verify-receipt", receipt_verifier),
            Route("/api/receipt-signer", receipt_signer),
            Route("/api/worksite", workspace),
            Route("/api/worksite/metrics", metrics),
            Route("/api/worksite/handoffs", create_worksite_case, methods=["POST"]),
            Route("/api/handoff", handoff_state),
            Route("/api/handoffs", create_rehearsal, methods=["POST"]),
            Route("/api/handoffs/{handoff_id}/draft", draft, methods=["POST"]),
            Route("/api/handoffs/{handoff_id}/manual-draft", manual_draft, methods=["POST"]),
            Route("/api/handoffs/{handoff_id}/accept", accept, methods=["POST"]),
            Route("/api/handoffs/{handoff_id}/edit", edit, methods=["POST"]),
            Route("/api/handoffs/{handoff_id}/publish", publish, methods=["POST"]),
            Route("/api/handoffs/{handoff_id}/reconcile-publication", reconcile_publication, methods=["POST"]),
            Route("/api/handoffs/{handoff_id}/verify-boundary", verification, methods=["POST"]),
            Route("/api/handoffs/{handoff_id}/verify-draft", verification, methods=["POST"]),
            Route("/api/handoffs/{handoff_id}/evidence", evidence),
            Route("/api/handoffs/{handoff_id}/signed-receipt", signed_receipt),
            Mount("/static", app=StaticFiles(directory=STATIC)),
            Mount("/brand", app=StaticFiles(directory=BRAND)),
        ],
        exception_handlers={HTTPException: http_error, store.Conflict: conflict, store.InvalidDraft: invalid_draft,
                            agent.AgentUnavailable: unavailable},
        lifespan=lifespan,
    )
    app.state.site = site
    app.state.oauth = (oauth_client or worksite.create_oauth(site)) if site else None
    app.state.maintainx_map = maintainx.load_order_map() if site else {}
    if app.state.maintainx_map and app.state.maintainx_map.keys() != site.work_orders:
        raise RuntimeError("The MaintainX map must cover exactly the pilot work-order allowlist.")
    app.add_middleware(BaseHTTPMiddleware, dispatch=request_guard)
    if site:
        app.add_middleware(SessionMiddleware, secret_key=site.session_key, max_age=worksite.SESSION_SECONDS,
                           session_cookie="__Host-maintenance", https_only=True, same_site="lax")
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=[urlsplit(site.origin).hostname, "localhost", "127.0.0.1"])
    return app


app = create_app(worksite.Site.load())
