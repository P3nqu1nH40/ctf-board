import asyncio
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from ctfboard.__main__ import configuration
from ctfboard.agents import validate_report
from ctfboard.board import Board, NEW, OPEN, DONE, exclusive
from ctfboard.controller import Controller
from ctfboard.feed import sync
from ctfboard.view import render


def reply(**kwargs):
    return dict(dict(state="progress", difficulty="高", findings="第一个字段为行号",
                     answer="", message="", steps=[], next_file=0, next_offset=0), **kwargs)


class Models:
    def __init__(self):
        self.reports = []
        self.plans = []

    async def verify(self, task, candidate):
        return dict(state="pass" if candidate == "blue" else "fail", reason="演练用独立答案")

    async def solve(self, data):
        self.reports.append(data)
        return reply()

    async def plan(self, context):
        self.plans.append(context)
        return dict(order=context["schedulable"][::-1], reply="主控收到", guidance=[])


# A local test run must never use live competition routes or real submission settings.
TEST_API = dict(base_url="https://ccb.xctf.org.cn", list_path="", detail_path="", auto_submit=False,
                auth_header="Authorization", auth_prefix="Bearer ",
                fields=dict(items="data.items", detail="data", id="id", name="name", category="category",
                            description="description", files="attachments", file_url="url", file_name="name"))


class Files:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        with patch("contest.config.API", TEST_API), patch("contest.config.CONTEST_ID", "ccb"):
            self.c = configuration("ccb.json")
        self.c.pop("contest", None)
        self.c.update(state=tmp.name, manifest=str(self.root / "tasks.json"))
        self.b = Board(self.c)
        self.addCleanup(self.b.db.close)
        self.errors = []

    def emit(self, kind, data):
        if kind == "task":
            self.b.add(data)
        else:
            self.errors.append(data)

    def add(self, n, **kw):
        rows = [dict(dict(id=str(i + 1), name="相同题名", category="puzzle", description="查看附件"),
                     **kw) for i in range(n)]
        Path(self.c["manifest"]).write_text(json.dumps(rows))
        sync(self.c, {q["id"] for q in self.b.all()}, self.emit)


class Rules(Files, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.t = 100
        self.models = Models()
        self.ctl = Controller(self.b, self.models, clock=lambda: self.t)
        self.addAsyncCleanup(self.ctl.shutdown)

    async def start(self, n):
        self.add(n)
        self.ctl.approved = {str(i + 1) for i in range(n)}
        await self.ctl.schedule()
        await self.finish_round()

    async def finish_round(self):
        await asyncio.gather(*(j.call for j in self.ctl.jobs.values() if j.call))
        await self.ctl.collect()

    async def test_deadline_and_reentry(self):
        await self.start(6)
        self.assertEqual(len(self.ctl.jobs), 5)
        self.assertEqual(self.b.question("6")["status"], NEW)
        self.t += 599
        await self.ctl.schedule()
        await self.finish_round()
        self.assertEqual(self.b.question("1")["owner"], 1)
        self.t += 1
        await self.ctl.schedule()
        old = self.b.question("1")
        self.assertIsNone(old["owner"])
        self.assertEqual((old["status"], old["difficulty"]), (OPEN, "高"))
        self.assertEqual(self.b.history("1")[0]["text"], "第一个字段为行号")
        self.assertEqual(self.b.question("6")["owner"], 1)
        self.assertEqual(self.b.question("5")["visits"], 1)
        self.assertEqual(len(self.ctl.jobs), 5)
        await self.finish_round()
        self.assertEqual(len(self.b.rows("SELECT * FROM events WHERE kind='交接'")), 1)

    async def test_no_fresh_continues_then_release(self):
        self.c["workers"] = 1
        await self.start(1)
        self.t += 601
        await self.ctl.schedule()
        self.assertEqual(self.b.question("1")["visits"], 1)
        await self.finish_round()
        self.add(2)
        self.ctl.approved.add("2")
        self.t += 1
        await self.ctl.schedule()
        self.assertEqual(self.b.question("2")["owner"], 1)

    async def test_idle_takes_new_without_preemption(self):
        await self.start(2)
        self.add(3)
        self.ctl.approved.add("3")
        self.t += 900
        await self.ctl.schedule()
        self.assertEqual([q["owner"] for q in self.b.all()], [1, 2, 3])

    async def test_controller_and_mailboxes(self):
        self.add(6)
        self.b.enqueue("ask", text="进度呢")
        self.b.enqueue("tell", "2", "注意第二行")
        self.ctl.commands()
        self.ctl.plan()
        await self.ctl.planning
        self.ctl.plan()
        self.assertEqual(self.models.plans[0]["user_questions"][0]["text"], "进度呢")
        await self.ctl.schedule()
        await self.finish_round()
        self.assertEqual(self.b.question("6")["owner"], 1)
        self.assertEqual(len(self.models.reports), 5)
        for data in self.models.reports:
            self.assertEqual(len(data["messages"]), 6 + int(data["slot"] == 2))
            self.assertFalse(self.b.messages(data["slot"]))
        self.add(7)
        for slot in range(1, 6):
            self.assertIn("新题 7", self.b.messages(slot)[0]["text"])

    async def test_periodic_check_300(self):
        calls = []
        self.ctl.source = lambda *_: calls.append(self.t)
        for t in (100, 399, 400):
            self.t = t
            await self.ctl.tick()
            if self.ctl.polling:
                await self.ctl.polling
        self.assertEqual(calls, [100, 400])
        self.assertEqual(self.ctl.next_check, 700)

    async def test_hold_recovery_and_pause(self):
        await self.start(2)
        self.b.enqueue("hold", "1")
        self.ctl.commands()
        await self.ctl.schedule()
        self.assertTrue(self.b.question("1")["held"])
        self.assertIsNone(self.b.question("1")["owner"])
        self.ctl.jobs.clear()  # emulate a crashed controller
        self.ctl.recover()
        self.assertIsNone(self.b.question("2")["owner"])
        self.b.enqueue("release", "1")
        self.b.enqueue("pause")
        self.ctl.commands()
        await self.ctl.schedule()
        self.assertFalse(self.ctl.jobs)
        self.assertFalse(self.b.question("1")["held"])

    async def test_hung_turn_cancelled_before_switch(self):
        self.c["workers"] = 1
        await self.start(2)
        started = asyncio.Event()
        cancelled = asyncio.Event()
        async def stuck(data):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
        self.models.solve = stuck
        self.t += 300
        await self.ctl.schedule()
        await asyncio.wait_for(started.wait(), 2)
        self.t += 300
        await self.ctl.schedule()
        self.assertTrue(cancelled.is_set())
        self.assertEqual(self.b.question("2")["owner"], 1)
        self.assertEqual(self.b.question("1")["difficulty"], "高")

    async def test_report_archive_after_review_no_poll(self):
        async def solved(data):
            return reply(state="solved", answer="blue", message="完成",
                         steps=[dict(action="读取第二行", observation="blue")])
        self.models.solve = solved
        await self.start(2)
        self.assertFalse(self.ctl.jobs)
        self.assertTrue(all(q["work"]["review"] == "等待复核" and not q["archive"] for q in self.b.all()))
        await self.ctl.reviews()
        while self.ctl.checking:
            await self.ctl.checking[2]
            await self.ctl.reviews()
        self.assertIn("完成", self.ctl.reasons)
        archives = set()
        for q in self.b.all():
            self.assertEqual(q["status"], DONE)
            p = self.root / q["archive"]
            archives.add(p)
            self.assertIn("读取第二行", (p / "WP.md").read_text())
            data = [json.loads(x) for x in (p / "session.jsonl").read_text().splitlines()]
            self.assertEqual([x["role"] for x in data], ["controller", "omp"])
        self.assertEqual(len(archives), 2)

    async def test_unvalidated_solve_rejected(self):
        for item in (reply(state="solved", answer="hi"), reply(difficulty="简单"),
                     reply(findings=""), reply(next_file=-1)):
            with self.assertRaises(ValueError):
                validate_report(item)
        async def broken(data):
            return reply(state="solved")
        self.models.solve = broken
        await self.start(1)
        self.assertEqual(self.b.question("1")["status"], OPEN)
        self.assertTrue(self.b.messages(1))
        self.assertFalse((self.root / "solved").exists())


class Import(Files, unittest.TestCase):
    def test_escape_and_lock(self):
        self.add(2, name="<script>unsafe()</script>")
        self.b.assign("1", 1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.b.assign("2", 1)
        with exclusive(self.root), self.assertRaises(ValueError):
            with exclusive(self.root):
                pass
        render(self.b, "测试")
        page = (self.root / "board.html").read_text()
        self.assertNotIn("<script>unsafe", page)
        self.assertIn("&lt;script&gt;", page)

    def test_incomplete_input_does_not_publish(self):
        self.add(1, attachments=["no.txt"])
        self.assertEqual(len(self.errors), 1)
        self.assertFalse(self.b.all())
        self.assertFalse((self.root / "tasks" / "1").exists())
        (self.root / "no.txt").write_text("ok")
        self.add(1, attachments=["no.txt"])
        self.add(1, attachments=["no.txt"])
        self.assertEqual(len(self.b.messages(1)), 1)

    def test_traversal(self):
        self.add(1, id="../bad")
        self.add(1, attachments=["../bad"])
        self.assertFalse(self.b.all())
        self.assertEqual(len(self.errors), 2)

    def test_api_auth_pages_mapping_and_idempotence(self):
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization")))
                if self.path.startswith("/list"):
                    data = {"rows": [{"code": 12, "name": "puzzle"}] if self.path.endswith("1") else []}
                elif self.path == "/info/12":
                    data = {"data": dict(category="logic", description="line one",
                                         attachments=[dict(url="/file?key=secret", name="../note.txt")])}
                else:
                    data = None
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode() if data else b"Hello")
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            api = self.c["api"]
            api.update(base_url=f"http://127.0.0.1:{server.server_port}",
                       list_path="/list?page={page}", detail_path="/info/{id}")
            api["fields"].update(id="code", items="rows")
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with patch.dict(os.environ, CTF_TOKEN="unit-test"):
                    sync(self.c, set(), self.emit)
                    sync(self.c, {"12"}, self.emit)
            finally:
                server.shutdown()
        self.assertFalse(self.errors)
        self.assertEqual(len(requests), 6)
        self.assertTrue(all(token == "Bearer unit-test" for _, token in requests))
        folder = self.root / "tasks/12"
        self.assertNotIn("secret", (folder / "task.json").read_text())
        self.assertEqual(next((folder / "attachments").iterdir()).read_bytes(), b"Hello")
        self.assertEqual(self.b.question("12")["status"], NEW)
