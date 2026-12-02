import asyncio
import hashlib
import hmac
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.requests import Request

import server
from collector import poll_watch
from store import Store


class SubscriptionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "watch.sqlite")
        self.enterContext(patch.multiple(server, DB=self.store, SECRET="test-secret", URL=""))
        self.repo = "team/service"
        self.issue = {"number": 4, "title": "Retry limits", "html_url": "https://gitea.test/team/service/issues/4",
                      "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-02T00:00:00Z"}
        self.run = {"id": 31, "run_attempt": 1, "display_title": "Unit tests", "head_sha": "abc",
                    "html_url": "https://gitea.test/run/31", "pull_requests": [{"number": 4}]}

    def watch(self, kind, session="review", pr=0):
        return server.create_watch(self.repo, kind, session, "Investigate", pr)

    async def emit(self, event, action, key, item, delivery="delivery-1"):
        payload = {"repository": {"full_name": self.repo}, "action": action, key: item}
        body = json.dumps(payload).encode()
        headers = {"X-Gitea-Event": event, "X-Gitea-Delivery": delivery,
                   "X-Gitea-Signature": hmac.new(b"test-secret", body, hashlib.sha256).hexdigest()}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://localhost") as client:
            response = await client.post("/webhook", headers=headers, content=body)
        self.assertEqual(response.status_code, 200, response.text)

    async def frame(self, session="review", after=0):
        request = Request({"type": "http", "query_string": f"session={session}".encode(),
                           "headers": [(b"last-event-id", str(after).encode())]})
        response = await server.events(request)
        self.assertEqual(response.media_type, "text/event-stream")
        stream = response.body_iterator
        try:
            frame = await anext(stream)
        finally:
            await stream.aclose()
        if frame.startswith(":"):
            return None
        event_id, data = frame.strip().splitlines()
        row = json.loads(data.removeprefix("data: "))
        self.assertEqual(event_id, f"id: {row['id']}")
        self.assertEqual(row["session"], session)
        return row

    async def test_new_pull_request_fanout_and_redelivery(self):
        for session in ("review", "other"):
            self.watch("pull_request", session)
        for _ in range(2):
            await self.emit("pull_request", "opened", "pull_request", self.issue)
        for session in ("review", "other"):
            row = await self.frame(session)
            self.assertEqual(row["payload"]["number"], 4)
            self.assertIsNone(await self.frame(session, row["id"]))
        self.assertIsNone(await self.frame("unsubscribed"))

    async def test_pull_request_edit_reaches_update_subscription(self):
        self.watch("pull_request_updated")
        await self.emit("pull_request", "opened", "pull_request", self.issue)
        self.assertIsNone(await self.frame())
        await self.emit("pull_request", "edited", "pull_request", dict(self.issue, title="Revised PR"))
        update = await self.frame()
        self.assertEqual(update["payload"]["title"], "Revised PR")
        self.assertEqual(update["payload"]["action"], "edited")

    async def test_new_issue_and_separate_update_subscription(self):
        self.watch("issue")
        self.watch("issue_updated", "updates")
        await self.emit("issues", "opened", "issue", self.issue)
        self.assertEqual((await self.frame())["kind"], "issue")
        self.assertIsNone(await self.frame("updates"))
        for _ in range(2):
            await self.emit("issues", "edited", "issue", dict(self.issue, title="Changed"), "delivery-2")
        update = await self.frame("updates")
        self.assertEqual(update["payload"]["title"], "Changed")
        self.assertEqual(update["payload"]["action"], "edited")
        self.assertIsNone(await self.frame("updates", update["id"]))

    async def test_actions_new_run_failure_and_resume(self):
        self.watch("workflow_run")
        self.watch("ci_failure")
        self.watch("ci_failure", "wrong-pr", 9)
        await self.emit("workflow_run", "requested", "workflow_run", self.run)
        started = await self.frame()
        self.assertEqual(started["kind"], "workflow_run")
        await self.emit("workflow_run", "completed", "workflow_run", dict(self.run, conclusion="success"))
        self.assertIsNone(await self.frame(after=started["id"]))
        job = dict(self.run, id=70, run_id=31, name="Unit tests", conclusion="failure")
        await self.emit("workflow_job", "completed", "workflow_job", job)
        await self.emit("workflow_run", "completed", "workflow_run", dict(self.run, conclusion="failure"))
        failed = await self.frame(after=started["id"])
        self.assertEqual((failed["kind"], failed["payload"]["job"]), ("ci_failure", 70))
        self.assertIsNone(await self.frame(after=failed["id"]))
        self.assertIsNone(await self.frame("wrong-pr"))

    async def test_matching_pr_receives_run_failure(self):
        self.watch("ci_failure", pr=4)
        await self.emit("workflow_run", "completed", "workflow_run", dict(self.run, conclusion="failure"))
        self.assertEqual((await self.frame())["payload"]["number"], 4)

    async def test_polling_without_webhooks(self):
        for kind in ("issue_updated", "workflow_run", "pull_request", "pull_request_updated", "ci_failure"):
            with self.subTest(kind=kind):
                w = self.watch(kind, session=kind)
                item = dict(self.issue, updated_at=w["started"])
                if kind == "pull_request":
                    item["created_at"] = w["started"]
                run = dict(self.run, status="completed", conclusion="failure", created_at=w["started"], updated_at=w["started"])
                def handler(request):
                    if request.url.path.endswith("/issues"):
                        self.assertEqual(request.url.params["type"], "pulls" if kind.startswith("pull_request") else "issues")
                        return httpx.Response(200, json=[item])
                    self.assertTrue(request.url.path.endswith("/actions/runs"))
                    return httpx.Response(200, json={"workflow_runs": [run]})
                async with httpx.AsyncClient(base_url="http://localhost/", transport=httpx.MockTransport(handler)) as client:
                    for _ in range(2):
                        await poll_watch(client, self.store, w)
                row = await self.frame(kind)
                self.assertEqual(row["kind"], kind)
                self.assertIsNone(await self.frame(kind, row["id"]))

    async def test_mcp_subscription_receives_live_http_stream(self):
        ready = asyncio.Event()

        class TestServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets)
                ready.set()

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            base = f"http://127.0.0.1:{sock.getsockname()[1]}"
            service = TestServer(uvicorn.Config(server.app, log_level="warning"))
            task = asyncio.create_task(service.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(10):
                    await ready.wait()
                    async with streamable_http_client(base + "/mcp") as (reader, writer, _):
                        async with ClientSession(reader, writer) as mcp:
                            await mcp.initialize()
                            result = await mcp.call_tool("create_watch", {
                                "repository": self.repo, "kind": "pull_request",
                                "session": "review", "task": "Review the PR"})
                            self.assertTrue(result.structuredContent["active"])
                            self.assertEqual((await mcp.list_resources()).resources, [])
                    async with httpx.AsyncClient(base_url=base) as client:
                        async with client.stream("GET", "/events", params={"session": "review"}) as response:
                            response.raise_for_status()
                            lines = response.aiter_lines()
                            self.assertEqual(await anext(lines), ": waiting")
                            await self.emit("pull_request", "opened", "pull_request", self.issue)
                            async for line in lines:
                                if line.startswith("data: "):
                                    delivery = json.loads(line[6:])
                                    self.assertEqual(delivery["task"], "Review the PR")
                                    self.assertEqual(delivery["payload"]["number"], 4)
                                    break
                            else:
                                self.fail("Stream ended before delivery")
            finally:
                service.should_exit = True
                await task
