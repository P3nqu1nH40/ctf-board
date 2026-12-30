"""Persist the decision to submit alongside the verified answer. Never replay an uncertain POST."""
import asyncio
import hashlib
import json
import os
import time

from contest import submit
from .board import DONE
from .strategy import PASSED
from .transport import ID, source_key


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class Submissions:
    def __init__(self, board, feedback):
        self.b = board
        self.feedback = feedback
        self.api = board.config.get("api", {})
        self.enabled = bool(board.config.get("contest") is True
                            and self.api.get("auto_submit") is True
                            and self.api.get("submit_path") and source_key(self.api))
        self.active = None

    def matches(self, qid):
        if not self.enabled or not ID.fullmatch(qid):
            return False
        try:
            path = self.b.root / "tasks" / qid / "task.json"
            task = json.loads(path.read_text(encoding="utf8"))
            return task.get("id") == qid and task.get("source_key") == source_key(self.api)
        except (OSError, ValueError, AttributeError):
            return False

    def enqueue(self, qid, work, reply):
        # Called in the same SQLite transaction as the successful review.
        if not self.matches(qid):
            return
        turn = work["candidate"]
        if not self.b.db.execute("SELECT 1 FROM turns WHERE seq=? AND qid=? AND role='omp'",
                                 (turn, qid)).fetchone():
            return
        inserted = self.b.db.execute("""
            INSERT OR IGNORE INTO submissions(turn,qid,source,destination,signature,state)
            VALUES(?,?,?,?,?,'pending')""",
            (turn, qid, source_key(self.api), digest(self.api["submit_path"]), digest(reply["answer"])))
        work["submission"] = "待提交" if inserted.rowcount else "相同答案已有提交记录，已跳过"
        self.b.event("自动交题", work["submission"], qid, work["slot"])

    def current(self, row):
        q = self.b.question(row["qid"])
        p = q["work"]
        if q["status"] == DONE and p.get("candidate") == row["turn"] and p.get("review") == PASSED:
            return p

    def finish(self, row, result, note=""):
        qid = row["qid"]
        with self.b.db:
            self.b.db.execute("UPDATE submissions SET state=? WHERE turn=?", (result, row["turn"]))
            p = self.current(row)
            if not p:
                self.b.event("自动交题", "题目状态已变更，保留当前结果。", qid)
            elif result in ("accepted", "rejected"):
                self.feedback(result, qid, "", automatic=True)
            else:
                p["submission"] = note or "结果未确认，请查看平台记录，不会自动重发"
                self.b.save(qid, p)
                self.b.event("自动交题", p["submission"], qid)

    def recover(self):
        for row in self.b.rows("SELECT * FROM submissions WHERE state='sending'"):
            self.finish(row, "unknown", "提交时服务中断，请核对平台记录，不会自动重发")

    def collect(self):
        row, task = self.active
        self.active = None
        try:
            result = task.result()
        except (Exception, asyncio.CancelledError):
            # Responses, request URLs and exception messages may contain credentials.
            result = "unknown"
        if result not in ("accepted", "rejected"):
            result = "unknown"
        self.finish(row, result)

    def tick(self, *, paused, deadline):
        if self.active:
            if not self.active[1].done():
                return
            self.collect()
        if paused:
            return
        rows = self.b.rows("SELECT * FROM submissions WHERE state='pending' ORDER BY turn LIMIT 1")
        if not rows:
            return
        row = rows[0]
        qid = row["qid"]
        p = self.current(row)
        if (not p or not self.matches(qid) or source_key(self.api) != row["source"]
                or digest(self.api["submit_path"]) != row["destination"]):
            self.finish(row, "skipped", "比赛、接口或题目状态已变更，未提交")
            return
        if self.b.question(qid)["held"]:
            self.finish(row, "skipped", "题目已挂起，未提交")
            return
        if deadline and time.time() >= deadline:
            self.finish(row, "skipped", "已到比赛截止时间，未提交")
            return
        if self.api.get("auth_header") and not os.getenv("CTF_TOKEN"):
            self.finish(row, "skipped", "缺少比赛授权，未提交，请手动核对")
            return
        answer = self.b.candidate(qid, p)["answer"]
        if digest(answer) != row["signature"]:
            self.finish(row, "skipped", "答案发生变化，未提交")
            return
        with self.b.db:
            # Commit before starting I/O. A crash after this point requires manual reconciliation.
            updated = self.b.db.execute("UPDATE submissions SET state='sending' WHERE turn=? AND state='pending'",
                                        (row["turn"],))
            if not updated.rowcount:
                return
            p["submission"] = "提交中"
            self.b.save(qid, p)
            self.b.event("自动交题", "提交中", qid, p["slot"])
        self.active = (row, asyncio.create_task(asyncio.to_thread(submit.submit, self.api, qid, answer)))

    async def shutdown(self):
        if self.active:
            await asyncio.gather(self.active[1], return_exceptions=True)
            self.collect()
