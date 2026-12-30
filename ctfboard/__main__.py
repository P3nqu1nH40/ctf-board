import argparse
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import signal
import sys
import time

from .agents import Agents
from .board import Board, exclusive
from .controller import Controller
from .demo import Demo, setup
from .feed import sync
from .transport import Client
from .view import line, render, show


def configure_contest(cfg):
    from contest.config import API, CONTEST_ID
    if not isinstance(CONTEST_ID, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", CONTEST_ID):
        raise ValueError("contest/config.py 的 CONTEST_ID 应由小写字母、数字、短横线或下划线组成")
    if not isinstance(API, dict) or not all(isinstance(API.get(k, ""), str)
            for k in ("base_url", "list_path", "detail_path", "submit_path", "auth_header", "auth_prefix")):
        raise ValueError("请检查 contest/config.py 的 API 字典和路径类型")
    api = cfg["api"] = deepcopy(API)
    api["contest_id"] = CONTEST_ID
    if CONTEST_ID != "ccb":
        cfg["state"] = f"runtime/contests/{CONTEST_ID}"
        cfg["manifest"] = f"inbox/{CONTEST_ID}/tasks.json"
    if type(api.get("auto_submit", False)) is not bool:
        raise ValueError("auto_submit 必须为布尔值")
    if api.get("auto_submit") and not (api.get("list_path") and api.get("submit_path")):
        raise ValueError("启用自动交题需要同时配置 list_path 和 submit_path")
    if api.get("list_path"):
        if not api.get("base_url") or not isinstance(api.get("fields"), dict):
            raise ValueError("远程拉题需要配置 base_url 和 fields")
        client = Client(api)
        for key in ("list_path", "detail_path", "submit_path"):
            if api.get(key):
                client.resolve(api[key])


def configuration(path):
    file = Path(path).resolve()
    cfg = json.loads(file.read_text(encoding="utf-8"))
    if cfg.get("contest") is True:
        configure_contest(cfg)
    if type(cfg["workers"]) is not int or not 1 <= cfg["workers"] <= 5:
        raise ValueError("workers 必须为 1 到 5")
    for key in ("poll_seconds", "slice_seconds", "turn_timeout", "master_timeout", "turn_interval"):
        if type(cfg[key]) is not int or cfg[key] <= 0:
            raise ValueError(f"{key} 必须为正整数")
    for key, minimum in (("stall_rounds", 2), ("closing_seconds", 0)):
        if key in cfg and (type(cfg[key]) is not int or cfg[key] < minimum):
            raise ValueError(f"{key} 必须为至少 {minimum} 的整数")
    if type(cfg.get("omp_execution", False)) is not bool:
        raise ValueError("omp_execution 必须为布尔值")
    if type(cfg.get("preprocess", True)) is not bool:
        raise ValueError("preprocess 必须为布尔值")
    master = cfg.get("master", "codex")
    if master not in ("codex", "opencode"):
        raise ValueError("不支持的主控")
    if master == "opencode":
        cfg.setdefault("opencode", "opencode")
    for role in (master, "omp"):
        models = cfg.get(role + "_models", [])
        default = cfg.get(role + "_model")
        if not isinstance(models, list) or not all(
                isinstance(m, str) and 0 < len(m) <= 160 and m == m.strip() and m.isprintable()
                and not m.startswith(("-", "sk-")) and m != "@default"
                for m in [*models, *([default] if default is not None and default != "" else [])]):
            raise ValueError(f"请检查 {role}_model 和 {role}_models 中的模型名")
    for key in ("state", "manifest", "omp", master):
        if key in ("manifest", "state") or "/" in cfg[key]:
            cfg[key] = str((file.parent / cfg[key]).resolve())
    if cfg.get("api", {}).get("adapter") in ("ccb_visible", "ccb"):
        cfg["api"]["board_root"] = cfg["state"]
    if not isinstance(cfg["categories"], list) or not all(isinstance(x, str) for x in cfg["categories"]):
        raise ValueError("需要填写 categories 数组")
    return cfg


def args():
    p = argparse.ArgumentParser(prog="python3 -m ctfboard", description="CTF Board · 本地赛场黑板")
    p.add_argument("-c", "--config", default="ccb.json")
    sub = p.add_subparsers(dest="command", required=True)
    for name, help_ in (("demo", "离线演练，不调用任何模型"), ("doctor", "检查路径和配置"),
                        ("run", "启动主控"), ("pull", "单次导入，不调用模型"),
                        ("sync", "通知运行中的主控立即拉取"), ("status", "查看黑板"),
                        ("pause", "暂停求解，继续查新"), ("resume", "继续求解"),
                        ("stop", "停止主控并释放任务")):
        sub.add_parser(name, help=help_)
    web = sub.add_parser("web", help="启动主控与浏览器控制台")
    web.add_argument("--port", type=int, default=8765, help="本机端口，0 表示自动选择")
    web.add_argument("--demo", action="store_true", help="交互演练，不调用真实模型")
    sub.add_parser("ask", help="给主控留言").add_argument("text")
    msg = sub.add_parser("tell", help="给 OMP 留言")
    msg.add_argument("target", help="槽位号或 all")
    msg.add_argument("text")
    for key, desc in (("hold", "暂停指定题目"), ("release", "解除单题挂起"),
                      ("note", "为题目追加提示"), ("show", "查看单题完整历史"),
                      ("reopen", "重开已解题，保留旧归档")):
        item = sub.add_parser(key, help=desc)
        item.add_argument("target", help="题号")
        if key == "note":
            item.add_argument("text")
    logs = sub.add_parser("events", help="查看主控回复和活动")
    logs.add_argument("-n", type=int, default=30)
    return p.parse_args()


def doctor(c):
    agents = Agents(c)
    for binary in (agents.master, "omp"):
        print(binary, agents.binary(binary))
    print("本地清单", c["manifest"], "已就绪" if Path(c["manifest"]).exists() else "等待文件")
    api = c.get("api", {})
    if c.get("contest") is True:
        print("比赛接口", "contest/", api["contest_id"], "数据目录", c["state"])
    print("远程拉题", "已开启" if api.get("list_path") else "已关闭")
    print("自动交题", "已开启，限本场远程题目复核通过后" if c.get("contest") is True
          and api.get("auto_submit") else "已关闭")
    print("CTF_TOKEN", "已设置" if os.getenv("CTF_TOKEN") else "未设置")
    if c.get("contest") is True and api.get("auto_submit") and api.get("auth_header") and not os.getenv("CTF_TOKEN"):
        print("缺少平台授权，本次运行不会自动交题。")
    print("并发上限", c["workers"], "巡检间隔", c["poll_seconds"], "秒，时间片", c["slice_seconds"], "秒")
    from tools import ROOT, PYTHON, VIEWS
    print("工具目录", ROOT, "预处理", "启用" if c.get("preprocess", True) else "关闭")
    print("工具解释器", PYTHON if PYTHON.exists() else sys.executable)
    print("附件视图", ", ".join(VIEWS))
    if c.get("omp_execution"):
        from tools.ctf.execution import targets
        print("OMP 离线工具 Python、GDB，调试目标", ", ".join(targets()))
    print("CTF 工具箱", ROOT / "ctf/ctf", "自检命令 ./tools/ctf/ctf doctor")
    print("本地语音模型", "就绪" if (ROOT / "models/whisper-tiny/model.bin").is_file() else "未安装")
    print("检查未发起登录或模型请求。")


async def run(b, demo, port=None):
    if demo and port is not None:
        from .rehearsal import Rehearsal
        agents = Rehearsal(b)
    else:
        agents = Demo() if demo else Agents(b.config)
    if not demo:
        agents.check()
        if not b.config.get("api", {}).get("list_path"):
            print("远程接口尚未配置，当前仅监视", b.config["manifest"], flush=True)
    ctl = Controller(b, agents, source=agents.source if demo else sync)
    ctl.wp.disabled = demo
    if ctl.submissions.enabled:
        print("本场已开启自动交题，仅提交已复核的远程题目。", flush=True)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, setattr, ctl, "stopping", True)
    seq = b.rows("SELECT COALESCE(MAX(seq),0) AS n FROM events")[0]["n"]
    refresh = 0
    print("黑板", b.root / "board.html", flush=True)
    b.log("主控", "离线演练 · 模拟模型" if demo else "主控已启动")
    def update():
        nonlocal seq, refresh
        latest = b.rows("SELECT * FROM events WHERE seq>? ORDER BY seq", (seq,))
        if latest or time.monotonic() >= refresh:
            for e in latest:
                if e["kind"] != "发信":
                    print(line(e), flush=True)
                seq = e["seq"]
            state = "已停止" if ctl.stopping else (
                "暂停求解" if ctl.paused else "离线演练" if demo else "主控运行中")
            render(b, state)
            refresh = time.monotonic() + 15
    if port is not None:
        from .web import Server
        async with Server(ctl, port, demo) as server:
            print("浏览器控制台（仅本机，请勿分享链接）", server.url, flush=True)
            await ctl.run(update, initialize=agents.seed if demo else None)
    else:
        await ctl.run(update, until_idle=demo)
    if demo and port is None:
        show(b)


def main():
    os.umask(0o077)
    a = args()
    cmd = a.command
    demo = cmd == "demo" or (cmd == "web" and a.demo)
    if cmd == "web" and not 0 <= a.port <= 65535:
        raise ValueError("端口应在 0 至 65535 之间")
    c = setup() if demo else configuration(a.config)
    if cmd == "doctor":
        doctor(c)
        return 0
    b = Board(c)
    try:
        if cmd in ("run", "demo", "web"):
            with exclusive(b.root):
                asyncio.run(run(b, demo, a.port if cmd == "web" else None))
        elif cmd == "pull":
            failed = []
            def emit(kind, data):
                if kind == "task":
                    b.add(data)
                else:
                    b.log("拉取错误", data)
                    print(data, file=sys.stderr)
                    failed.append(data)
            with exclusive(b.root):
                if not Path(c["manifest"]).is_file() and not c.get("api", {}).get("list_path"):
                    print("暂无题源。请放入本地清单或配置",
                          "contest/config.py 的 list_path" if c.get("contest") else "api.list_path")
                sync(c, {q["id"] for q in b.all()}, emit)
                render(b, "单次导入")
                show(b)
                print("黑板", b.root / "board.html")
                return int(bool(failed))
        elif cmd == "status":
            show(b)
            print("黑板", b.root / "board.html")
        elif cmd in ("events", "show"):
            if cmd == "events":
                events = b.rows("SELECT * FROM events ORDER BY seq DESC LIMIT ?", (a.n,))[::-1]
            else:
                print(json.dumps(b.question(a.target), ensure_ascii=False, indent=2))
                events = b.rows("SELECT * FROM events WHERE qid=? ORDER BY seq", (a.target,))
            for e in events:
                print(line(e))
        else:
            target, text = getattr(a, "target", ""), getattr(a, "text", "")
            if cmd == "tell" and target not in ["all", *map(str, range(1, c["workers"] + 1))]:
                raise ValueError("请填写槽位号或 all")
            if cmd in ("note", "hold", "release", "reopen"):
                b.question(target)
            if len(text) > 4000:
                raise ValueError("消息超过 4000 字符")
            n = b.enqueue(cmd, target, text)
            print(f"命令 #{n} 已排队，主控运行时处理。可用 events 查看回复。")
    finally:
        b.db.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as exc:
        print("启动或配置错误", exc, file=sys.stderr)
        sys.exit(2)
