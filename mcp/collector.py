import asyncio
from datetime import datetime, timedelta

import httpx

from store import now


def opened(store, watch, item):
    key = f"{watch['kind']}:{item['number']}"
    store.record(watch["id"], key, {"number": item["number"], "title": item["title"], "url": item["html_url"]})


def issue_update(store, watch, item, action="updated", delivery=None):
    version = delivery or item["updated_at"]
    store.record(watch["id"], f"{watch['kind']}:{item['number']}:{version}", {
        "number": item["number"], "title": item["title"], "url": item["html_url"],
        "action": action, "updated_at": item["updated_at"]})


def workflow_started(store, watch, run):
    attempt = run.get("run_attempt", 1)
    store.record(watch["id"], f"run:{run['id']}:{attempt}", {
        "number": watch["pr"], "title": run.get("display_title") or run["path"],
        "run": run["id"], "attempt": attempt, "sha": run["head_sha"], "url": run["html_url"]})


def failure(store, watch, run, job=None):
    source = job or run
    if source.get("conclusion") not in ("failure", "timed_out", "startup_failure"):
        return
    attempt = run.get("run_attempt", 1)
    store.record(watch["id"], f"run:{run['id']}:{attempt}", {
        "number": watch["pr"], "job": job["id"] if job else None,
        "title": source.get("name") or run.get("display_title") or run.get("path") or "Workflow failed",
        "run": run["id"], "attempt": attempt, "sha": run["head_sha"], "url": source["html_url"]})


async def pages(api, path, params, field=None):
    page = 1
    while True:
        response = await api.get(path, params={**params, "limit": 50, "page": page})
        response.raise_for_status()
        data = response.json()
        rows = data[field] if field else data
        for row in rows:
            yield row
        if not rows or ("next" not in response.links and len(rows) < 50):
            return
        page += 1


async def poll_watch(api, store, watch):
    path = f"repos/{watch['repo']}"
    if watch["kind"] in {"issue", "issue_updated", "pull_request", "pull_request_updated"}:
        start = datetime.fromisoformat(watch["checked"] or watch["started"])
        since = (start - timedelta(seconds=1)).isoformat()
        filters = {"state": "all", "type": "pulls" if watch["kind"] in {"pull_request", "pull_request_updated"} else "issues", "since": since}
        async for item in pages(api, path + "/issues", filters):
            threshold = max(datetime.fromisoformat(watch["started"]), start - timedelta(seconds=1))
            if watch["kind"] in {"issue_updated", "pull_request_updated"}:
                updated = datetime.fromisoformat(item["updated_at"])
                if updated >= threshold and updated > datetime.fromisoformat(item["created_at"]):
                    issue_update(store, watch, item)
            elif datetime.fromisoformat(item["created_at"]) >= threshold:
                opened(store, watch, item)
        return
    filters = {}
    start = datetime.fromisoformat(watch["started"])
    if watch["pr"]:
        pr = await api.get(f"{path}/pulls/{watch['pr']}")
        pr.raise_for_status()
        sha = pr.json()["head"]["sha"]
        filters["head_sha"] = sha
        if watch["kind"] == "ci_failure":
            async for status in pages(api, f"{path}/statuses/{sha}", {}):
                if status["status"] in ("error", "failure"):
                    store.record(watch["id"], f"status:{status['id']}", {
                        "number": watch["pr"], "title": status["context"], "sha": sha,
                        "url": status.get("target_url") or pr.json()["html_url"]})
    async for run in pages(api, path + "/actions/runs", filters, "workflow_runs"):
        linked = run.get("pull_requests") or []
        if watch["pr"] and linked and not any(pr["number"] == watch["pr"] for pr in linked):
            continue
        if watch["kind"] == "workflow_run":
            if datetime.fromisoformat(run["created_at"]) >= start:
                workflow_started(store, watch, run)
            continue
        if not watch["pr"] and datetime.fromisoformat(run["updated_at"]) < start:
            continue
        if run["status"] == "in_progress":
            async for job in pages(api, f"{path}/actions/runs/{run['id']}/jobs", {}, "jobs"):
                failure(store, watch, run, job)
        else:
            failure(store, watch, run)


async def collect(store, url, token, interval):
    headers = {"Authorization": f"token {token}"} if token else {}
    async with httpx.AsyncClient(base_url=url.rstrip("/") + "/api/v1/", headers=headers, timeout=15) as api:
        while True:
            for watch in store.watches():
                if not watch["active"]:
                    continue
                started = now()
                try:
                    await poll_watch(api, store, watch)
                    store.checkpoint(watch["id"], started)
                except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
                    store.checkpoint(watch["id"], None, str(exc))
            await asyncio.sleep(interval)
