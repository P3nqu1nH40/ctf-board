"""Local browser client. HTTP workers hand off all state access to the scheduler."""
import asyncio
import json
import mimetypes
import secrets
import threading
import time
from concurrent.futures import TimeoutError as DispatchTimeout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .board import DONE, dump
from .controller import eligible
from .feed import ID
from .writeups import bundle
from tools.capture import ROOT as CAPTURE

ASSETS = Path(__file__).with_name("ui")
STATIC = {"/wp.js":"wp.js","/wp.css":"wp.css","/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}
ARCHIVE_ACTIONS = {"reopen", "accepted", "rejected"}
TASK_ACTIONS = {"hold", "release", "note", "pin", "handoff", "model"} | ARCHIVE_ACTIONS
ACTIONS = {"ask", "tell", "sync", "pause", "resume", "deadline", "board_model"} | TASK_ACTIONS


class Console:
    def __init__(self, controller, demo=False):
        self.ctl = controller
        self.b = controller.b
        self.demo = demo

    def command(self, body):
        if body == {"kind": "stop", "target": "confirmed"}:
            return {"seq": self.b.enqueue("stop")}
        if isinstance(body, dict) and body.get("kind") == "assist":
            if self.ctl.stopping or set(body) != {"kind", "request", "target", "choice", "text"}:
                raise ValueError("求助请求格式错误或主控已停止")
            rid, qid, choice, answer = (body[k] for k in ("request", "target", "choice", "text"))
            if (type(rid) is not int or not 0 < rid < 2**63 or not isinstance(qid, str)
                    or choice not in ("master", "user", "retry") or not isinstance(answer, str)
                    or len(answer) > 4000 or bool(answer.strip()) != (choice == "user")):
                raise ValueError("请选择协助方式，手动回答需填写 1 至 4000 个字符")
            self.ctl.resolve_help(rid, qid, choice, answer.strip())
            return {"handled": rid}
        if not isinstance(body, dict) or set(body) - {"kind", "target", "text"}:
            raise ValueError("命令格式错误")
        kind, target, text = (body.get(k, "") for k in ("kind", "target", "text"))
        if not all(isinstance(x, str) for x in (kind, target, text)) or kind not in ACTIONS:
            raise ValueError("不支持的命令")
        text = text.strip()
        if len(text) > 4000 or bool(text) != (kind in {"ask", "tell", "note", "pin", "model", "deadline", "board_model"}):
            raise ValueError("请检查消息内容，最多 4000 个字符")
        if kind == "deadline" and (not text.isascii() or not text.isdigit() or len(text) > 11):
            raise ValueError("截止时间无效")
        if kind == "pin" and text not in {"on", "off"}:
            raise ValueError("置顶操作无效")
        if kind in ("model", "board_model"):
            role = target if kind == "board_model" else "omp"
            if role not in (self.ctl.master, "omp") or (text != "@default" and text not in self.ctl.options(role)):
                raise ValueError("请选择对应角色已配置的模型")
        if kind in TASK_ACTIONS:
            q = self.b.question(target)
            if kind == "handoff" and not q["owner"]:
                raise ValueError("题目当前没有执行者")
            if kind in ARCHIVE_ACTIONS and q["status"] != DONE:
                raise ValueError("只能重开已解出的题目")
            if kind not in ARCHIVE_ACTIONS and q["status"] == DONE:
                raise ValueError("题目已解出，请先重开")
        elif kind == "tell":
            if target not in {"all", *(str(n+1) for n in range(self.ctl.c["workers"]))}:
                raise ValueError("未知智能体")
        elif target and kind != "board_model":
            raise ValueError("目标无效")
        if self.ctl.stopping:
            raise ValueError("主控已停止")
        return {"seq": self.b.enqueue(kind, target, text)}

    def state(self):
        c = self.ctl
        b = self.b
        tasks = b.summary()
        competition = None
        if c.c.get("api", {}).get("adapter") in ("ccb_visible", "ccb"):
            try:
                competition = json.loads((b.root / "contest.json").read_text(encoding="utf8"))
                cards = competition.pop("questions")
                for row in tasks:
                    row["platform"] = cards.get(row["id"])
            except (OSError, ValueError, KeyError):
                competition = None
        summaries = c.wp.summary()
        for row in tasks:
            row["wp"] = summaries.get(row["id"])
        for q in tasks:
            q["eligible"] = eligible(c.c, q)
        slots = {j["slot"]: j for j in c.active()}
        workers = []
        for i in range(1, c.c["workers"] + 1):
            w = slots.get(i, dict(slot=i, id=None, seconds=0, progress="空闲", failures=0))
            w["unread"] = len(b.messages(i))
            w["cooldown"] = max(0, int(c.cooldown.get(i, 0)-c.clock()))
            job = c.jobs.get(i)
            if not job or not job.call:
                w["model"] = c.worker_model(b.question(job.qid)["work"]) if job else c.selected_model("omp")
            w["model"] = w.get("model") or "CLI 默认模型"
            workers.append(w)
        chat = b.rows("""SELECT seq,stamp,kind,slot,qid,text FROM events
            WHERE kind IN ('发信','主控','上报','主控错误')
            ORDER BY seq DESC LIMIT 70""")[::-1]
        for e in chat:
            if e["kind"] == "发信":
                command = b.rows("SELECT * FROM commands WHERE seq=?", (int(e["text"]),))[0]
                e["command"] = command
                if command["kind"] == "tell":
                    e["unread"] = b.rows("""SELECT COUNT(*) AS n FROM mailbox
                        JOIN deliveries ON mailbox.seq=deliveries.mail WHERE deliveries.command=?
                        AND received=0""", (command["seq"],))[0]["n"]
        events = b.rows("""SELECT * FROM events WHERE kind!='发信'
                          ORDER BY seq DESC LIMIT 150""")
        for e in events:
            e["text"] = e["text"][:1800]
        return dict(tasks=tasks, competition=competition, workers=workers, wpEnabled=not c.wp.disabled, events=events, chat=chat, demo=self.demo,
                    assistance=b.requests(), paused=c.paused, planning=bool(c.planning or c.help_task),
                    polling=bool(c.polling), checking=c.checking[0] if c.checking else None,
                    autoSubmit=c.submissions.enabled, submitting=c.submissions.active[0]["qid"] if c.submissions.active else None,
                    master=c.master, masterName=c.master_name,
                    modelSettings={role: dict(choices=c.options(role), current=c.selected_model(role),
                                              default=c.c.get(role + "_model") or "",
                                              selected=c.model_overrides.get(role, "@default"))
                                   for role in (c.master, "omp")},
                    models=c.options(), deadline=c.deadline, stallRounds=c.c.get("stall_rounds", 3),
                    slice=c.c["slice_seconds"], nextPoll=max(0, int(c.next_poll - c.clock())),
                    source="离线演练" if self.demo else (
                        urlsplit(c.c["api"]["base_url"]).hostname
                        if c.c.get("api", {}).get("list_path") else "本地清单"),
                    pending=b.rows("SELECT seq,kind FROM commands WHERE done=0"),
                    now=time.time())

    def detail(self, qid):
        q = self.b.question(qid)
        info = self.b.root / "tasks" / qid / "task.json"
        task = json.loads(info.read_text(encoding="utf-8")) if info.is_file() else {}
        history = self.b.rows("SELECT * FROM events WHERE qid=? ORDER BY seq DESC LIMIT 200", (qid,))
        work = q["work"]
        work.pop("recent", None)
        candidate = self.b.candidate(qid, work)["answer"] if work.get("candidate") else ""
        return dict(task=q, candidate=candidate, description=task.get("description", "本地题面不可用"),
                    files=task.get("files", []), history=history)

    def archive_path(self, qid, name):
        q = self.b.question(qid)
        if not q["archive"] or name not in ("WP.md", "session.jsonl"):
            raise ValueError("未找到归档")
        path = (self.b.root / q["archive"] / name).resolve()
        if not path.is_relative_to(self.b.root / "solved") or not path.is_file():
            raise ValueError("归档不可用")
        return path

    async def writeup(self, path, body):
        parts=path.split("/")
        if (self.ctl.wp.disabled or len(parts) not in (4,5) or parts[1:3]!=["api","wp"]
                or not ID.fullmatch(parts[3])):
            raise ValueError("WP 路径无效")
        qid=parts[3]
        wp=self.ctl.wp
        if body is not None:
            if len(parts)!=4 or self.ctl.stopping:
                raise ValueError("WP 编辑请求无效")
            return await wp.edit(qid,body)
        if len(parts)==4:
            return wp.detail(qid)
        data=wp.read(qid,parts[4])
        if parts[4]=="WP.zip":
            return await asyncio.to_thread(bundle,*data)
        return data

    def handle(self, path, body):
        if path == "/api/command" and body is not None:
            return self.command(body)
        if body is None:
            if path == "/api/state":
                return self.state()
            parts = path.split("/")
            if len(parts) in (4, 5) and parts[1:3] == ["api", "task"] and ID.fullmatch(parts[3]):
                if len(parts) == 4:
                    return self.detail(parts[3])
                return self.archive_path(parts[3], parts[4])
        raise ValueError("请求路径无效")


class Handler(BaseHTTPRequestHandler):
    # Never write request targets, user messages or access keys to HTTP logs.
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def respond(self, status, body, mime="application/json"):
        file = isinstance(body, Path)
        if file:
            size = body.stat().st_size
        else:
            if not isinstance(body, bytes):
                body = dump(body).encode()
            size = len(body)
        self.send_response(status)
        self.send_header("Content-Type", mime + ("; charset=utf-8" if mime.startswith("text/") or mime=="application/json" else ""))
        if mime in ("text/markdown","application/zip"):
            self.send_header("Content-Disposition", 'attachment; filename="WP.'+("zip" if mime=="application/zip" else "md")+'"')
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self'; script-src 'self'; "
                         "img-src 'self' blob:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
        if file:
            self.send_header("Content-Disposition", f'attachment; filename="{body.name}"')
        self.end_headers()
        if file:
            with body.open("rb") as src:
                while block := src.read(65536):
                    self.wfile.write(block)
        else:
            self.wfile.write(body)

    def serve(self):
        server = self.server
        path = urlsplit(self.path).path
        if self.headers.get("Host") != server.host or self.headers.get("Origin", server.origin) != server.origin:
            return self.respond(403, {"error": "请求来源无效"})
        if self.command == "GET" and path == "/markdown-it.js":
            lib = CAPTURE/"node_modules/markdown-it/dist/markdown-it.min.js"
            return self.respond(200,lib.read_bytes(),"text/javascript") if lib.is_file() else self.respond(404,{})
        if self.command == "GET" and path in STATIC:
            file = ASSETS / STATIC[path]
            return self.respond(200, file.read_bytes(), mimetypes.guess_type(file.name)[0])
        key = self.headers.get("X-Board-Key", "")
        if not key.isascii() or not secrets.compare_digest(key, server.key):
            return self.respond(401, {"error": "请用主控终端打印的完整链接打开控制台"})
        body = None
        wp = path.startswith("/api/wp/")
        if self.command == "POST":
            if ((path != "/api/command" and not wp) or self.headers.get("Origin") != server.origin or
                    self.headers.get_content_type() != "application/json" or
                    self.headers.get("Transfer-Encoding")):
                return self.respond(403, {"error": "请求格式无效"})
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= (8*1024*1024 if wp else 32768):
                return self.respond(413, {"error": "请求长度无效"})
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("需要 JSON 对象")
            dump(body).encode("utf-8")
        async def dispatch():
            if wp:
                return await server.console.writeup(path,body)
            return server.console.handle(path, body)
        future = asyncio.run_coroutine_threadsafe(dispatch(), server.loop)
        try:
            data = future.result(timeout=25 if wp else 8)
        except DispatchTimeout:
            future.cancel()
            return self.respond(503, {"error": "主控繁忙，请检查运行日志"})
        if wp and isinstance(data,bytes):
            mime="image/png" if path.endswith(".png") else "application/zip" if path.endswith(".zip") else "text/markdown"
            return self.respond(200,data,mime)
        return self.respond(200, data, "text/plain" if isinstance(data, Path) else "application/json")

    def do_GET(self):
        try:
            self.serve()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except (UnicodeError, json.JSONDecodeError):
            self.respond(400, {"error": "消息编码或格式无效"})
        except (ValueError, RecursionError) as exc:
            self.respond(400, {"error": str(exc)[:150]})
        except Exception:
            self.respond(500, {"error": "无法处理请求，请检查本地运行状态"})

    do_POST = do_GET


class Server(ThreadingHTTPServer):
    def __init__(self, ctl, port, demo=False):
        super().__init__(("127.0.0.1", port), Handler)
        self.loop = asyncio.get_running_loop()
        self.console = Console(ctl, demo)
        self.key = secrets.token_urlsafe(32)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host
        self.url = self.origin + "/#key=" + self.key
        self.thread = threading.Thread(target=self.serve_forever, args=(0.1,), daemon=True)

    async def __aenter__(self):
        self.thread.start()
        return self

    async def __aexit__(self, *args):
        await asyncio.to_thread(self.shutdown)
        self.server_close()
        self.thread.join()
