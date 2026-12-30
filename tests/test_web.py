import asyncio
import http.client
import json
import unittest

from ctfboard.controller import Controller
from ctfboard.web import Server
from .test_board import Files, Models, reply


class BrowserAPI(Files, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ctl = Controller(self.b, Models())
        self.server = Server(self.ctl, 0)
        await self.server.__aenter__()
        self.addAsyncCleanup(self.server.__aexit__, None, None, None)
        self.addAsyncCleanup(self.ctl.shutdown)

    async def request(self, path, body=None, extra=None):
        def call():
            headers = {"Origin": self.server.origin, "X-Board-Key": self.server.key,
                       "Content-Type": "application/json"}
            headers.update(extra or {})
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
            try:
                conn.request("GET" if body is None else "POST", path,
                             None if body is None else json.dumps(body), headers)
                response = conn.getresponse()
                return response.status, response.read(), response.headers
            finally:
                conn.close()
        return await asyncio.to_thread(call)

    async def state(self):
        status, body, _ = await self.request("/api/state")
        self.assertEqual(status, 200)
        return json.loads(body)

    async def test_public_assets_private_state(self):
        for file in ("/", "/style.css", "/app.js"):
            code, body, headers = await self.request(file, extra={"X-Board-Key":""})
            self.assertEqual(code, 200)
            self.assertNotIn(self.server.key.encode(), body)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        for key in ("", "wrong"):
            self.assertEqual((await self.request("/api/state", extra={"X-Board-Key":key}))[0], 401)
        for field in ("Origin", "Host"):
            self.assertEqual((await self.request("/api/command", {"kind":"pause"},
                                                 {field:"other.invalid"}))[0], 403)
        self.assertFalse(self.b.rows("SELECT * FROM commands"))

    async def test_bad_commands_rejected(self):
        for body in ({"kind":"shell"}, {"kind":"stop"}, {"kind":"tell","target":"6","text":"x"},
                     {"kind":"note","target":"unknown","text":"x"}, {"kind":"ask","text":" "},
                     {"kind":"ask","text":"a"*4001}, {"kind":"sync","target":"x"}):
            self.assertEqual((await self.request("/api/command", body))[0], 400)
        self.assertFalse(self.b.rows("SELECT * FROM commands"))

    async def test_switch_board_models(self):
        from ctfboard.agents import Agents
        self.c.update(codex_models=["master-2"], omp_model="base", omp_models=["alt", "special"])
        self.add(1)
        async def select(kind, target, text, expected=200):
            status, _, _ = await self.request("/api/command", dict(kind=kind, target=target, text=text))
            self.assertEqual(status, expected)
            self.ctl.commands()
        await select("board_model", "codex", "alt", 400)
        await select("board_model", "other", "@default", 400)
        await select("board_model", "omp", "--unlisted", 400)
        await select("model", "1", "special")
        await select("board_model", "codex", "master-2")
        await select("board_model", "omp", "alt")
        state = await self.state()
        self.assertEqual(state["modelSettings"]["codex"]["current"], "master-2")
        self.assertEqual(state["workers"][0]["model"], "alt")
        self.assertEqual(self.ctl.worker_model(self.b.question("1")["work"]), "special")
        await select("model", "1", "@default")
        self.assertEqual(self.ctl.worker_model(self.b.question("1")["work"]), "alt")
        agents = Agents(self.c)
        restored = Controller(self.b, agents)
        self.assertEqual(agents.model_overrides, {"codex": "master-2", "omp": "alt"})
        self.assertEqual(restored.selected_model("omp"), "alt")
        await select("board_model", "codex", "@default")
        await select("board_model", "omp", "@default")
        self.assertEqual(self.ctl.selected_model("omp"), "base")
        self.assertEqual(self.ctl.selected_model("codex"), "")
        self.assertFalse(Controller(self.b, Agents(self.c)).model_overrides)

    async def test_pause_resume_and_sync(self):
        self.ctl.next_poll = 1234
        for kind in ("pause", "sync", "resume"):
            status, _, _ = await self.request("/api/command", {"kind":kind})
            self.assertEqual(status, 200)
            self.ctl.commands()
            self.assertEqual((await self.state())["paused"], kind != "resume")
        self.assertEqual(self.ctl.next_poll, 0)
        code, _, _ = await self.request("/api/command", {"kind":"stop", "target":"confirmed"})
        self.assertEqual(code, 200)
        self.ctl.commands()
        self.assertTrue(self.ctl.stopping)

    async def test_chat_queue_answer_and_worker_receipt(self):
        self.add(1)
        for action in [dict(kind="ask", text="目前进展"), dict(kind="tell", target="1", text="留言")]:
            code, _, _ = await self.request("/api/command", action)
            self.assertEqual(code, 200)
        before = await self.state()
        self.assertEqual(len(before["pending"]), 2)
        self.ctl.commands()
        self.ctl.plan()
        await self.ctl.planning
        self.ctl.plan()
        await self.ctl.schedule()
        sent = await self.state()
        self.assertEqual(sent["workers"][0]["id"], "1")
        self.assertEqual(sent["chat"][1]["unread"], 1)
        self.assertEqual(sent["chat"][-1]["text"], "主控收到")
        await self.ctl.jobs[1].call
        await self.ctl.collect()
        self.assertEqual((await self.state())["chat"][1]["unread"], 0)

    async def test_task_archive_and_scope(self):
        self.add(1)
        self.b.assign("1", 1)
        response = reply(state="solved", answer="blue", steps=[dict(action="读取",observation="blue")])
        self.b.report("1", 1, response, 0)
        self.b.archive("1", 1, response)
        url = "/api/task/1"
        self.assertEqual(json.loads((await self.request(url))[1])["task"]["status"], "已解出")
        for file in ("WP.md", "session.jsonl"):
            code, data, headers = await self.request(url + "/" + file)
            self.assertEqual(code, 200)
            self.assertIn(b"blue", data)
            self.assertIn("attachment", headers["Content-Disposition"])
        for file in ("/board.sqlite3", url+"/task.json", url+"/../../board.sqlite3", "/api/task/0"):
            self.assertEqual((await self.request(file))[0], 400)

    async def blocked(self):
        self.add(1)
        async def need_help(context):
            return reply(state="blocked", message="颜色是什么？")
        self.ctl.agents.solve = need_help
        self.ctl.approved.add("1")
        await self.ctl.schedule()
        await self.ctl.jobs[1].call
        await self.ctl.collect()
        self.assertFalse(self.ctl.jobs)
        self.assertTrue(self.b.question("1")["held"])
        request, = (await self.state())["assistance"]
        return dict(kind="assist", target="1", request=request["id"], text="")

    async def test_help_answer_follows_task_and_cannot_be_replayed(self):
        action = await self.blocked()
        for invalid in (dict(choice="user", text=" "), dict(choice="master", text="x"),
                        dict(choice="retry", target="2"), dict(choice="ignore")):
            self.assertEqual((await self.request("/api/command", {**action, **invalid}))[0], 400)
        action.update(choice="user", text="蓝色")
        self.assertEqual((await self.request("/api/command", action))[0], 200)
        self.assertFalse((await self.state())["assistance"])
        reports = Models()
        self.ctl.agents = reports
        await self.ctl.schedule()
        await self.ctl.jobs[1].call
        self.assertIn("蓝色", reports.reports[-1]["history"][-1]["text"])
        self.assertEqual((await self.request("/api/command", action))[0], 400)

    async def test_master_reply_and_retry_after_failure(self):
        action = await self.blocked()
        seen = []
        async def assist(context):
            seen.append(context)
            if len(seen) == 1:
                raise asyncio.TimeoutError
            return dict(state="answered", message="看第二行")
        self.ctl.agents.assist = assist
        for attempt in range(2):
            action["choice"] = "master"
            self.assertEqual((await self.request("/api/command", action))[0], 200)
            self.assertTrue((await self.state())["assistance"][0]["master"])
            await self.ctl.help_queue()
            await asyncio.gather(self.ctl.help_task[1], return_exceptions=True)
            await self.ctl.help_queue()
            if not attempt:
                request, = self.b.requests()
                self.assertIn("超时", request["error"])
                self.assertTrue(self.b.question("1")["held"])
                self.assertEqual((await self.request("/api/command", action))[0], 400)
                action["request"] = request["id"]
        self.assertEqual(seen[-1]["question"], "颜色是什么？")
        self.assertEqual(seen[-1]["assigned"]["id"], "1")
        self.assertFalse(self.b.question("1")["held"])
        self.assertIn("看第二行", self.b.history("1")[-1]["text"])

    async def test_retry_recovery_and_manual_holds(self):
        action = await self.blocked()
        with self.b.db:  # simulate an existing blocked question from before the help queue
            self.b.db.execute("DELETE FROM assistance")
        self.ctl.recover()
        self.ctl.recover()
        request, = self.b.requests()
        action.update(choice="retry", request=request["id"])
        self.assertEqual((await self.request("/api/command", action))[0], 200)
        self.assertFalse(self.b.question("1")["held"])
        self.assertIn("自行处理", self.b.history("1")[-1]["text"])
        self.b.enqueue("hold", "1")
        self.ctl.commands()
        self.ctl.recover()
        self.assertFalse(self.b.requests())
        self.assertTrue(self.b.question("1")["held"])

    async def test_late_master_response_cannot_override_hold(self):
        action = await self.blocked()
        async def assist(context):
            return dict(state="answered", message="旧回答")
        self.ctl.agents.assist = assist
        await self.request("/api/command", dict(action, choice="master"))
        await self.ctl.help_queue()
        await self.ctl.help_task[1]
        self.b.enqueue("hold", "1")
        self.ctl.commands()
        await self.ctl.help_queue()
        self.assertTrue(self.b.question("1")["held"])
        self.assertFalse(self.b.requests())
        self.assertNotIn("旧回答", str(self.b.history("1")))
