"""Import local and competition tasks into atomic, size-limited packages."""
import json
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, unquote

from contest.pull import API
from .transport import FeedError, ID, MIB, get

MAX_TOTAL = 128 * MIB
MAX_FILES = 48


def safe_name(name):
    name = re.sub(r"[^\w .()\-]", "_", name, flags=re.UNICODE)
    return name.strip(" .")[:64].rstrip(" .") or "untitled"


class Local:
    fields = dict(id="id", name="name", category="category", description="description",
                  files="attachments", file_name="name", file_url="path")

    def __init__(self, path):
        self.path = Path(path).resolve()

    def items(self):
        rows = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            raise FeedError("本地清单必须是数组")
        return rows

    def detail(self, row, qid):
        return row

    def open(self, path):
        local = (self.path.parent / path).resolve()
        if not local.is_relative_to(self.path.parent) or not local.is_file():
            raise FeedError("附件必须在本地清单目录中")
        return local.open("rb")


def copy_limited(src, dest, budget, stop=None):
    with src, dest.open("xb") as sink:
        expected = getattr(src, "headers", {}).get("Content-Length")
        if expected is not None and int(expected) > budget:
            raise FeedError("单题附件总计超过 128 MiB")
        while True:
            if stop and stop.is_set():
                raise InterruptedError()
            block = src.read(256 * 1024)
            if not block:
                if expected is not None and sink.tell() != int(expected):
                    raise FeedError("附件传输不完整")
                return budget
            budget -= len(block)
            if budget < 0:
                raise FeedError("单题附件总计超过 128 MiB")
            sink.write(block)


def download(source, summary, qid, root, stop=None, preprocess=()):
    """A completed directory can be adopted after a crash before the DB commit."""
    target = root / qid
    if target.exists():
        return json.loads((target / "task.json").read_text(encoding="utf-8"))
    row = source.detail(summary, qid)
    fields = source.fields
    name = get(row, fields["name"])
    desc = get(row, fields["description"])
    category = get(row, fields["category"], "未分类")
    if not isinstance(name, str) or not name.strip() or not isinstance(desc, str):
        raise FeedError("缺少题名或题面，请核对字段或详情路径")
    files = get(row, fields["files"], [])
    if not isinstance(files, list) or len(files) > MAX_FILES:
        raise FeedError("附件列表格式或数量异常")
    task = dict(id=qid, name=name[:240], description=desc,
                category=str(category)[:80], files=[])
    if getattr(source, "source_key", ""):
        task["source_key"] = source.source_key
    stage = Path(tempfile.mkdtemp(dir=root, prefix=".incoming-"))
    try:
        (stage / "attachments").mkdir()
        budget = MAX_TOTAL
        for index, item in enumerate(files, 1):
            path = item if isinstance(item, str) else get(item, fields["file_url"])
            if not isinstance(path, str) or not path:
                raise FeedError("附件缺少下载路径")
            label = get(item, fields["file_name"]) or unquote(urlsplit(path).path.split("/")[-1])
            filename = f"{index:02d}-" + safe_name(str(label))
            dest = stage / "attachments" / filename
            budget = copy_limited(source.open(path), dest, budget, stop)
            task["files"].append(dict(name=filename, size=dest.stat().st_size))
        if files and task["category"].strip().casefold() in preprocess:
            from tools import prepare
            prepare(stage / "attachments", task, stop)
        (stage / "task.json").write_text(json.dumps(task, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
        stage.rename(target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return task


def explain(exc):
    # Avoid logging URLs, signed query strings, response bodies and header values.
    if isinstance(exc, FeedError):
        return str(exc)
    return type(exc).__name__


def sync(config, known, emit, stop=None):
    """Run off the event loop. Publish each fully downloaded item immediately."""
    root = Path(config["state"]) / "tasks"
    root.mkdir(parents=True, exist_ok=True)
    local = Path(config["manifest"])
    sources = []
    if local.is_file():
        sources.append(Local(local))
    api = config.get("api", {})
    if api.get("list_path"):
        try:
            sources.append(API(api))
        except Exception as exc:
            emit("error", f"平台配置错误。{explain(exc)}")
    for source in sources:
        try:
            for row in source.items():
                if stop and stop.is_set():
                    return
                raw_id = get(row, source.fields["id"])
                qid = str(raw_id)
                if type(raw_id) not in (str, int) or not ID.fullmatch(qid):
                    emit("error", "题号不合法或缺失，请检查 id 字段")
                    continue
                if qid in known:
                    continue
                try:
                    categories = {cat.strip().casefold() for cat in config["categories"]} if config.get("preprocess", True) else set()
                    task = download(source, row, qid, root, stop, categories)
                    emit("task", task)
                    known.add(qid)
                except Exception as exc:
                    emit("error", f"题目 {qid} 未入板，下轮重试。{explain(exc)}")
        except Exception as exc:
            emit("error", f"拉取失败。{explain(exc)}")
