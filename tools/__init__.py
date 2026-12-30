"""Fixed interface for board tools. Only trusted code in this directory is imported."""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from .text import strings
from .ctf import READ_ONLY

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / ".venv/bin/python"
VIEWS = ("auto", "strings", "hex", "text", *READ_ONLY)
MIB = 1024 * 1024


def view(data, result, mode="auto"):
    if mode in READ_ONLY:
        return ""  # Filled asynchronously by the controller.
    if mode == "strings":
        return strings(data)
    if mode == "hex":
        return data[:512].hex(" ")
    if mode == "text":
        return data.decode("utf-8", errors="replace")
    return result


def run(path, timeout=45, stop=None, *, tool="auto"):
    if tool != "auto" and tool not in READ_ONLY:
        raise ValueError("不支持的工具")
    ext = path.suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,12}", ext):
        ext = ".bin"
    with tempfile.TemporaryDirectory(prefix="ctf-tools-") as tmp:
        root = Path(tmp)
        source = root / ("input" + ext)
        shutil.copyfile(path, source)
        (root / "out").mkdir()
        env = dict(HOME=tmp, TMPDIR=tmp, PATH="/usr/bin:/bin", LANG="C.UTF-8",
                   OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", HF_HUB_OFFLINE="1")
        args = [str(PYTHON) if PYTHON.exists() else sys.executable, "-I", "-B",
                str(ROOT / "worker.py"), source.name]
        if tool != "auto":
            from .ctf.install import runtime
            args.extend([tool, str(runtime())])
        with subprocess.Popen(args, cwd=root, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
            try:
                end = time.monotonic() + timeout
                while proc.poll() is None:
                    if stop and stop.is_set():
                        raise InterruptedError
                    if time.monotonic() > end:
                        raise TimeoutError
                    try:
                        proc.wait(timeout=.15)
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        if proc.returncode:
            raise ValueError("preprocessor rejected input")
        report = root / "report.json"
        if report.is_symlink() or not report.is_file() or report.stat().st_size > 65536:
            raise ValueError("invalid report")
        kind, result = json.loads(report.read_text())
        if not isinstance(kind, str) or not isinstance(result, str):
            raise ValueError("invalid report")
        out = root / "out"
        files = {}
        size = 0
        if out.is_dir() and not out.is_symlink():
            for f in sorted(out.iterdir()):
                if (not re.fullmatch(r"(?:member-\d\d(?:\.[a-z0-9]+)?|frame-\d\d\.jpg|waveform\.png)", f.name)
                        or f.is_symlink() or not f.is_file() or f.stat().st_nlink != 1):
                    raise ValueError("invalid output")
                size += f.stat().st_size
                if size > 12*MIB or len(files) >= 10:
                    raise ValueError("too large")
                files[f.name] = f.read_bytes()
        return kind[:100], result[:4000], files


def prepare(folder, task, stop=None):
    """Keep originals in order. Only process one generation of derived files."""
    original = list(task["files"])
    end = time.monotonic() + 90
    budget = 24 * MIB
    for index, item in enumerate(original, 1):
        if stop and stop.is_set():
            raise InterruptedError
        if time.monotonic() >= end or index > 16 or item["size"] > 64*MIB:
            item["type"] = "超过预处理限额"
            continue
        path = folder / item["name"]
        try:
            kind, result, files = run(path, min(45, end-time.monotonic()), stop)
        except InterruptedError:
            raise
        except (TimeoutError, OSError, ValueError, subprocess.SubprocessError) as exc:
            item["type"] = "预处理超时" if isinstance(exc, TimeoutError) else "无法解析或受限"
            continue
        item.update(type=kind, summary=result[:240])
        if result:
            (folder.parent / f"analysis-{index}.txt").write_text(result, encoding="utf8")
        for name, data in files.items():
            if len(data) > budget or len(task["files"]) >= 48:
                break
            dest = folder / f"tool-{index:02}-{name}"
            with dest.open("xb") as f:
                f.write(data)
            budget -= len(data)
            task["files"].append(dict(name=dest.name, size=len(data), source=index, type="派生附件"))
