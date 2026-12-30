"""Bounded Python jobs and source-level GDB sessions on registered, trusted targets."""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from tools.capture import clean
from .install import ROOT, runtime

EXECUTION = ("python", "gdb", "http")
HTTP_METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD")
URL_RE = re.compile(r"https?://[^\s`'\"<>()\[\]{}]+")
DEBUG = ROOT / "debug"
LIMIT = 4 * 1024 * 1024
MAX_CODE = 8192
# No PID, remote address, expression or arbitrary GDB command is accepted.
IDENT = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,47}\Z")


def targets():
    table = json.loads((DEBUG / "targets.json").read_text(encoding="utf8"))
    for name, row in table.items():
        if (not IDENT.fullmatch(name) or not re.fullmatch(r"[A-Za-z0-9_-]+\.(?:c|cpp)", row["source"])
                or not row["points"] or not all(IDENT.fullmatch(x) for x in row["points"])):
            raise ValueError("调试目标配置无效")
    return table


def debug_spec(spec):
    parts = spec.strip().split(":")
    target = parts[0]
    row = targets().get(target)
    if not row or len(parts) > 3:
        raise ValueError("请选择已登记的本地调试程序")
    point = parts[1] if len(parts) > 1 else row["points"][0]
    steps = parts[2] if len(parts) > 2 else "0"
    if point not in row["points"] or not re.fullmatch("[0-3]", steps):
        raise ValueError("断点或单步数无效")
    return row["source"], point, int(steps)


def http_spec(spec):
    try:
        data = json.loads(spec)
    except (ValueError, TypeError):
        raise ValueError("http 参数应为 JSON 对象") from None
    if not isinstance(data, dict) or not set(data) <= {"url", "method", "headers", "body"}:
        raise ValueError("http 仅支持 url、method、headers、body 字段")
    url = data.get("url")
    method = str(data.get("method", "GET")).upper()
    headers = data.get("headers") or {}
    body = data.get("body", "")
    if not isinstance(url, str) or not re.fullmatch(r"https?://[^\s]+", url) or len(url) > 2048:
        raise ValueError("请填写有效的题目 http/https 地址")
    if method not in HTTP_METHODS:
        raise ValueError("不支持的 HTTP 方法")
    if not isinstance(headers, dict) or len(headers) > 40:
        raise ValueError("headers 应为对象且不超过 40 项")
    for k, v in headers.items():
        if (not isinstance(k, str) or not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", k)
                or len(v) > 1024 or any(c in v for c in "\r\n")):
            raise ValueError("HTTP 请求头无效")
    if isinstance(body, (dict, list)):
        body = json.dumps(body, ensure_ascii=False)
    if not isinstance(body, str) or len(body.encode()) > MAX_CODE or "\0" in body:
        raise ValueError("请求体应为不超过 8192 字节的文本")
    return dict(url=url, method=method, headers=headers, body=body)


def allowed_hosts(task):
    hosts = set()
    for url in URL_RE.findall(task.get("description", "")):
        host = urlsplit(url).hostname
        if host and host.endswith(".ccb.xctf.org.cn"):
            hosts.add(host.lower())
    return hosts


def validate_input(mode, spec):
    if not isinstance(spec, str) or not spec.strip() or len(spec.encode()) > MAX_CODE or "\0" in spec:
        raise ValueError("请输入有效工具参数，最多 8192 字节")
    if mode == "gdb":
        debug_spec(spec)
    elif mode == "http":
        http_spec(spec)
    elif mode != "python":
        raise ValueError("未开放此执行工具")


def _process(folder, argv, stop, *, compile_only=False):
    # GDB is the parent of its own inferior in a fresh PID namespace. Its arguments
    # never come from an attachment. The standard attachment worker remains unchanged.
    command = ["/usr/bin/unshare","--user","--map-root-user","--mount","--pid","--net",
               "--ipc","--fork","--kill-child=KILL","--mount-proc",
               "/usr/bin/python3","-I","-B","-S",ROOT/"drop_caps.py",
               "/usr/bin/prlimit","--cpu=5","--as=805306368","--core=0","--nofile=64",
               "--fsize="+("8388608" if compile_only else "65536"),"--", *argv]
    env = dict(HOME=str(folder),TMPDIR=str(folder),PATH="/usr/bin:/bin",LANG="C.UTF-8",
               LC_ALL="C.UTF-8",TERM="dumb",OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
    with (folder/"input").open("rb") as src, (folder/"output").open("w+b") as log:
        if stop and stop.is_set():
            raise InterruptedError
        with subprocess.Popen(command,stdin=src,stdout=log,stderr=subprocess.STDOUT,
                              cwd=folder,env=env,start_new_session=True) as proc:
            end = time.monotonic()+10
            try:
                while proc.poll() is None:
                    if stop and stop.is_set():
                        raise InterruptedError
                    if time.monotonic() >= end:
                        raise TimeoutError
                    try:
                        proc.wait(timeout=.1)
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
        log.seek(0)
        raw = log.read(16385)
    text = raw.decode("utf-8",errors="replace").replace(str(folder),".")
    text = clean(text)
    if len(raw)>16384 or len(text)>4000:
        text = text[:3950]+"\n[输出已截断]"
    if not text and proc.returncode:
        text = "进程被终止，请检查资源限制和允许的操作。"
    return proc.returncode, text


def http_request(spec, hosts):
    req = http_spec(spec)
    target = urlsplit(req["url"])
    if target.scheme not in ("http", "https") or not target.hostname:
        raise ValueError("无效的题目地址")
    host = target.hostname.lower()
    if host not in hosts:
        raise ValueError("仅允许访问当前题面提供的在线靶点")
    headers = dict(req["headers"])
    headers.setdefault("User-Agent", "Mozilla/5.0 (X11; Linux x86_64) CTF-Board/1.0")
    data = None
    if req["body"]:
        data = req["body"].encode("utf8")
    if data is not None and not any(k.lower() == "content-type" for k in headers):
        headers["Content-Type"] = "application/json" if data[:1] in (b"{", b"[") else "text/plain; charset=utf-8"
    request = Request(req["url"], data=data, headers=headers, method=req["method"])
    started = time.time()
    try:
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            status = response.status
            raw = response.read(32768)
            reason = getattr(response, "reason", "") or ""
            pairs = list(response.headers.items())[:40]
    except (URLError, TimeoutError, OSError) as exc:
        raise ValueError("访问题目靶点失败：" + type(exc).__name__) from None
    ctype = next((v for k, v in pairs if k.lower() == "content-type"), "")
    try:
        text = raw.decode("utf8" if "utf8" in ctype.lower() or "text" in ctype.lower() or "json" in ctype.lower() or not ctype else "latin1", errors="replace")
    except LookupError:
        text = raw.decode("utf8", errors="replace")
    head = "\n".join(f"{k}: {v}" for k, v in pairs)
    output = f"HTTP {status} {reason}\n{head}\n\n{text}"
    if len(raw) >= 32768 or len(raw) > 8192:
        output = output[:12000] + "\n[响应已截断]"
    output = clean(output)
    if len(output) > 4000:
        output = output[:3950] + "\n[输出已截断]"
    code = f"{req['method']} {req['url']}"
    if data:
        code += "\n" + req["body"][:1000]
    return dict(mode="http", code=clean(code), language="http", filename=clean(target.path or "/"),
                output=output, exit_code=0 if status < 400 else status, time=started)


def execute(mode, spec, data, filename, stop=None, hosts=None):
    validate_input(mode, spec)
    if mode == "http":
        return http_request(spec, hosts or set())
    if len(data)>LIMIT:
        raise ValueError("脚本和调试输入上限 4 MiB")
    base = runtime()
    with tempfile.TemporaryDirectory(prefix="ctf-exec-") as tmp:
        folder = Path(tmp)
        (folder/"input").write_bytes(data)
        if mode=="python":
            (folder/"solve.py").write_text(spec,encoding="utf8")
            code = spec
            command = [base/"venv/bin/python","-I","-B","-S",ROOT/"python_worker.py"]
            language = "python"
        else:
            name, point, steps = debug_spec(spec)
            source = DEBUG/name
            if source.is_symlink() or source.resolve().parent!=DEBUG.resolve():
                raise ValueError("调试源文件路径无效")
            body = source.read_bytes()
            if len(body)>256*1024:
                raise ValueError("调试源文件过大")
            marks = [i for i,line in enumerate(body.decode("utf8").splitlines(),1)
                     if f"/* break:{point} */" in line]
            if len(marks)!=1:
                raise ValueError("调试断点标记缺失或重复")
            (folder/name).write_bytes(body)
            cc = "gcc" if name.endswith(".c") else "g++"
            build = [cc,"-O0","-g","-o","program",name]
            status, log = _process(folder,[base/"bin"/cc,*build[1:]],stop,compile_only=True)
            if status:
                raise ValueError("无法构建已登记的调试程序。"+log[:240])
            cmds = ["set pagination off","set startup-with-shell off","set disable-randomization off",
                    f"tbreak {name}:{marks[0]}","run",*(["next"]*steps),"info args","info locals","bt 4","continue"]
            switches = ["--return-child-result","-nx","-nh","-q","-batch","-iex","set auto-load off"]
            command = [base/"bin/gdb",*switches]
            for cmd in cmds:
                command.extend(["-ex",cmd])
            command.append("./program")
            code = " ".join(build)+"\ngdb --return-child-result -nx -nh -q -batch -iex 'set auto-load off' "+ \
                   " ".join("-ex '"+cmd+"'" for cmd in cmds)+" ./program < input"
            language = "bash"
        stamp = time.time()
        status, output = _process(folder,command,stop)
        return dict(mode=mode,code=clean(code),language=language,filename=clean(filename),
                    output=output,exit_code=status,time=stamp)


def perform(root, task, mode, spec, index, stop):
    """Read only the board-selected attachment, or use the question text."""
    if mode == "http":
        return execute(mode, spec, b"", "http", stop, hosts=allowed_hosts(task))
    if task["files"]:
        if not 1 <= index <= len(task["files"]):
            raise ValueError("附件索引无效")
        entry = task["files"][index-1]
        folder = root/"tasks"/task["id"]/"attachments"
        file = folder/entry["name"]
        if (folder.resolve().parent.parent != root/"tasks" or file.is_symlink()
                or file.resolve().parent != folder.resolve() or not file.is_file()
                or file.stat().st_size != entry["size"] or entry["size"]>LIMIT):
            raise ValueError("附件超限或路径无效")
        with file.open("rb") as stream:
            data = stream.read(LIMIT+1)
        name = entry["name"]
    else:
        data = task["description"].encode()
        name = "题面文本"
    return execute(mode, spec, data, name, stop)
