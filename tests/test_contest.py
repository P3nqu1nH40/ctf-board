"""Exercise both competition scripts on loopback only, including the review and restart paths."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

from contest.submit import verdict
from ctfboard.__main__ import configuration
from ctfboard.board import Board, DONE, OPEN
from ctfboard.controller import Controller
from ctfboard.strategy import CONFIRMED, REJECTED, PASSED, FAILED
from ctfboard.transport import Client, FeedError
from ctfboard.web import Console
from .test_board import Files, Models, TEST_API
from .test_tools import solved


class Contest(Files, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.requests = []
        self.status = "correct"
        self.redirect = False
        case = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path != "/tasks":
                    self.send_error(404)
                    return
                self.respond(dict(data=dict(items=[
                    dict(id="01", name="颜色", category="puzzle", description="英文颜色")
                ])))

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.requests.append((self.path, self.headers.get("Authorization"), data))
                if case.redirect:
                    self.send_response(302)
                    self.send_header("Location", "/other")
                    self.end_headers()
                    return
                self.respond(dict(data=dict(id="01", status=case.status), debug="hidden-server-data"))

        http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=http.serve_forever, kwargs=dict(poll_interval=.02), daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        auth = patch.dict(os.environ, CTF_TOKEN="dummy-credential", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        auth.start()
        self.addCleanup(auth.stop)
        self.c.update(contest=True, preprocess=False)
        self.c["api"].update(base_url=f"http://127.0.0.1:{http.server_port}", contest_id="loopback",
                             list_path="/tasks", submit_path="/tasks/{id}/submit", auto_submit=True)
        self.ctl = Controller(self.b, Models())
        self.addAsyncCleanup(self.ctl.shutdown)

    async def pull(self):
        self.ctl.start_poll()
        await self.ctl.polling
        self.ctl.receive()
        self.assertEqual(len(self.b.all()), 1)
        self.assertFalse(self.requests)

    async def solve(self, answer="blue", qid="01"):
        async def worker(ctx):
            self.assertNotIn("source_key", ctx["assigned"])
            return solved(answer)
        c = self.ctl
        c.agents.solve = worker
        c.approved.add(qid)
        await c.schedule()
        await next(iter(c.jobs.values())).call
        await c.collect()
        await c.reviews()
        await c.checking[2]
        await c.reviews()
        self.assertIsNone(c.submissions.active)

    async def deliver(self, controller=None, deadline=0):
        queue = (controller or self.ctl).submissions
        queue.tick(paused=False, deadline=deadline)
        if queue.active:
            await asyncio.gather(queue.active[1], return_exceptions=True)
            queue.tick(paused=False, deadline=deadline)

    def restart(self):
        board = Board(self.c)
        self.addCleanup(board.db.close)
        controller = Controller(board, Models())
        self.addAsyncCleanup(controller.shutdown)
        controller.recover()
        return controller

    async def test_post_after_review_and_restart(self):
        await self.pull()
        await self.pull()
        await self.solve()
        self.assertEqual(self.b.question("01")["work"]["submission"], "待提交")
        c = self.restart()
        c.submissions.tick(paused=True, deadline=0)
        self.assertFalse(self.requests)
        await self.deliver(c)
        await self.deliver(self.restart())
        self.assertEqual(self.requests, [("/tasks/01/submit","Bearer dummy-credential",dict(id="01",flag="blue"))])
        state = Console(c).state()
        self.assertTrue(state["autoSubmit"])
        self.assertEqual(state["tasks"][0]["work"]["review"], CONFIRMED)
        self.assertNotIn("dummy-credential", json.dumps(state))
        self.assertNotIn("hidden-server-data", json.dumps(state))
        with c.b.db:
            c.wp.sync(c.b.question("01"))
        self.assertIn("平台通过，判分结果来自比赛接口", c.wp.doc("01")["text"])

    async def test_local_or_failed_review_never_posts(self):
        with patch.dict(self.c["api"], list_path=""):
            self.add(1)
        await self.solve(qid="1")
        self.assertNotIn("submission", self.b.question("1")["work"])
        self.ctl.start_poll()
        await self.ctl.polling
        self.ctl.receive()
        await self.solve("red")
        await self.deliver()
        self.assertEqual(self.b.question("01")["work"]["review"], FAILED)
        self.assertFalse(self.requests)

    async def test_rejected_is_held_not_reposted(self):
        await self.pull()
        self.status = "incorrect"
        await self.solve()
        old = self.root / self.b.question("01")["archive"]
        await self.deliver()
        q = self.b.question("01")
        self.assertEqual((q["work"]["review"], q["status"], q["held"]), (REJECTED, OPEN, 1))
        self.assertTrue((old/"WP.md").is_file())
        self.assertEqual(self.b.requests()[0]["qid"], "01")
        self.b.enqueue("release","01")
        self.ctl.commands()
        await self.solve()
        await self.deliver()
        self.assertEqual(len(self.requests), 1)
        self.assertIn("已跳过", self.b.question("01")["work"]["submission"])

    async def test_ambiguous_response_and_manual_resolution(self):
        self.status = "queued"
        await self.pull()
        await self.solve()
        await self.deliver()
        q = self.b.question("01")
        self.assertEqual((q["status"],q["work"]["review"]), (DONE,PASSED))
        self.assertIn("未确认", q["work"]["submission"])
        self.b.enqueue("accepted","01")
        self.ctl.commands()
        await self.deliver(self.restart())
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.b.question("01")["work"]["review"], CONFIRMED)

    async def test_interrupted_post_does_not_replay(self):
        await self.pull()
        await self.solve()
        with self.b.db:
            self.b.db.execute("UPDATE submissions SET state='sending'")
        await self.deliver(self.restart())
        self.assertFalse(self.requests)
        self.assertIn("服务中断",self.b.question("01")["work"]["submission"])

    async def test_manual_feedback_wins_late_response(self):
        await self.pull()
        await self.solve()
        self.status = "incorrect"
        queue = self.ctl.submissions
        queue.tick(paused=False, deadline=0)
        await queue.active[1]
        self.b.enqueue("accepted","01")
        self.ctl.commands()
        await self.deliver()
        self.assertEqual(self.b.question("01")["work"]["review"], CONFIRMED)
        self.assertFalse(self.b.requests())

    async def test_destination_change_cancels_request(self):
        await self.pull()
        await self.solve()
        self.c["api"]["submit_path"] = "/next/{id}"
        await self.deliver(self.restart())
        self.assertFalse(self.requests)
        self.assertIn("未提交", self.b.question("01")["work"]["submission"])

    async def test_no_automatic_backfill(self):
        await self.pull()
        self.c["api"]["auto_submit"] = False
        self.ctl = self.restart()
        await self.solve()
        self.c["api"]["auto_submit"] = True
        await self.deliver(self.restart())
        self.assertFalse(self.requests)
        self.assertEqual(self.b.question("01")["work"]["review"], PASSED)

    async def test_missing_auth(self):
        await self.pull()
        await self.solve()
        with patch.dict(os.environ, CTF_TOKEN=""):
            await self.deliver()
        self.assertFalse(self.requests)
        self.assertIn("缺少比赛授权",self.b.question("01")["work"]["submission"])

    async def test_timeout_and_stale_contest(self):
        await self.pull()
        await self.solve()
        with patch("contest.submit.submit", side_effect=TimeoutError("dummy-credential")) as send:
            await self.deliver()
            await self.deliver(self.restart())
            send.assert_called_once()
        self.assertIn("未确认",self.b.question("01")["work"]["submission"])
        self.assertNotIn("dummy-credential",json.dumps(Console(self.ctl).state()))
        self.b.enqueue("reopen","01")
        self.ctl.commands()
        self.c["api"]["contest_id"] = "another-contest"
        await self.solve()
        self.assertNotIn("submission",self.b.question("01")["work"])

    async def test_deadline(self):
        await self.pull()
        await self.solve()
        await self.deliver(deadline=time.time()-1)
        self.assertFalse(self.requests)
        self.assertIn("截止",self.b.question("01")["work"]["submission"])

    async def test_refuse_cross_origin_and_redirect(self):
        with self.assertRaises(FeedError):
            Client(self.c["api"]).post("https://other.invalid/submit", {})
        self.redirect = True
        await self.pull()
        await self.solve()
        await self.deliver()
        self.assertEqual(len(self.requests),1)
        self.assertIn("未确认", self.b.question("01")["work"]["submission"])

    async def test_isolated_config_and_status_parser(self):
        self.assertEqual(verdict({"ok":True}, "01"), "unknown")
        self.assertEqual(verdict({"data":{"status":"correct","id":"10"}}, "01"), "unknown")
        with patch("contest.config.CONTEST_ID","spring-2026"), patch("contest.config.API",TEST_API):
            cfg=configuration("ccb.json")
            self.assertTrue(cfg["state"].endswith("/runtime/contests/spring-2026"))
            self.assertTrue(cfg["manifest"].endswith("/inbox/spring-2026/tasks.json"))
        with patch("contest.config.CONTEST_ID","../bad"):
            with self.assertRaises(ValueError):
                configuration("ccb.json")
        with patch("contest.config.API",dict(TEST_API,auto_submit=True)):
            with self.assertRaises(ValueError):
                configuration("ccb.json")
