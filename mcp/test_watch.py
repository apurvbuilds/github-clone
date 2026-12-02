import tempfile
import unittest
from pathlib import Path

import httpx

from collector import failure, poll_watch
from store import Store


class WatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "inbox.sqlite"
        self.store = Store(self.path)

    def test_replay_after_restart_and_ack(self):
        w = self.store.create("org/repo", "ci_failure", "review", 42, "Explain the failure")
        run = {"id": 10, "head_sha": "abc", "html_url": "https://example.org/run",
               "run_attempt": 1, "conclusion": "failure"}
        failure(self.store, w, run, dict(run, id=11, name="Unit tests"))
        failure(self.store, w, run)
        restarted = Store(self.path)
        rows = restarted.inbox("review")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["payload"]["job"], 11)
        with self.assertRaises(ValueError):
            restarted.acknowledge("elsewhere", rows[0]["id"])
        restarted.acknowledge("review", rows[0]["id"])
        self.assertEqual(restarted.inbox("review"), [])
        failure(self.store, w, dict(run, run_attempt=2))
        self.assertEqual(restarted.inbox("review")[0]["payload"]["attempt"], 2)

    async def test_poll_and_repoll_new_issue(self):
        w = self.store.create("org/repo", "issue", "triage", 0, "Triage")
        def handler(request):
            self.assertEqual(request.url.params["type"], "issues")
            return httpx.Response(200, json=[{"number": 7, "title": "Retry failed", "html_url": "/issues/7",
                                             "created_at": w["started"]}])
        async with httpx.AsyncClient(base_url="http://local/", transport=httpx.MockTransport(handler)) as api:
            await poll_watch(api, self.store, w)
            await poll_watch(api, self.store, w)
        self.assertEqual([row["payload"]["number"] for row in self.store.inbox("triage")], [7])
