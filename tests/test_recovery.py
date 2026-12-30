import io
import json
import subprocess
import sys
import time
import unittest

from ctfboard.board import DONE
from ctfboard.controller import Controller
from ctfboard.feed import API, FeedError, copy_limited
from .test_board import Files, Models, reply


class Robustness(Files, unittest.TestCase):
    def test_short_transfer_and_cross_origin(self):
        body = io.BytesIO(b"123")
        body.headers = {"Content-Length": "5"}
        with self.assertRaises(FeedError):
            copy_limited(body, self.root / "tmp", 100)
        api = API(self.c["api"])
        for url in ("//other.invalid/file", "http://ccb.xctf.org.cn/test"):
            with self.assertRaises(FeedError):
                api.request(url)

    def test_interactive_service(self):
        # No eligible tasks. No model or remote platform requests.
        config = self.root / "local.json"
        # Satisfy the launch path check even when the optional CLIs are absent.
        # No task can run, so these executables must never receive a model request.
        config.write_text(json.dumps({**self.c, "codex": sys.executable, "omp": sys.executable}))
        command = [sys.executable, "-m", "ctfboard", "-c", str(config)]
        def send(*args):
            return subprocess.check_output([*command, *args], text=True, timeout=5)
        def wait_for(sql):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if self.b.rows(sql):
                    return
                time.sleep(0.04)
            self.fail("condition not reached: " + sql)
        p = subprocess.Popen([*command, "run"], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
        try:
            wait_for("SELECT * FROM events WHERE kind='巡检'")
            send("pause")
            send("tell", "all", "第 1 条消息")
            send("sync")
            wait_for("SELECT * FROM mailbox WHERE slot=5")
            send("resume")
            send("stop")
            log = p.communicate(timeout=5)[0]
            self.assertEqual(p.returncode, 0, log)
            self.assertIn("已停止", log)
            self.assertIn("第 1 条消息", log)
            self.assertEqual(len(self.b.rows("SELECT * FROM commands WHERE done=1")), 5)
        finally:
            if p.poll() is None:
                p.terminate()
            p.communicate(timeout=5)


class Recovery(Files, unittest.IsolatedAsyncioTestCase):
    async def test_reopen_keeps_first_archive(self):
        self.add(1)
        models = Models()
        ctl = Controller(self.b, models)
        self.addAsyncCleanup(ctl.shutdown)
        async def answer(data):
            return reply(state="solved", answer="blue", steps=[dict(action="读", observation="蓝色")])
        models.solve = answer
        folders = []
        for attempt in range(2):
            if attempt:
                self.b.enqueue("reopen", "1")
                ctl.commands()
            ctl.approved.add("1")
            await ctl.schedule()
            await ctl.jobs[1].call
            await ctl.collect()
            await ctl.reviews()
            await ctl.checking[2]
            await ctl.reviews()
            q = self.b.question("1")
            self.assertEqual(q["status"], DONE)
            folders.append(self.root / q["archive"])
        self.assertNotEqual(*folders)
        self.assertTrue(all((p / "WP.md").is_file() for p in folders))
        self.assertEqual(len((folders[1] / "session.jsonl").read_text().splitlines()), 5)

    async def test_cursor_and_missing_file(self):
        (self.root / "file").write_text("abcde")
        self.add(1, attachments=["file"])
        models = Models()
        ctl = Controller(self.b, models)
        self.addAsyncCleanup(ctl.shutdown)
        self.b.assign("1", 1)
        self.b.report("1", 1, reply(next_file=1, next_offset=2), 0)
        ctl.recover()
        ctl.approved.add("1")
        await ctl.schedule()
        await ctl.jobs[1].call
        await ctl.collect()
        self.assertEqual(models.reports[0]["assigned"]["preview"]["text"], "cde")
        (self.root / "tasks/1/attachments/01-file").unlink()
        ctl.jobs[1].ready = 0
        await ctl.schedule()
        self.assertFalse(ctl.jobs)
        self.assertTrue(self.b.question("1")["held"])

    async def test_noneligible_does_not_displace(self):
        self.c["workers"] = 1
        self.add(1)
        self.add(2, category="其他")
        t = 1
        ctl = Controller(self.b, Models(), clock=lambda: t)
        self.addAsyncCleanup(ctl.shutdown)
        ctl.approved.add("1")
        await ctl.schedule()
        await ctl.jobs[1].call
        await ctl.collect()
        t += 600
        await ctl.schedule()
        self.assertEqual(ctl.jobs[1].qid, "1")
        self.assertEqual(self.b.question("2")["status"], "未做")
