"""Single-writer scheduling loop. Network and model calls do not block the clock."""
import asyncio
import json
import time
from dataclasses import dataclass
from threading import Event

from .agents import ASSIST, PLAN, REVIEW, SCHEDULE, preview, validate, validate_report
from .board import NEW, OPEN, DONE
from .strategy import (REVIEWING, FAILED, UNCERTAIN, CONFIRMED, REJECTED,
                       handover, priority, progress)
from tools.verify import local_check
from tools.ctf import READ_ONLY, analyze
from tools.ctf.execution import EXECUTION, perform
from tools.capture import clean
from .feed import sync, explain
from .writeups import Writeups
from .submissions import Submissions


@dataclass
class Job:
    qid: str
    start: float
    checkpoint: float
    call: asyncio.Task | None = None
    through: int = 0
    ready: float = 0
    failures: int = 0
    cursor: tuple = (0, 0)
    extended: bool = False
    attachment: str = ""
    model: str = ""
    turn_start: float = 0
    tool: str = "auto"


def eligible(config, row):
    return (row.get("work", {}).get("review") != REVIEWING and not row["held"] and row["status"] != DONE and
            row["category"].strip().casefold() in
            {cat.strip().casefold() for cat in config["categories"]})


def waiting(config, board, order, closing=False):
    rank = {qid: i for i, qid in enumerate(order)}
    candidates = [q for q in board if q["owner"] is None and eligible(config, q)]
    return sorted(candidates, key=lambda q: priority(q, rank, closing))


def summary_error(exc):
    if isinstance(exc, asyncio.TimeoutError):
        return "超时"
    if isinstance(exc, (json.JSONDecodeError, UnicodeError)):
        return "回报 JSON 无效"
    if type(exc) is ValueError:
        return str(exc)[:300]
    return type(exc).__name__


async def cancel(task):
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class Controller:
    def __init__(self, board, agents, *, clock=time.monotonic, source=sync):
        self.b = board
        self.wp = Writeups(board)
        self.submissions = Submissions(board, self.adjust)
        self.c = board.config
        self.agents = agents
        self.master = self.c.get("master", "codex")
        self.master_name = "OpenCode" if self.master == "opencode" else "Codex"
        # Board-local choices are shared with the CLI transport; leave JSON defaults intact.
        self.model_overrides = getattr(agents, "model_overrides", {})
        self.model_overrides.clear()
        for role in (self.master, "omp"):
            row = board.db.execute("SELECT value FROM settings WHERE key=?", (role + "_model",)).fetchone()
            if row and row[0] in self.options(role):
                self.model_overrides[role] = row[0]
        self.clock = clock
        self.source = source
        self.jobs = {}
        self.order = []
        self.guidance = {}
        self.approved = set()
        self.reasons = set()
        self.planning = None
        self.retry_plan = 0
        self.polling = None
        self.incoming = asyncio.Queue()
        self.stop_feed = Event()
        self.next_poll = 0
        self.next_check = 0
        self.stopping = False
        self.plan_asks = []
        self.checking = None
        self.transfers = {}
        self.plan_visits = {}
        self.cooldown = {}
        self.deadline = float((board.rows("SELECT value FROM settings WHERE key='deadline'") or [{"value": 0}])[0]["value"])
        self.paused = False
        self.help_task = None

    def recover(self):
        for q in self.b.all():
            if q["owner"]:
                self.b.checkpoint(q["id"], "主控重启，回收上次占用", True)
        self.b.restore_requests()
        self.submissions.recover()
        self.reasons.add("启动")

    def start_poll(self):
        loop = asyncio.get_running_loop()
        known = {q["id"] for q in self.b.all()}

        def emit(kind, data):
            loop.call_soon_threadsafe(self.incoming.put_nowait, (kind, data))

        self.polling = asyncio.create_task(asyncio.to_thread(
            self.source, self.c, known, emit, self.stop_feed))
        self.next_poll = self.clock() + self.c["poll_seconds"]

    def receive(self):
        while not self.incoming.empty():
            kind, data = self.incoming.get_nowait()
            if kind == "task":
                self.b.add(data)
                self.reasons.add("黑板更新")
            else:
                self.b.log("拉取错误", data)
        if self.polling and self.polling.done():
            try:
                self.polling.result()
            except Exception as exc:
                self.b.log("拉取错误", explain(exc))
            self.polling = None
            self.b.log("巡检", "本次题源检查结束")

    def active(self):
        return [dict(slot=slot, id=job.qid, seconds=int(self.clock() - job.start),
                     progress="运行中" if job.call else "等待下一轮",
                     failures=job.failures, model=job.model, attachment=job.attachment,
                     budget=self.limit(job), tool=job.tool, turn_seconds=int(self.clock()-job.turn_start) if job.call else 0)
                for slot, job in sorted(self.jobs.items())]

    def heartbeat(self):
        active = self.active()
        text = "，".join(f"OMP {j['slot']} {j['id']} {j['seconds']}s {j['progress']}"
                         for j in active) or "无运行任务"
        self.b.log("巡检", text)
        self.next_check = self.clock() + self.c["poll_seconds"]
        self.reasons.add("定期巡检")

    def options(self, role="omp"):
        names = [self.c.get(role + "_model"), *self.c.get(role + "_models", [])]
        return list(dict.fromkeys(m for m in names if m))

    def selected_model(self, role):
        return self.model_overrides.get(role) or self.c.get(role + "_model") or ""

    def worker_model(self, work):
        specific = work.get("model")
        return specific if specific and specific in self.options() else self.selected_model("omp")

    def change_model(self, role, name):
        # Repeat validation when consuming commands queued before a config change.
        if role not in ("omp", self.master) or (name != "@default" and name not in self.options(role)):
            self.b.event("模型切换", "配置已更新，忽略不可用的模型")
            return
        key = role + "_model"
        if name == "@default":
            self.b.db.execute("DELETE FROM settings WHERE key=?", (key,))
            self.model_overrides.pop(role, None)
        else:
            self.b.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, name))
            self.model_overrides[role] = name
        label = self.master_name + " 主控" if role == self.master else "OMP 默认"
        self.b.event("模型切换", f"{label}下次调用使用 {self.selected_model(role) or 'CLI 默认模型'}")

    def adjust(self, kind, qid, text, *, automatic=False):
        q = self.b.question(qid)
        p = q["work"]
        if kind in ("accepted", "rejected"):
            if q["status"] != DONE:
                return
            p.pop("submission", None)
            if automatic:
                p["submission"] = CONFIRMED if kind == "accepted" else REJECTED
            if kind == "accepted":
                p["review"] = CONFIRMED
                self.b.event("平台反馈", "自动交题，平台判定通过" if automatic else "用户确认平台已通过", qid)
            else:
                reason = ("平台判定答案错误，已暂停。请核对格式或补充线索后再继续。" if automatic
                          else "用户反馈平台驳回，需更换方法重新核对。")
                p.update(review=REJECTED, rejects=0, review_reason=reason, near=False)
                self.b.db.execute("UPDATE questions SET status=?,archive=NULL,held=? WHERE id=?",
                                  (OPEN, int(automatic), qid))
                if automatic:
                    self.b.event("平台反馈", "自动交题，平台驳回", qid)
                    self.b.request_help(qid, p["slot"], reason)
                self.b.event("备注", reason, qid)
                self.approved.discard(qid)
        elif q["status"] == DONE:
            return
        elif kind == "pin":
            p["pinned"] = text == "on"
            self.b.event("调度", "用户置顶" if p["pinned"] else "取消置顶", qid)
        elif kind == "model":
            if text == "@default":
                p.pop("model", None)
            elif text in self.options():
                p["model"] = text
            else:
                return
            self.b.event("调度", f"下轮使用 {self.worker_model(p) or 'CLI 默认模型'}", qid)
        elif kind == "handoff":
            if q["owner"] and p.get("review") != REVIEWING:
                self.transfers[qid] = "用户要求交接"
        self.b.save(qid, p)
        self.reasons.add("平台反馈" if automatic else "用户调整")

    def dispatch(self, directives):
        seen = set()
        for item in directives:
            qid, action, reason = item["id"], item["action"], item["reason"].strip()[:300]
            if qid in seen or qid not in self.plan_ids or not reason:
                continue
            seen.add(qid)
            q = self.b.question(qid)
            if not eligible(self.c, q):
                continue
            p = q["work"]
            if action == "prioritize" and not q["owner"]:
                p["urgent"] = True
                self.b.save(qid, p)
                self.b.event("调度", "主控优先 · " + reason, qid)
            elif q["owner"] and q["owner"] in self.jobs:
                job = self.jobs[q["owner"]]
                if job.qid != qid or self.plan_visits.get(qid) != q["visits"]:
                    continue
                if action == "extend" and not job.extended:
                    job.extended = True
                    self.b.event("调度", "主控延长半个时间片 · " + reason, qid)
                elif action == "handoff" and not p.get("pinned"):
                    self.transfers[qid] = "主控交接 · " + reason

    async def verify(self, qid, work):
        report = self.b.candidate(qid, work)
        task = preview(self.b.root, qid, work.get("cursor", (1, 0)))
        verdict = local_check(task, report["answer"])
        if verdict is None:
            verdict = await asyncio.wait_for(self.agents.verify(task, report["answer"]), self.c["master_timeout"])
        validate(verdict, REVIEW)
        if not verdict["reason"].strip():
            raise ValueError("复核缺少依据")
        return verdict

    async def reviews(self):
        if self.checking:
            qid, turn, task = self.checking
            q = self.b.question(qid)
            p = q["work"]
            if q["held"] or p.get("candidate") != turn or p.get("review") != REVIEWING:
                await cancel(task)
            elif not task.done():
                return
            else:
                try:
                    verdict = task.result()
                    if verdict["state"] == "pass":
                        self.b.archive(qid, p["slot"], self.b.candidate(qid, p), verdict,
                                       on_verified=self.submissions.enqueue)
                        self.reasons.add("完成")
                except Exception as exc:
                    verdict = dict(state="uncertain", reason="无法完成复核：" + summary_error(exc))
                with self.b.db:
                    self.b.record(qid, p["slot"], "review", verdict)
                    if verdict["state"] != "pass":
                        p["review"] = FAILED if verdict["state"] == "fail" else UNCERTAIN
                        p.update(review_reason=verdict["reason"][:1400], near=False,
                                 rejects=p.get("rejects", 0) + 1)
                        self.b.save(qid, p)
                        self.b.event(p["review"], p["review_reason"], qid)
                        self.b.event("备注", p["review"] + " · " + p["review_reason"], qid)
                        if p["review"] == UNCERTAIN or p["rejects"] >= 2:
                            self.b.db.execute("UPDATE questions SET held=1 WHERE id=?", (qid,))
                            self.b.request_help(qid, p["slot"], "候选答案未通过核验。" + p["review_reason"])
                        else:
                            self.reasons.add("复核退回")
            self.checking = None
        if not self.paused:
            for q in self.b.all():
                p = q["work"]
                if p.get("review") == REVIEWING and not q["held"]:
                    self.b.log("复核", "正在独立核对原始证据", q["id"])
                    self.checking = (q["id"], p["candidate"], asyncio.create_task(self.verify(q["id"], p)))
                    break

    def limit(self, job):
        return self.c["slice_seconds"] * (1.5 if job.extended else 1)

    def commands(self):
        rows = self.b.rows("SELECT * FROM commands WHERE done=0 AND kind!='ask' ORDER BY seq")
        for cmd in rows:
            kind, target, text = cmd["kind"], cmd["target"], cmd["text"]
            with self.b.db:
                if kind == "stop":
                    self.stopping = True
                elif kind == "sync":
                    self.next_poll = 0
                elif kind == "pause":
                    self.paused = True
                elif kind == "resume":
                    self.paused = False
                    self.reasons.add("恢复")
                elif kind == "tell":
                    self.b.notify(text, None if target == "all" else int(target), cmd["seq"])
                elif kind in ("pin", "handoff", "model", "accepted", "rejected"):
                    self.adjust(kind, target, text)
                elif kind == "board_model":
                    self.change_model(target, text)
                elif kind == "deadline":
                    self.deadline = float(text)
                    self.b.db.execute("INSERT OR REPLACE INTO settings VALUES('deadline',?)", (text,))
                    self.reasons.add("截止时间调整")
                elif kind == "reopen":
                    changed = self.b.db.execute(
                        "UPDATE questions SET status='求解中', archive=NULL, held=0 "
                        "WHERE id=? AND status='已解出'", (target,))
                    if changed.rowcount:
                        self.b.save(target, {"model": self.b.question(target)["work"].get("model", "")})
                        self.b.event("备注", "用户要求重新核验，旧归档保留。", target)
                        self.approved.discard(target)
                        self.reasons.add("用户重开")
                elif kind in ("note", "hold", "release"):
                    if kind == "note":
                        self.b.event("备注", text, target)
                    else:
                        self.b.db.execute("DELETE FROM assistance WHERE qid=?", (target,))
                        self.b.db.execute("UPDATE questions SET held=? WHERE id=?",
                                          (int(kind == "hold"), target))
                    self.reasons.add("用户调整")
                self.b.event("用户", f"#{cmd['seq']} {kind} {target} {text}")
                self.b.db.execute("UPDATE commands SET done=1 WHERE seq=?", (cmd["seq"],))

    def resolve_help(self, request_id, qid, choice, answer):
        # Dispatched on the controller loop. Claim exactly this request, even across tabs.
        request = self.b.rows("SELECT id FROM assistance WHERE id=? AND qid=? AND master=0",
                              (request_id, qid))
        if not request or not self.b.question(qid)["held"]:
            raise ValueError("这条求助已处理，请刷新后查看")
        with self.b.db:
            if choice == "master":
                self.b.db.execute("UPDATE assistance SET master=1 WHERE id=?", (request_id,))
                self.b.event("用户", "请主控回答求助", qid)
            elif choice == "user":
                self.resume_help(qid, "用户答复：" + answer)
            elif choice == "retry":
                self.resume_help(qid, "用户选择让 OMP 自行处理。请尝试其他可行方法，复核已有线索，"
                                      "避免重复上次尝试。若仍缺必要信息，请再次明确求助。")
            else:
                raise ValueError("未知协助方式")

    def resume_help(self, qid, message):
        self.b.db.execute("DELETE FROM assistance WHERE qid=?", (qid,))
        self.b.db.execute("UPDATE questions SET held=0 WHERE id=?", (qid,))
        p = self.b.question(qid)["work"]
        p.update(stalls=0, streak=0, rejects=0, stalled=False)
        self.b.save(qid, p)
        self.b.event("备注", message, qid)
        self.guidance.pop(qid, None)
        self.reasons.add("求助已处理")

    async def ask_master(self, request):
        qid = request["qid"]
        # Reuse the attachment the worker saw, not the cursor requested for its next turn.
        rows = self.b.rows("SELECT payload FROM turns WHERE qid=? AND role='controller' "
                           "ORDER BY seq DESC LIMIT 1", (qid,))
        last = json.loads(rows[0]["payload"]).get("assigned", {}) if rows else {}
        part = last.get("preview", {}) if isinstance(last, dict) else {}
        cursor = (part.get("index", 1), part.get("offset", 0))
        context = dict(question=request["question"], assigned=preview(self.b.root, qid, cursor),
                       history=self.b.history(qid, 16))
        with self.b.db:
            self.b.record(qid, None, "assistance", context)
        return await asyncio.wait_for(self.agents.assist(context), self.c["master_timeout"])

    async def help_queue(self):
        # One independent master call at a time. Other tasks continue while it runs.
        if self.help_task:
            req, task = self.help_task
            qid = req["qid"]
            if not self.b.rows("SELECT id FROM assistance WHERE id=?", (req["id"],)):
                await cancel(task)
            elif not task.done():
                return
            else:
                try:
                    result = task.result()
                    validate(result, ASSIST)
                    message = result["message"].strip()
                    if not message:
                        raise ValueError("主控未给出有效答复")
                except Exception as exc:
                    result = dict(state="blocked", message="主控协助失败：" + summary_error(exc))
                    message = result["message"]
                with self.b.db:
                    self.b.record(qid, None, self.master, result)
                    self.b.event("主控", f"#{qid} 协助回复 · {message}", qid)
                    if result["state"] == "answered":
                        self.resume_help(qid, "主控答复：" + message)
                    else:
                        self.b.db.execute("DELETE FROM assistance WHERE id=?", (req["id"],))
                        self.b.request_help(qid, req["slot"], req["question"], message[:4000])
            self.help_task = None
        queued = self.b.rows("SELECT * FROM assistance WHERE master=1 ORDER BY id LIMIT 1")
        if queued:
            self.help_task = (queued[0], asyncio.create_task(self.ask_master(queued[0])))

    def plan(self):
        now = self.clock()
        if self.planning and self.planning.done():
            try:
                reply = self.planning.result()
                validate(reply, SCHEDULE if "dispatch" in reply else PLAN)
                self.order = reply["order"]
                self.approved = self.plan_ids
                self.guidance.update({g["id"]: g["message"] for g in reply["guidance"]
                                      if g["id"] in self.plan_ids})
                with self.b.db:
                    self.dispatch(reply.get("dispatch", []))
                    self.b.record(None, None, self.master, reply)
                    for ask in self.plan_asks:
                        self.b.event("提问", f"#{ask['seq']} {ask['text']}")
                        self.b.db.execute("UPDATE commands SET done=1 WHERE seq=?", (ask["seq"],))
                    self.b.event("主控", reply["reply"])
            except Exception as exc:
                self.b.log("主控错误", summary_error(exc) + "，30 秒后重试")
                self.retry_plan = now + 30
                self.reasons.add("重试")
            self.planning = None
        if self.planning or now < self.retry_plan:
            return
        asks = self.b.rows("SELECT * FROM commands WHERE kind='ask' AND done=0 ORDER BY seq")
        if not asks and not self.reasons:
            return
        if not asks and self.paused:
            return
        rows = self.b.summary()
        if not asks and not self.jobs and not any(eligible(self.c, q) for q in rows):
            if not self.reasons.intersection({"完成", "子智能体上报"}):
                self.reasons.clear()
                return
        self.plan_ids = {q["id"] for q in rows if eligible(self.c, q)}
        self.plan_visits = {q["id"]: q["visits"] for q in rows}
        self.plan_asks = asks
        context = dict(reasons=sorted(self.reasons), board=rows, active=self.active(),
                       free=self.c["workers"] - len(self.jobs), paused=self.paused,
                       schedulable=sorted(self.plan_ids), user_questions=asks,
                       seconds_to_end=int(self.deadline-time.time()) if self.deadline else None,
                       history=self.b.rows("SELECT kind,text FROM events WHERE kind IN "
                                           "('主控','提问','上报','已解出') ORDER BY seq DESC LIMIT 12")[::-1])
        with self.b.db:
            self.b.record(None, None, "controller", context)
        self.planning = asyncio.create_task(asyncio.wait_for(
            self.agents.plan(context), self.c["master_timeout"]))
        self.reasons.clear()

    def begin_turn(self, slot, job):
        qid = job.qid
        mail = self.b.messages(slot)
        job.through = mail[-1]["seq"] if mail else 0
        q = self.b.question(qid)
        job.tool = q["work"].get("next_tool", "auto")
        if job.tool in EXECUTION and self.c.get("omp_execution") is not True:
            job.tool = "auto"
        if job.tool in READ_ONLY or job.tool in EXECUTION:
            job.cursor = (job.cursor[0], 0)
        assigned = preview(self.b.root, qid, job.cursor, job.tool)
        job.model = self.worker_model(q["work"])
        job.turn_start = self.clock()
        part = assigned.get("preview")
        if part:
            job.cursor = (part["index"], part["offset"])
        job.attachment = (assigned["files"][part["index"]-1]["name"] if part else "")
        shared = [dict(id=other["id"], method=other["work"]["shared"][-1])
                  for other in sorted(self.b.all(), key=lambda r:r["touched"], reverse=True)
                  if other["id"] != qid and other["work"].get("shared")][:6]
        context = dict(slot=slot, assigned=assigned, model=job.model,
                       handover=handover(q["work"]), shared_methods=shared,
                       elapsed_seconds=int(self.clock() - job.start),
                       messages=[m["text"] for m in mail],
                       guidance=self.guidance.get(qid, ""), history=self.b.history(qid, 16),
                       board=self.b.summary())
        self.b.log("开始本轮", f"{job.model or '默认模型'} · {job.attachment or '题面'} · {job.tool}", qid, slot)
        job.call = asyncio.create_task(asyncio.wait_for(
            self.solve_turn(slot, job, context), self.c["turn_timeout"]))

    async def run_tool(self, slot, job, assigned):
        # The request and the result stay with the question across retries and handoffs.
        rows = self.b.rows("SELECT seq,payload FROM turns WHERE qid=? AND role='omp' "
                           "ORDER BY seq DESC LIMIT 1", (job.qid,))
        if not rows or self.c.get("omp_execution") is not True:
            raise ValueError("缺少可执行的工具请求")
        seq = rows[0]["seq"]
        request = json.loads(rows[0]["payload"])
        validate_report(request)
        if request.get("next_tool") != job.tool:
            raise ValueError("工具请求与当前回合不一致")
        saved = self.b.rows("SELECT payload FROM turns WHERE qid=? AND role='tool' AND seq>? "
                            "ORDER BY seq DESC LIMIT 1", (job.qid,seq))
        if saved:
            trace = json.loads(saved[0]["payload"])
            if trace.get("request_seq") == seq and trace.get("mode") == job.tool:
                return trace
        stop = Event()
        try:
            trace = await asyncio.to_thread(perform, self.b.root, assigned, job.tool,
                                            request["tool_input"], request["next_file"] or 1, stop)
        except Exception as exc:
            trace = dict(mode=job.tool, exit_code=-1, output=clean(summary_error(exc)), time=time.time())
        finally:
            stop.set()
        trace["request_seq"] = seq
        with self.b.db:
            self.b.record(job.qid, slot, "tool", trace)
            self.b.event("工具结果", f"{job.tool} · 退出码 {trace['exit_code']} · "
                         f"返回 {len(trace['output'])} 个字符", job.qid, slot)
        return trace

    async def solve_turn(self, slot, job, context):
        assigned = context["assigned"]
        part = assigned.get("preview")
        if job.tool in EXECUTION:
            context["tool_result"] = await self.run_tool(slot, job, assigned)
            if part:
                part["analysis"] = context["tool_result"]["output"]
        elif job.tool in READ_ONLY and part:
            entry = assigned["files"][part["index"]-1]
            folder = self.b.root / "tasks" / job.qid / "attachments"
            stop = Event()
            try:
                part["analysis"] = await asyncio.to_thread(analyze, folder, entry, job.tool, stop)
            except Exception as exc:
                part["analysis"] = f"{job.tool} 工具不可用或附件受限 · {type(exc).__name__}"
            finally:
                stop.set()
            self.b.log("工具结果", f"{job.tool} · {entry['name']} · 返回 {len(part['analysis'])} 个字符", job.qid, slot)
        with self.b.db:
            self.b.record(job.qid, slot, "controller", context)
        return await self.agents.solve(context)

    async def release(self, slot, reason):
        job = self.jobs.pop(slot)
        if job.call is not None:
            await cancel(job.call)
            with self.b.db:
                self.b.record(job.qid, slot, "interrupted", reason)
        self.b.checkpoint(job.qid, reason, True)

    async def collect(self):
        for slot, job in list(self.jobs.items()):
            if not job.call or not job.call.done():
                continue
            if self.b.question(job.qid)["held"]:
                continue  # A manual hold wins over a simultaneous worker result.
            call, job.call = job.call, None
            try:
                reply = call.result()
                validate_report(reply)
                if reply.get("next_tool") in EXECUTION and self.c.get("omp_execution") is not True:
                    raise ValueError("当前黑板未开启脚本和调试工具")
                old = self.b.question(job.qid)["work"]
                work = progress(old, reply, job.cursor, self.c.get("stall_rounds", 3))
                work.update(slot=slot, cursor=list(job.cursor), urgent=False, next_tool=reply.get("next_tool", "auto"))
                self.b.report(job.qid, slot, reply, job.through, work)
                job.cursor = (reply["next_file"], reply["next_offset"])
                job.ready = self.clock() + self.c["turn_interval"]
                if reply["message"] and reply["state"] != "blocked":
                    self.reasons.add("子智能体上报")
                if reply["state"] == "solved":
                    self.jobs.pop(slot)
                elif reply["state"] == "blocked":
                    await self.release(slot, "子智能体请求协助，等待选择处理方式")
                elif work["stalled"]:
                    reason = "连续多轮重复相同发现或失败方法，未获得新证据"
                    if work["stalls"] >= 2:
                        with self.b.db:
                            self.b.db.execute("UPDATE questions SET held=1 WHERE id=?", (job.qid,))
                            self.b.request_help(job.qid, slot, reason + "。请补充线索或选择下一步。")
                        await self.release(slot, "再次停滞，等待协助")
                    else:
                        self.b.log("备注", reason + "。请避开已失败的方法，独立尝试新思路。", job.qid, slot)
                        self.transfers[job.qid] = "无进展，提前交接"
                        self.reasons.add("停滞")
                elif work["near"] and not job.extended:
                    job.extended = True
                    self.b.log("调度", "接近完成，延长半个时间片", job.qid, slot)
                job.failures = 0
            except Exception as exc:
                error = summary_error(exc)
                job.failures += 1
                job.ready = self.clock() + min(60, 10 * job.failures)
                with self.b.db:
                    self.b.record(job.qid, slot, "error", error)
                    self.b.event("回报错误", error, job.qid, slot)
                if job.failures >= 3:
                    self.cooldown[slot] = self.clock() + 60
                    with self.b.db:
                        self.b.db.execute("UPDATE questions SET held=1 WHERE id=?", (job.qid,))
                        self.b.request_help(job.qid, slot, "连续三次调用失败，请检查模型配置。最近一次错误为 " + error)
                    await self.release(slot, "连续三次失败，槽位冷却 60 秒，等待协助")
                    self.reasons.add("子智能体上报")

    async def schedule(self):
        now = self.clock()
        for slot, job in list(self.jobs.items()):
            if self.paused or self.b.question(job.qid)["held"]:
                await self.release(slot, "用户暂停")
        if self.paused:
            return
        closing = 0 < self.deadline - time.time() < self.c.get("closing_seconds", 900)
        moved = {}
        for qid, reason in list(self.transfers.items()):
            slot = self.b.question(qid)["owner"]
            if slot in self.jobs:
                await self.release(slot, reason)
                moved[qid] = slot
            self.transfers.pop(qid, None)
        def candidates():
            return [q for q in waiting(self.c, self.b.all(), self.order, closing) if q["id"] in self.approved]
        queue = candidates()
        usable = [i for i in range(1, self.c["workers"]+1) if self.cooldown.get(i, 0) <= now]
        spare = len(usable) - len(self.jobs)
        priority_count = sum(q["work"].get("pinned", False) for q in queue)
        rotate = max(0, sum(q["status"] == NEW or bool(q["work"].get("urgent") or q["work"].get("pinned"))
                            for q in queue) - spare)
        for slot, job in sorted(self.jobs.items(), key=lambda x: (x[1].extended, x[1].start)):
            pinned = self.b.question(job.qid)["work"].get("pinned")
            forced = priority_count > spare and not pinned
            if forced or (rotate and now-job.start >= self.limit(job) and not pinned):
                await self.release(slot, "用户置顶优先" if forced else "时间片已到，交接给待领题目")
                spare += 1
                rotate = max(0, rotate-1)
            elif now - job.checkpoint >= self.limit(job):
                self.b.checkpoint(job.qid, "保存进展并继续原题", False)
                job.checkpoint = now
        queue = candidates()
        free = [i for i in usable if i not in self.jobs]
        for q in queue:
            if not free:
                break
            qid, meta = q["id"], q["work"]
            previous = moved.get(qid)
            if meta.get("stalled") or meta.get("review") == FAILED:
                previous = previous or meta.get("slot")
            slot = next((i for i in free if i != previous), free[0])
            free.remove(slot)
            self.b.assign(qid, slot)
            reason = ("用户置顶" if meta.get("pinned") else "临近截止，优先收尾" if closing and meta.get("near")
                      else "主控优先" if meta.get("urgent") else "未做题优先" if q["status"] == NEW else "继承交接记录")
            self.b.log("调度", reason, qid, slot)
            self.jobs[slot] = Job(qid, now, now, cursor=self.b.last_cursor(qid))
        for slot in usable:
            job = self.jobs.get(slot)
            if job and job.call is None and job.ready <= now:
                try:
                    self.begin_turn(slot, job)
                except (OSError, ValueError, KeyError) as exc:
                    with self.b.db:
                        self.b.db.execute("UPDATE questions SET held=1 WHERE id=?", (job.qid,))
                        self.b.event("题包错误", summary_error(exc), job.qid, slot)
                    await self.release(slot, "无法加载题包，已挂起")
                    self.reasons.add("子智能体上报")

    async def tick(self):
        self.commands()
        self.receive()
        await self.collect()
        if self.stopping:
            return
        if self.clock() >= self.next_poll and not self.polling:
            self.start_poll()
        if self.clock() >= self.next_check:
            self.heartbeat()
        await self.reviews()
        self.submissions.tick(paused=self.paused, deadline=self.deadline)
        await self.help_queue()
        self.plan()
        await self.schedule()
        await self.wp.tick()

    async def shutdown(self):
        self.stopping = True
        self.stop_feed.set()
        await self.collect()
        await cancel(self.planning)
        await self.submissions.shutdown()
        if self.checking:
            await cancel(self.checking[2])
        if self.help_task:
            await cancel(self.help_task[1])
        for slot in list(self.jobs):
            await self.release(slot, "主控退出，释放题目")
        if self.polling:
            await asyncio.gather(self.polling, return_exceptions=True)
            self.receive()
        try:
            await self.wp.pump(drain=True)
        except Exception as exc:
            self.b.log("截图","未完成的截图下次恢复 · "+type(exc).__name__)
        self.b.log("主控", "已停止")

    async def run(self, render, until_idle=False, initialize=None):
        self.recover()
        if initialize:
            initialize(self)
        try:
            while not self.stopping:
                await self.tick()
                render()
                if (until_idle and not self.polling and self.incoming.empty() and not self.jobs
                        and not self.planning and not self.checking and not self.help_task and not waiting(self.c, self.b.all(), self.order)):
                    break
                await asyncio.sleep(0.2)
        finally:
            await self.shutdown()
            render()
