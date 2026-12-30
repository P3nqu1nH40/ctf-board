"""A private Edge profile per batch. Never attach to a user's desktop or execute supplied code."""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from tools import PYTHON, MIB

ROOT = Path(__file__).resolve().parent
WINDOWS_EDGE = Path("/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
MAX_UPLOAD = 5*MIB
SECRET = re.compile(r"(?i)(?:\bsk-[\w-]{8,}|\bBearer\s+\S+|(?:authorization|cookie|set-cookie|password|passwd|api[_-]?key|access[_-]?token|token|secret|#key|x-board-key|sessionid)[\"']?\s*[:=]\s*[^\r\n]+|https?://[^/\s:@]+:[^/\s]+@)")
HIDDEN = "【已遮挡】"


def clean(value):
    value = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "", str(value))
    return SECRET.sub(HIDDEN, value).strip()


def safe_env():
    return {k:os.environ[k] for k in ("PATH","HOME","LANG","WSL_INTEROP","WSL_DISTRO_NAME","WSLENV","TMPDIR") if k in os.environ}


@contextmanager
def edge():
    exe = os.getenv("CTF_EDGE") or shutil.which("microsoft-edge") or str(WINDOWS_EDGE)
    windows = exe.lower().endswith(".exe")
    base = None
    if windows:
        base = os.getenv("CTF_EDGE_TEMP")
        if not base:
            win_tmp = subprocess.check_output(
                ["/mnt/c/Windows/System32/cmd.exe","/d","/c","echo %TEMP%"],
                cwd="/mnt/c",timeout=5).decode(errors="replace").strip()
            base = subprocess.check_output(["wslpath","-u",win_tmp],text=True,timeout=4).strip()
    with tempfile.TemporaryDirectory(prefix="ctf-edge-",dir=base,ignore_cleanup_errors=True) as profile:
        userdir = subprocess.check_output(["wslpath","-w",profile],text=True).strip() if windows else profile
        args = [exe, "--headless=new", "--no-first-run","--disable-gpu","--disable-extensions",
                "--disable-background-networking","--disable-sync","--no-default-browser-check",
                "--user-data-dir="+userdir, "--remote-debugging-port=0","about:blank"]
        proc = subprocess.Popen(args,env=safe_env(),stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            dev = Path(profile)/"DevToolsActivePort"
            for _ in range(160):
                if dev.is_file() and dev.stat().st_size>15:
                    port, path = dev.read_text().splitlines()[:2]
                    yield "ws://127.0.0.1:"+port+path
                    return
                if proc.poll() is not None:
                    break
                time.sleep(.1)
            raise RuntimeError("Edge 启动失败")
        finally:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def pixels(root, n):
    subprocess.run([str(PYTHON) if PYTHON.is_file() else sys.executable,"-I","-B",
                    str(ROOT/"pixels.py"),*[str(i)+".png" for i in range(n)]],
                   timeout=18,cwd=root,env=safe_env(),check=True,stderr=subprocess.DEVNULL)
    images = []
    for i in range(n):
        file = root / f"{i}.clean"
        images.append(file.read_bytes() if file.is_file() and file.stat().st_size <= 10*MIB else None)
    return images


def normalize(data, opts):
    if not 0<len(data)<=10*MIB or not isinstance(opts,dict) or set(opts)-{"crop","highlight","masks"}:
        raise ValueError("图片或标注格式错误")
    if not isinstance(opts.get("masks",[]),list) or len(opts.get("masks",[]))>30:
        raise ValueError("遮挡框过多")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root/"0.png").write_bytes(data)
        (root/"0.json").write_text(json.dumps(opts))
        result = pixels(root,1)[0]
        if not result:
            raise ValueError("图片无效、纯色、尺寸过大或标注越界")
        return result


# These are the only snippets a capture can execute. Input is passed via stdin.
READ = """import sys
data = sys.stdin.buffer.read()
print(f'{len(data)} bytes')
print(data[:160].decode('utf-8', errors='replace'))"""
HEX = """import sys
data = sys.stdin.buffer.read().decode('ascii').strip()
print(bytes.fromhex(data).decode('utf-8'))"""
BASE64 = """import base64, sys
data = sys.stdin.buffer.read().strip()
print(base64.b64decode(data, validate=True).decode('utf-8'))"""


def trace(data, filename, mode="read"):
    code = {"read":READ,"hex":HEX,"base64":BASE64}[mode]
    proc = subprocess.run([sys.executable,"-I","-B","-c",code],input=data,capture_output=True,
                          timeout=4,env=safe_env())
    if proc.returncode:
        raise ValueError("附件读取失败")
    text = clean(proc.stdout.decode("utf8",errors="replace"))[:600]
    if not text:
        raise ValueError("无可用输出")
    return dict(code=code, filename=clean(filename), output=text, exit_code=proc.returncode,
                time=time.time(), mode=mode)


def render_batch(records):
    if not 1 <= len(records) <= 5:
        raise ValueError("每批最多 5 张")
    with tempfile.TemporaryDirectory(prefix="ctf-records-") as tmp:
        d = Path(tmp)
        rows = []
        for r in records:
            terminal = bool(r.get("trace"))
            if terminal:
                t = r["trace"]
                if t["mode"] in ("python","gdb"):
                    code=t["code"]
                    body=(code if len(code)<=720 else code[:705]+"\n[代码已截断]")+"\n\n"+t["output"]
                    if len(body)>1600:
                        body=body[:1580]+"\n[输出已截断]"
                else:
                    body = "python -I -B -c \""+t["code"]+"\"\n\n"+t["output"]
            else:
                body = r["body"]
            rows.append(dict(title=clean(r["title"])[:120],stage=r["stage"],qid=r["qid"],
                             time=datetime.fromtimestamp(r["stamp"]).strftime("%Y-%m-%d  %H:%M:%S"),
                             source=clean(r["source"])[:180],terminal=terminal,picture=r.get("picture"),
                             text=clean(body)[:1600],highlight=r["stage"] in ("关键发现","获取 Flag","解题结果")))
        (d/"records.json").write_text(json.dumps(rows))
        with edge() as ws:
            p = subprocess.run(["node",str(ROOT/"render.mjs"),ws],cwd=d,env=safe_env(),
                               stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=38)
            if p.returncode and not list(d.glob("*.png")):
                raise RuntimeError("Puppeteer 截图失败")
        return pixels(d,len(records))
