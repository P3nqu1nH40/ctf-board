"""Static, local-only dashboard with escaped content. No listener or external assets."""
import os
from datetime import datetime
from html import escape
from pathlib import Path
from string import Template

from .board import DONE, NEW, OPEN
from .controller import eligible


def stamp(ts):
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def plain(s):
    return "".join(ch if ch.isprintable() else " " for ch in str(s))


def line(e):
    return (f"{stamp(e['stamp'])}  {e['kind']}  " +
            (f"[{e['qid']}] " if e["qid"] else "") + plain(e["text"]))


def show(b):
    for q in b.all():
        owner = "OMP " + str(q["owner"]) if q["owner"] else "—"
        if q["held"]:
            owner = "挂起"
        elif q["work"].get("review") == "等待复核":
            owner = "等待复核"
        elif q["status"] != DONE and not eligible(b.config, q):
            owner = "仅展示"
        print(plain(f"{q['id']:<10} {q['status']:<4} {owner:<8} {q['difficulty'] or '·'}"
                    f"   {q['name']}  {q['archive'] or ''}"))
        for f in b.history(q["id"], 1):
            print("    " + plain(f["text"])[:180])


def render(b, state):
    tasks = b.all()
    events = b.rows("SELECT * FROM events ORDER BY seq DESC LIMIT 40")
    slots, rows, counts = [], [], []
    esc = escape
    for i in range(1, b.config["workers"] + 1):
        active = next((q for q in tasks if q["owner"] == i), None)
        mark = "busy" if active else ""
        name = esc(active["name"]) if active else "空闲"
        sub = "开始于 " + stamp(active["started"]) if active else "等待分配"
        slots.append(f'<div class="slot {mark}"><small>OMP 0{i}</small><b>{name}</b><small>{sub}</small></div>')
    for status in (NEW, OPEN, DONE):
        count = sum(q["status"] == status for q in tasks)
        counts.append(f'<button data-filter="{status}">{status} <strong>{count}</strong></button>')
    for q in tasks:
        qid, status = q["id"], q["status"]
        history = b.history(qid, 60)
        findings = "".join(f"<li><small>{stamp(f['stamp'])} · {f['kind']}</small>"
                           f"<p>{esc(f['text'])}</p></li>" for f in history)
        owner = f"OMP 0{q['owner']}" if q["owner"] else "待接手" if status == OPEN else "—"
        if q["held"]:
            owner = "已挂起"
        elif q["work"].get("review") == "等待复核":
            owner = "等待复核"
        elif status != DONE and not eligible(b.config, q):
            owner = "仅展示"
        if status == DONE:
            owner = esc(q["work"].get("review", "历史归档"))
        label = {NEW: "new", OPEN: "open", DONE: "done"}[status]
        archive = esc(q["archive"] or "")
        result = f"<p>归档 · {archive}/WP.md　·　session.jsonl</p>" if archive else ""
        rows.append(f"""<details id="q-{qid}" data-status="{status}">
          <summary><span class="pill {label}">{status}</span>
          <span><b>{esc(q['name'])}</b><small>#{qid}　·　{esc(q['category'])}</small></span>
          <span>{owner}</span><span>难度 {q['difficulty'] or '—'}</span></summary>
          <div class="inside"><small>已领取 {q['visits']} 次 · tasks/{qid}/task.json</small>
          {result}<ol>{findings or '<li>暂无发现</li>'}</ol></div></details>""")
    stream = "".join(f'<li><small>{stamp(e["stamp"])}　{esc(e["kind"])}</small>'
                     f'<p>{esc(e["qid"] or "")} {esc(e["text"])}</p></li>' for e in events)
    template = Path(__file__).with_name("board.html").read_text(encoding="utf-8")
    data = dict(master="OpenCode" if b.config.get("master") == "opencode" else "Codex",
                state=esc(state), updated=datetime.now().strftime("%m-%d %H:%M:%S"),
                slots="".join(slots), counts="".join(counts), total=len(tasks),
                rows="".join(rows) or "<p>等待题目发布</p>", stream=stream)
    content = Template(template.replace("主控 × OMP", "$master × OMP")).substitute(data)
    tmp = b.root / ".board.tmp"
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, b.root / "board.html")
