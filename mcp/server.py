import asyncio
import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, StreamingResponse

from collector import collect, failure, issue_update, opened, workflow_started
from envfile import load_local_env
from forge import register_reads, repo_path
from store import Store

ROOT = Path(__file__).resolve().parent
load_local_env(ROOT)
SECRET = os.getenv("GITEA_WEBHOOK_SECRET", "")
URL = os.getenv("GITEA_URL", "" if SECRET else "http://127.0.0.1:3000")
DB = Store(os.getenv("WATCH_DB", str(ROOT / "watch.sqlite")))
server = FastMCP("Gitia Demo, MCP Demo", stateless_http=True, json_response=True,
                 instructions="Use create_watch for subscription requests and report the returned ID, repository, and destination. Use list_watches to check collection status.")
register_reads(server, URL or "http://127.0.0.1:3000")


@server.tool()
def create_watch(repository: str, kind: Literal["pull_request", "pull_request_updated", "issue", "issue_updated", "workflow_run", "ci_failure"],
                 session: str, task: str, pr: int = 0) -> dict[str, object]:
    """Subscribe a session to new PRs, new issues, issue changes, new Gitea Actions runs or failures. Optionally filter Actions by PR number."""
    return DB.create(repository, kind, session, pr, task)


@server.tool()
def set_watch_active(watch_id: int, active: bool) -> dict:
    """Pause or resume collection for a watch. Pending deliveries remain available."""
    return DB.toggle(watch_id, active)


@server.tool()
def read_deliveries(session: str, after: int = 0) -> list[dict]:
    """Read up to 100 unacknowledged deliveries for a destination, ordered by ID."""
    if not session.strip():
        raise ValueError("A session is required")
    return DB.inbox(session, after)


@server.tool()
def acknowledge_delivery(session: str, delivery_id: int) -> dict:
    """Confirm a delivery after the harness durably queues its task."""
    return DB.acknowledge(session, delivery_id)


@server.tool()
def list_watches() -> dict[str, list[dict]]:
    """List saved watches, destination sessions, active flags, last checks and collection errors."""
    return {"watches": DB.watches()}


@server.custom_route("/events", methods=["GET"])
async def events(request):
    session = request.query_params.get("session", "").strip()
    try:
        cursor = int(request.headers.get("last-event-id") or request.query_params.get("after", 0))
    except ValueError:
        return JSONResponse({"error": "Invalid cursor"}, 400)
    if not session:
        return JSONResponse({"error": "Supply a session"}, 400)

    async def stream():
        nonlocal cursor
        while True:
            rows = DB.inbox(session, cursor)
            for row in rows:
                cursor = row["id"]
                yield f"id: {cursor}\ndata: {json.dumps(row)}\n\n"
            if len(rows) < 100:
                yield ": waiting\n\n"
                await asyncio.sleep(2)
    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@server.custom_route("/webhook", methods=["POST"])
async def webhook(request):
    if not SECRET:
        return JSONResponse({"error": "Webhook disabled"}, 404)
    raw = await request.body()
    signature = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, request.headers.get("x-gitea-signature", "")):
        return JSONResponse({"error": "Invalid signature"}, 403)
    try:
        payload = json.loads(raw)
        repo = payload["repository"]["full_name"].lower()
        event = request.headers.get("x-gitea-event")
        run_context = None
        for watch in DB.watches():
            if not watch["active"] or repo != watch["repo"]:
                continue
            item = {"pull_request": "pull_request", "issue": "issues"}.get(watch["kind"])
            if item and event == item and payload.get("action") == "opened":
                opened(DB, watch, payload[watch["kind"]])
            if (watch["kind"], event) in {("issue_updated", "issues"), ("pull_request_updated", "pull_request")} and payload["action"] != "opened":
                issue_update(DB, watch, payload["issue" if event == "issues" else "pull_request"], payload["action"], request.headers.get("x-gitea-delivery"))
            if event == "workflow_run":
                run = payload["workflow_run"]
                linked = run.get("pull_requests") or []
                if watch["pr"] and not any(pr["number"] == watch["pr"] for pr in linked):
                    continue
                if watch["kind"] == "workflow_run" and payload["action"] in ("requested", "in_progress"):
                    workflow_started(DB, watch, run)
                elif watch["kind"] == "ci_failure":
                    failure(DB, watch, run)
            if event == "workflow_job" and watch["kind"] == "ci_failure":
                job = payload["workflow_job"]
                linked_pr = (payload.get("pull_request") or {}).get("number")
                if job.get("conclusion") not in ("failure", "timed_out", "startup_failure"):
                    continue
                linked = {linked_pr}
                if watch["pr"] and not linked_pr and URL:
                    if run_context is None:
                        headers = {"Authorization": f"token {os.environ['GITEA_TOKEN']}"} if os.getenv("GITEA_TOKEN") else {}
                        async with httpx.AsyncClient(headers=headers, timeout=15) as api:
                            response = await api.get(f"{URL.rstrip('/')}/api/v1/{repo_path(repo)}/actions/runs/{int(job['run_id'])}")
                            response.raise_for_status()
                            run_context = response.json()
                    linked.update(pr["number"] for pr in run_context.get("pull_requests") or [])
                if not watch["pr"] or watch["pr"] in linked:
                    failure(DB, watch, {**job, "id": job["run_id"]}, job)
    except (TypeError, ValueError, KeyError) as exc:
        return JSONResponse({"error": str(exc)}, 400)
    return JSONResponse({"received": True})


app = server.streamable_http_app()
mcp_lifespan = app.router.lifespan_context


@asynccontextmanager
async def lifespan(application):
    async with mcp_lifespan(application):
        worker = asyncio.create_task(collect(DB, URL, os.getenv("GITEA_TOKEN", ""),
                                             max(2, int(os.getenv("WATCH_INTERVAL", "20"))))) if URL else None
        try:
            yield
        finally:
            if worker:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker


app.router.lifespan_context = lifespan
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


async def local_origin(request, call_next):
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse({"error": "Cross-origin request"}, 403)
    return await call_next(request)


app.add_middleware(BaseHTTPMiddleware, dispatch=local_origin)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("WATCH_PORT", "8765")))
