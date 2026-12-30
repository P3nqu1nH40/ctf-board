import asyncio
import unittest
import zipfile

from ctfboard.agents import preview, Agents
from ctfboard.controller import Controller, waiting
from ctfboard.strategy import progress
from ctfboard.web import Console
from tools import view
from tools.verify import local_check
from .test_board import Files, Models, reply


def solved(answer):
    return reply(state="solved", findings="核对原文", answer=answer,
                 steps=[dict(action="逐字读取", observation=answer)])


class Tools(Files, unittest.TestCase):
    def test_safe_archive_and_read_views(self):
        with zipfile.ZipFile(self.root / "input.zip", "w") as z:
            z.writestr("folder/notes.txt", "COLOR=blue")
        self.add(1, attachments=["input.zip"])
        task = preview(self.root, "1", (1, 0))
        self.assertEqual(task["files"][0]["type"], "ZIP")
        self.assertIn("notes.txt", task["preview"]["analysis"])
        self.assertEqual(preview(self.root, "1", (2, 0), "strings")["preview"]["analysis"], "COLOR=blue")
        self.assertEqual(view(b"hi", "", "hex"), "68 69")

    def test_archive_rejected_before_output(self):
        with zipfile.ZipFile(self.root / "input.zip", "w") as z:
            z.writestr("ok.txt", "hello")
            z.writestr("../escape", "hello")
        self.add(1, attachments=["input.zip"])
        files = preview(self.root, "1", (0, 0))["files"]
        self.assertEqual(len(files), 1)
        self.assertIn("受限", files[0]["type"])
        self.assertFalse((self.root / "escape").exists())

    def test_offline_flag_review(self):
        raw = "FLAG{hello}".encode().hex()
        task = dict(description="格式 TEST{}", files=[dict(size=len(raw))],
                    preview=dict(text=raw, end=len(raw)))
        self.assertEqual(local_check(task, "TEST{hello}")["state"], "pass")
        self.assertEqual(local_check(task, "TEST{helllo}")["state"], "fail")
        task["preview"]["offset"] = 1
        self.assertIsNone(local_check(task, "TEST{hello}"))

    def test_distinct_chunks(self):
        w = {}
        for i in range(6):
            w = progress(w, reply(), (1, i), 3)
            self.assertFalse(w["stalled"])


class Scheduling(Files, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.t = 1
        self.models = Models()
        self.ctl = Controller(self.b, self.models, clock=lambda: self.t)
        self.addAsyncCleanup(self.ctl.shutdown)
        self.add(2)
        self.ctl.approved.add("1")

    async def round(self):
        self.t += 20
        await self.ctl.schedule()
        await asyncio.gather(*(j.call for j in self.ctl.jobs.values() if j.call))
        await self.ctl.collect()

    async def check(self):
        await self.ctl.reviews()
        await self.ctl.checking[2]
        await self.ctl.reviews()

    async def test_stall_handoff_then_help(self):
        for _ in range(3):
            await self.round()
        self.assertIn("1", self.ctl.transfers)
        await self.round()
        self.assertEqual(self.b.question("1")["owner"], 2)
        self.assertEqual(self.models.reports[-1]["handover"]["rounds"], 3)
        await self.round()
        await self.round()
        self.assertTrue(self.b.question("1")["held"])
        self.assertEqual(self.b.requests()[0]["qid"], "1")

    async def test_pin_deadline_model_and_handover(self):
        self.c.update(omp_model="a", omp_models=["b"], workers=1)
        panel = Console(self.ctl)
        await self.round()
        self.ctl.approved.add("2")
        for kind, value in (("pin","on"), ("model","b")):
            panel.command(dict(kind=kind, target="2", text=value))
        with self.assertRaises(ValueError):
            panel.command(dict(kind="model", target="2", text="--unlisted"))
        panel.command(dict(kind="deadline", text="1900000000"))
        self.ctl.commands()
        await self.round()
        self.assertEqual(self.models.reports[-1]["model"], "b")
        self.assertEqual(self.b.question("2")["owner"], 1)
        self.assertEqual(panel.state()["deadline"], 1900000000)

    async def test_shared_and_dispatch(self):
        with self.b.db:
            self.b.save("2", dict(shared=["分别检查列名和数据"], near=True))
        await self.round()
        self.assertEqual(self.models.reports[0]["shared_methods"][0]["id"], "2")
        self.ctl.plan_ids = {"1", "2"}
        self.ctl.plan_visits = {"1": 1}
        self.ctl.dispatch([dict(id="1", action="extend", reason="收尾"),
                           dict(id="2", action="prioritize", reason="优先")])
        self.assertEqual(self.ctl.limit(self.ctl.jobs[1]), 900)
        self.assertTrue(self.b.question("2")["work"]["urgent"])
        self.b.enqueue("handoff", "1")
        self.ctl.commands()
        await self.round()
        self.assertEqual(self.b.question("1")["owner"], 2)

    async def test_failure_returns_then_asks(self):
        async def worker(ctx):
            return solved("wrong")
        self.models.solve = worker
        for i in range(2):
            await self.round()
            self.assertEqual(self.b.question("1")["work"]["review"], "等待复核")
            self.assertNotIn("1", [q["id"] for q in waiting(self.c, self.b.all(), [])])
            await self.check()
            q = self.b.question("1")
            self.assertEqual(q["work"]["review"], "复核失败")
            self.assertEqual(q["held"], i)
            self.assertFalse(q["archive"])
        self.assertEqual(len(self.b.requests()), 1)

    async def test_recover_review_manual_hold_and_platform(self):
        async def worker(ctx):
            return solved("blue")
        self.models.solve = worker
        await self.round()
        self.b.enqueue("hold", "1")
        self.ctl.commands()
        await self.ctl.reviews()
        self.assertIsNone(self.ctl.checking)
        self.assertFalse(self.b.requests())
        self.ctl = Controller(self.b, self.models)
        self.addAsyncCleanup(self.ctl.shutdown)
        self.ctl.recover()
        self.b.enqueue("release", "1")
        self.ctl.commands()
        await self.check()
        q = self.b.question("1")
        self.assertEqual(q["work"]["review"], "复核通过")
        self.assertEqual(Console(self.ctl).detail("1")["candidate"], "blue")
        self.b.enqueue("accepted", "1")
        self.ctl.commands()
        self.assertEqual(self.b.question("1")["work"]["review"], "平台通过")
        self.b.enqueue("rejected", "1")
        self.ctl.commands()
        self.assertIsNone(self.b.question("1")["archive"])
        self.assertTrue((self.root / q["archive"] / "WP.md").exists())

    async def test_review_uses_independent_prompt(self):
        a = Agents(self.c)
        async def stub(key, prompt, schema, **kw):
            self.assertNotIn("secret_candidate", prompt)
            return dict(answer="", evidence="缺证据")
        a.invoke = stub
        check = await a.verify(dict(description="read", files=[]), "secret_candidate")
        self.assertEqual(check["state"], "uncertain")
