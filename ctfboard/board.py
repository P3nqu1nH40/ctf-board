"""SQLite is the source of truth. Only the scheduler assigns work."""
import json
import shutil
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
import fcntl

from .feed import safe_name
from .strategy import REVIEWING, PASSED

NEW, OPEN, DONE = "未做", "求解中", "已解出"


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


@contextmanager
def exclusive(root):
    with (root / ".controller.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("该黑板已有主控运行") from None
        yield


class Board:
    def __init__(self, config):
        self.config = config
        self.root = Path(config["state"]).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.root / "board.sqlite3", timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS questions(
              id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
              status TEXT DEFAULT '未做' CHECK(status IN ('未做','求解中','已解出')),
              owner INTEGER UNIQUE CHECK(owner BETWEEN 1 AND 5),
              difficulty TEXT CHECK(difficulty IN ('高','中','低')),
              visits INTEGER DEFAULT 0, started REAL, touched REAL DEFAULT 0,
              held INTEGER DEFAULT 0, archive TEXT,
              CHECK(owner IS NULL OR status='求解中'));
            CREATE TABLE IF NOT EXISTS events(
              seq INTEGER PRIMARY KEY, stamp REAL, kind TEXT, qid TEXT, slot INTEGER, text TEXT);
            CREATE INDEX IF NOT EXISTS event_lookup ON events(qid, kind, seq);
            CREATE TABLE IF NOT EXISTS turns(
              seq INTEGER PRIMARY KEY, stamp REAL, qid TEXT, slot INTEGER,
              role TEXT, payload TEXT);
            CREATE INDEX IF NOT EXISTS turn_lookup ON turns(qid, role, seq);
            CREATE TABLE IF NOT EXISTS commands(
              seq INTEGER PRIMARY KEY, kind TEXT, target TEXT, text TEXT, done INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS work(
              qid TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS submissions(
              turn INTEGER PRIMARY KEY, qid TEXT NOT NULL, source TEXT NOT NULL,
              destination TEXT NOT NULL, signature TEXT NOT NULL, state TEXT NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS submission_once
              ON submissions(source,qid,signature) WHERE state!='skipped';
            CREATE INDEX IF NOT EXISTS submission_state ON submissions(state,turn);
            CREATE INDEX IF NOT EXISTS turns_task ON turns(qid,role,seq);
            CREATE TABLE IF NOT EXISTS assistance(
              id INTEGER PRIMARY KEY AUTOINCREMENT, qid TEXT UNIQUE NOT NULL,
              slot INTEGER, question TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
              master INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS deliveries(
              command INTEGER, mail INTEGER PRIMARY KEY);
            CREATE INDEX IF NOT EXISTS deliveries_idx ON deliveries(command);
            CREATE TABLE IF NOT EXISTS mailbox(
              seq INTEGER PRIMARY KEY, slot INTEGER, text TEXT, received INTEGER DEFAULT 0);
        """)

    def rows(self, sql, args=()):
        return [dict(row) for row in self.db.execute(sql, args)]

    def all(self):
        rows = self.rows("SELECT q.*,w.data FROM questions q LEFT JOIN work w ON q.id=w.qid ORDER BY q.rowid")
        for row in rows:
            row["work"] = json.loads(row.pop("data") or "{}")
        return rows

    def save(self, qid, data):
        self.db.execute("INSERT OR REPLACE INTO work(qid,data) VALUES(?,?)", (qid, dump(data)))

    def candidate(self, qid, work):
        rows = self.rows("SELECT payload FROM turns WHERE seq=? AND qid=? AND role IN ('omp','local')",
                         (work.get("candidate"), qid))
        if not rows:
            raise ValueError("找不到该题候选回报")
        return json.loads(rows[0]["payload"])

    def question(self, qid):
        rows = self.rows("SELECT * FROM questions WHERE id=?", (qid,))
        if not rows:
            raise ValueError("未知题号")
        data = self.rows("SELECT data FROM work WHERE qid=?", (qid,))
        rows[0]["work"] = json.loads(data[0]["data"]) if data else {}
        return rows[0]

    def event(self, kind, text, qid=None, slot=None):
        self.db.execute("INSERT INTO events(stamp,kind,qid,slot,text) VALUES(?,?,?,?,?)",
                        (time.time(), kind, qid, slot, text))

    def log(self, *args):
        with self.db:
            self.event(*args)

    def notify(self, text, slot=None, command=None):
        slots = range(1, self.config["workers"] + 1) if slot is None else [slot]
        for i in slots:
            mail = self.db.execute("INSERT INTO mailbox(slot,text) VALUES(?,?)", (i, text)).lastrowid
            if command is not None:
                self.db.execute("INSERT INTO deliveries(command,mail) VALUES(?,?)", (command, mail))

    def messages(self, slot):
        return self.rows("SELECT seq,text FROM mailbox WHERE slot=? AND received=0 ORDER BY seq",
                         (slot,))

    def add(self, task):
        qid, name = task["id"], task["name"]
        with self.db:
            result = self.db.execute(
                "INSERT OR IGNORE INTO questions(id,name,category) VALUES(?,?,?)",
                (qid, name, task["category"]))
            if result.rowcount:
                msg = f"黑板更新 · 新题 {qid} {name}（未做）"
                self.event("新题", msg, qid)
                self.notify(msg)

    def assign(self, qid, slot):
        now = time.time()
        with self.db:
            result = self.db.execute("""
              UPDATE questions SET status=?, owner=?, started=?, touched=?, visits=visits+1
              WHERE id=? AND owner IS NULL AND status!=? AND held=0""",
              (OPEN, slot, now, now, qid, DONE))
            if not result.rowcount:
                raise ValueError("题目不可分配")
            self.event("领题", f"OMP {slot} 开始处理", qid, slot)

    def record(self, qid, slot, role, payload):
        return self.db.execute("INSERT INTO turns(stamp,qid,slot,role,payload) VALUES(?,?,?,?,?)",
                               (time.time(), qid, slot, role, dump(payload))).lastrowid

    def report(self, qid, slot, reply, through, work=None, *, local=False):
        with self.db:
            result = self.db.execute(
                "UPDATE questions SET difficulty=?, touched=?, held=? WHERE id=? AND owner=?",
                (reply["difficulty"], time.time(), int(reply["state"] == "blocked"), qid, slot))
            if not result.rowcount:
                raise ValueError("已失效的回报")
            self.db.execute("UPDATE mailbox SET received=1 WHERE slot=? AND seq<=?", (slot, through))
            turn = self.record(qid, slot, "local" if local else "omp", reply)
            if work is not None:
                if reply["state"] == "solved":
                    work.pop("submission", None)
                    work.update(candidate=turn, review=REVIEWING, review_reason="", slot=slot)
                    self.event("候选答案", "已保存候选答案，等待独立复核", qid, slot)
                    self.db.execute("UPDATE questions SET owner=NULL,started=NULL WHERE id=?", (qid,))
                self.save(qid, work)
            self.event("发现", reply["findings"], qid, slot)
            if reply["message"]:
                self.event("上报", reply["message"], qid, slot)
            if reply["state"] == "blocked":
                self.request_help(qid, slot, reply["message"].strip() or reply["findings"])

    def request_help(self, qid, slot, question, error=""):
        self.db.execute("INSERT INTO assistance(qid,slot,question,error) VALUES(?,?,?,?)",
                        (qid, slot, question[:4000], error))
        self.event("求助", error or question[:4000], qid, slot)

    def requests(self):
        return self.rows("SELECT * FROM assistance ORDER BY id")

    def restore_requests(self):
        # Older boards stored blocked turns, but had no explicit help queue.
        held = self.rows("""SELECT id FROM questions WHERE held=1 AND status='求解中'
                            AND id NOT IN (SELECT qid FROM assistance)""")
        with self.db:
            for row in held:
                qid = row["id"]
                last = self.rows("SELECT role,slot,payload FROM turns WHERE qid=? ORDER BY seq DESC LIMIT 1", (qid,))
                action = self.rows("SELECT kind FROM commands WHERE target=? AND done=1 "
                                   "AND kind IN ('hold','release') ORDER BY seq DESC LIMIT 1", (qid,))
                if not last or last[0]["role"] != "omp" or (action and action[0]["kind"] == "hold"):
                    continue
                reply = json.loads(last[0]["payload"])
                if reply["state"] == "blocked":
                    self.request_help(qid, last[0]["slot"], reply["message"].strip() or reply["findings"])

    def checkpoint(self, qid, reason, release):
        row = self.question(qid)
        slot = row["owner"]
        if slot is None:
            return
        with self.db:
            # A lost subprocess must never erase previously committed findings.
            if not row["difficulty"]:
                self.db.execute("UPDATE questions SET difficulty='中' WHERE id=?", (qid,))
                self.event("发现", "本轮尚无有效回报，暂估中，待复核。", qid, slot)
            self.event("交接" if release else "续做", reason, qid, slot)
            if release:
                self.db.execute("UPDATE questions SET owner=NULL,started=NULL,touched=? WHERE id=?",
                                (time.time(), qid))

    def history(self, qid, limit=8):
        return list(reversed(self.rows("""
            SELECT stamp,kind,slot,text FROM events WHERE qid=? AND kind IN ('发现','备注','上报')
            ORDER BY seq DESC LIMIT ?""", (qid, limit))))

    def last_cursor(self, qid):
        result = self.rows("SELECT payload FROM turns WHERE qid=? AND role='omp' ORDER BY seq DESC LIMIT 1",
                           (qid,))
        if not result:
            return (0, 0)
        reply = json.loads(result[0]["payload"])
        return reply["next_file"], reply["next_offset"]

    def summary(self):
        items = self.all()
        for row in items:
            row["work"] = {k: v for k, v in row["work"].items()
                           if k not in ("recent", "facts", "tried", "failed", "shared")}
            row["findings"] = [e["text"][:500] for e in self.history(row["id"], 2)]
        return items

    def archive(self, qid, slot, reply, review=None, *, on_verified=None):
        q = self.question(qid)
        if review is not None:
            if (q["owner"] is not None or q["held"] or q["work"].get("review") != REVIEWING
                    or review.get("state") != "pass" or reply != self.candidate(qid, q["work"])):
                raise ValueError("复核结果已经失效")
        elif q["owner"] != slot:
            raise ValueError("归档时任务归属已改变")
        folder = self.root / "solved"
        folder.mkdir(exist_ok=True)
        dest = folder / (safe_name(q["name"]) + " [" + qid + "]")
        stage = Path(tempfile.mkdtemp(dir=folder, prefix=".archive-"))
        try:
            lines = ["# " + q["name"], "", f"题号 {qid}　·　{q['category']}　·　难度 {reply['difficulty']}",
                     "", "## 复现环境", "", f"从黑板运行目录的 tasks/{qid}/ 开始。",
                     "题面见 task.json，原始附件在 attachments/。", "", "## 操作与观察", ""]
            for n, step in enumerate(reply["steps"], 1):
                lines.extend([f"### 第 {n} 步", "", step["action"], "",
                              "预期观察", "", step["observation"], ""])
            lines.extend(["## 结论", "", reply["findings"], "", "## 答案", "", reply["answer"],
                          "", "此处记录归档时的本地结果。平台判分以黑板最新反馈为准。", ""])
            if review:
                lines.extend(["## 独立复核", "", review["reason"], ""])
            (stage / "WP.md").write_text("\n".join(lines), encoding="utf-8")
            with (stage / "session.jsonl").open("w", encoding="utf-8") as out:
                for row in self.db.execute("SELECT * FROM turns WHERE qid=? ORDER BY seq", (qid,)):
                    entry = dict(row)
                    entry["payload"] = json.loads(entry["payload"])
                    out.write(dump(entry) + "\n")
            # A crash between rename and commit may leave an earlier, complete archive.
            if dest.exists():
                dest = dest.with_name(dest.name + "-" + str(time.time_ns()))
            stage.rename(dest)
            with self.db:
                self.db.execute("""UPDATE questions SET status=?, owner=NULL, started=NULL,
                                archive=? WHERE id=?""", (DONE, str(dest.relative_to(self.root)), qid))
                if review:
                    q["work"].update(review=PASSED, review_reason=review["reason"], near=False)
                    self.event(PASSED, review["reason"], qid, slot)
                    if on_verified:
                        on_verified(qid, q["work"], reply)
                    self.save(qid, q["work"])
                self.event("已解出", f"已归档 {dest.name}", qid, slot)
        finally:
            if stage.exists():
                shutil.rmtree(stage)

    def enqueue(self, kind, target="", text=""):
        with self.db:
            seq = self.db.execute("INSERT INTO commands(kind,target,text) VALUES(?,?,?)",
                                  (kind, target, text)).lastrowid
            if kind in ("ask", "tell"):
                self.event("发信", str(seq))
            return seq
