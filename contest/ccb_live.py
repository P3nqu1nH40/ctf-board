"""Read only the visible contest scoreboard, without browser credentials."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

from ctfboard.transport import FeedError

PAGE = "https://ccb.xctf.org.cn/saas/contest/web/contest/flag/YOUR_CONTEST_ID/ContestPage"
NAME = "长城杯 · 初赛"
SHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"


def snapshot(root):
    script = Path(__file__).with_suffix(".ps1").read_text(encoding="utf8")
    argv = [SHELL, "-NoProfile", "-NonInteractive", "-EncodedCommand",
            base64.b64encode(script.encode("utf-16le")).decode("ascii")]
    p = subprocess.run(argv, cwd="/mnt/c", capture_output=True, timeout=16)
    if p.returncode:
        raise FeedError("请在 Edge 的独立窗口保持长城杯赛题页可见，并切到全部题目")
    lines = json.loads(p.stdout.decode("utf-8-sig"))
    start = lines.index("场景管理")
    total = next((m for s in lines[:start] if (m := re.fullmatch(r"\((\d+)/(\d+)\)", s))), None)
    if not total:
        raise FeedError("未找到长城杯队伍进度，请在赛题页选择全部")
    rows = {}
    for i in range(start + 3, len(lines)-1):
        stat = re.fullmatch(r"解题数[：:]\s*(\d+)", lines[i+1])
        if not stat or not re.fullmatch(r"\d+(?:\.\d+)?PT", lines[i]):
            continue
        name, cat = lines[i-2:i]
        qid = "CCB-" + hashlib.sha256((cat + "\0" + name).encode()).hexdigest()[:10]
        rows[qid] = dict(id=qid, name=name, category=cat, score=lines[i], solves=int(stat[1]),
                         description="长城杯初赛 · 赛题目录。完整题面请在比赛页查看。")
    if len(rows) != int(total[2]) or not rows:
        raise FeedError("比赛页题目不完整，请在长城杯赛题页选择全部并取消筛选。已保留上次同步。")
    status = dict(name=NAME, team=int(total[1]), total=int(total[2]), updated=time.time(),
                  questions=rows, url=PAGE)
    out = Path(root) / "contest.json"
    temp = out.with_suffix(".tmp")
    temp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf8")
    os.replace(temp, out)
    return list(rows.values())
