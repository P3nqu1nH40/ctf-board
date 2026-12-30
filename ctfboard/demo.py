"""Tiny deterministic rehearsal with the same scheduler, storage and importer."""
import asyncio
import json
import tempfile
from pathlib import Path

from .feed import sync


def setup():
    base = Path("runtime")
    base.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=base, prefix="demo-")).resolve()
    src = root / "input"
    src.mkdir()
    (src / "colors.txt").write_text("red\nblue\ngreen\namber\nviolet\ncyan\nwhite\n", encoding="utf-8")
    return dict(state=str(root), manifest=str(src / "tasks.json"), categories=["puzzle"],
                workers=5, preprocess=False, stall_rounds=100, poll_seconds=1, slice_seconds=2, master_timeout=3,
                turn_interval=0.15, turn_timeout=2)


class Demo:
    def __init__(self):
        self.polls = 0

    def source(self, c, known, emit, stop):
        self.polls += 1
        rows = [dict(id=str(i), name=f"第 {i} 行的颜色", category="puzzle",
                     description=f"文件第 {i} 行的英文颜色是什么？从 1 开始计数。",
                     attachments=["colors.txt"]) for i in range(1, 7 + int(self.polls > 1))]
        Path(c["manifest"]).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        sync(c, known, emit, stop)

    async def plan(self, context):
        await asyncio.sleep(0.01)
        return dict(order=context["schedulable"], reply="演示主控已巡检，优先分配未做题。", guidance=[])

    async def verify(self, task, candidate):
        value = task["preview"]["text"].splitlines()[int(task["id"]) - 1]
        return dict(state="pass" if value == candidate else "fail", reason="逐行核对演练文件")

    async def solve(self, context):
        await asyncio.sleep(0.07)
        task = context["assigned"]
        n = int(task["id"])
        row = next(r for r in context["board"] if r["id"] == task["id"])
        ready = (n > 5 or row["visits"] > 1 or context["elapsed_seconds"] >= 3)
        color = task["preview"]["text"].splitlines()[n - 1]
        return dict(state="solved" if ready else "progress",
                    difficulty="低" if ready else "中", message="",
                    findings=f"第 {n} 行读到 {color}。" if ready else "附件是逐行排列的颜色表，正在核对行号。",
                    answer=color if ready else "", next_file=0, next_offset=0,
                    steps=[dict(action=f"在题目目录执行 `sed -n '{n}p' attachments/01-colors.txt`，"
                                       "参数 -n 关闭自动打印，p 只显示指定行。",
                                observation=f"终端输出一行 {color}，与题面给出的行号对应。")] if ready else [])
