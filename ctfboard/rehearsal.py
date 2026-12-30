"""Long-lived interactive practice mode using small, deterministic offline puzzles."""
import asyncio
import json
import time
from pathlib import Path

from .controller import Job
from .feed import sync

# title, category, prompt, first observation, answer, verification, difficulty
PUZZLES = [
    ("像素迷阵", "Misc", "按行读取 3×3 网格 101 / 010 / 101，亮点共有几个？",
     "提取出 3 × 3 网格，正在核对亮点坐标。", "5", "逐行统计 1 的数量，再求和。2 + 1 + 2 = 5。", "中"),
    ("午夜列车", "Data", "列车在 23:48 出发，次日 00:17 到站，耗时几分钟？",
     "到站时间跨越午夜，已将两列时间换算成分钟。", "29", "从 23:48 到午夜为 12 分钟，加上 17 分钟。", "低"),
    ("灯塔信号", "Logic", "灯 A 每 6 秒闪一次，灯 B 每 8 秒闪一次。同时闪后几秒首次重合？",
     "两组信号周期分别为 6 秒和 8 秒。", "24", "写出 6、12、18、24 和 8、16、24，首个相同数为 24。", "中"),
    ("消失的书页", "Puzzle", "页码依次为 2、3、5、8、13、空白，每项为前两项之和。补全页码。",
     "已确认页码的相邻两项相加得到下一项。", "21", "按题意把最后两项相加，8 + 13 = 21。", "低"),
    ("星图校准", "Logic", "从 (0, 0) 向东 4 格，向北 3 格，再向西 1 格。终点坐标是什么？",
     "已定位起点，正在核对东西方向的位移。", "(3, 3)", "向东为 x 正方向，向北为 y 正方向，得到 (4−1, 3)。", "中"),
    ("遗落的车票", "Data", "车票共 8 张，每两张一组，一共有几组？",
     "每组两张。", "4", "将 8 张两两配对，共有 4 组。", "低"),
    ("纸上航线", "Puzzle", "在 5×5 网格中，从左上走到右下，每次向右或向下一格，走多少步？",
     "每次只能移动一格。", "8", "每个方向各移动 4 次，合计 8 步。", "中"),
    ("无声的节拍", "Misc", "找出 A B C A B C A 之后的下一个字母，按三拍循环。",
     "三个字母构成一个周期。", "B", "将序列按三拍分组，A 后面是 B。", "低"),
    ("初次见面", "Warmup", "取单词 BOARD 的第三个字母。",
     "按从左到右的顺序读取。", "A", "从 1 开始数 B、O、A，第三个字母是 A。", "低"),
    ("档案室 07", "Data", "三个文件分别有 3、7、2 行。总行数是多少？",
     "三份文档分别为 3、7、2 行。", "12", "将三份文档行数相加，3 + 7 + 2 = 12。", "低"),
    ("北极星", "Logic", "面向正北，向右转两次直角，最终面向哪里？",
     "两次直角旋转合计 180 度。", "南", "第一次转向东，第二次转向南。", "低"),
    ("钟楼来信", "Puzzle", "在 12 小时制下，从 10 点经过 5 小时是几点？",
     "时针经过了 12 点。", "3", "10 + 5 = 15，减去一圈的 12 小时得 3。", "低"),
]


def report(qid, solved=False, message=""):
    _, _, _, clue, answer, action, level = PUZZLES[int(qid) - 101]
    return dict(state="solved" if solved else "progress", difficulty=level,
                findings=action if solved else clue, message=message,
                answer=answer if solved else "", steps=[dict(action=action,
                    observation=f"答案为 {answer}。")] if solved else [], next_file=0, next_offset=0)


class Rehearsal:
    def __init__(self, b):
        self.b = b
        self.polls = 0
        b.config.update(poll_seconds=300, slice_seconds=600, master_timeout=15,
                        turn_interval=14, turn_timeout=30, stall_rounds=100,
                        categories=sorted({r[1].lower() for r in PUZZLES}))

    def source(self, c, known, emit, stop):
        self.polls += 1
        rows = [dict(id=str(i), name=data[0], category=data[1], description=data[2])
                for i, data in enumerate(PUZZLES[:11 + int(self.polls > 2)], 101)]
        Path(c["manifest"]).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        sync(c, known, emit, stop)

    def seed(self, ctl):
        b = self.b
        self.source(b.config, set(), lambda _, task: b.add(task), None)
        for slot, qid in enumerate(("109", "110", "111"), 1):
            b.assign(qid, slot)
            with b.db:
                b.record(qid, slot, "controller", dict(assigned=qid, demo=True))
            response = report(qid, True)
            b.report(qid, slot, response, 0)
            b.archive(qid, slot, response)
        for slot, elapsed in enumerate((242, 427, 97, 329, 161), 1):
            qid = str(100 + slot)
            b.assign(qid, slot)
            with b.db:
                b.db.execute("UPDATE questions SET started=? WHERE id=?", (time.time()-elapsed, qid))
                b.record(qid, slot, "controller", dict(assigned=qid, demo=True))
            b.report(qid, slot, report(qid), b.messages(slot)[-1]["seq"])
            start = ctl.clock() - elapsed
            ctl.jobs[slot] = Job(qid, start, start)
        b.log("主控", "演练题包已载入。3 道题已归档，5 个 OMP 正在求解，其余题目排队等待。")
        b.log("上报", "两组信号的周期已确定，正在找第一次重合的时间。", "103", 3)

    async def plan(self, context):
        await asyncio.sleep(0.55)
        rows = context["board"]
        active = context["active"]
        wait = sum(q["status"] == "未做" for q in rows)
        done = sum(q["status"] == "已解出" for q in rows)
        if context["user_questions"]:
            reply = f"演练状态：共 {len(rows)} 题，已解出 {done} 题，{wait} 题未做。"
            if context["paused"]:
                reply += "当前已暂停求解。"
            elif active:
                reply += "\n" + "\n".join(f"OMP-{j['slot']:02d}  正在处理 #{j['id']}" for j in active)
            reply += "\n演练使用固定回复。可用 /pause、/resume 或 /sync 直接控制调度。"
        elif "启动" in context["reasons"]:
            reply = "我会每 5 分钟检查新题。你也可以点击「立即查新」，模拟比赛中途放题。"
        else:
            reply = f"黑板已更新。当前 {len(active)} 题正在处理，{wait} 题未做，{done} 题已解出。"
        return dict(order=sorted(context["schedulable"]), reply=reply, guidance=[])

    async def verify(self, task, candidate):
        puzzle = PUZZLES[int(task["id"]) - 101]
        return dict(state="pass" if puzzle[4] == candidate else "fail", reason=puzzle[5])

    async def solve(self, context):
        await asyncio.sleep(2)
        qid = context["assigned"]["id"]
        done = context["elapsed_seconds"] >= 490 + 10 * context["slot"]
        user_message = any(not s.startswith("黑板更新") for s in context["messages"])
        return report(qid, done, "已收到留言。演练将按预设步骤继续。" if user_message else "")
