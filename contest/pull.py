"""主控自动拉题接口。按比赛文档调整分页、题目详情和附件下载。"""
import json
import os
import time
from pathlib import Path

from ctfboard.transport import Client, FeedError, get, source_key

MAX_PAGES = 100
PAGE = "https://ccb.xctf.org.cn/saas/contest/web/contest/flag/YOUR_CONTEST_ID/ContestPage"


class API(Client):
    def __init__(self, config):
        super().__init__(config)
        self.fields = config["fields"]
        self.source_key = source_key(config)

    def _ccb_snapshot(self, rows):
        """把平台目录写入 contest.json，供 Web 控制台显示队伍进度和分值。"""
        root = self.cfg.get("board_root")
        if not root:
            return
        info = {}
        try:
            info = self.read_json(self._race_path("/info/")).get("data") or {}
        except Exception:
            pass
        questions = {}
        for row in rows:
            qid = row.get("resource_id") or row.get("id")
            if not qid:
                continue
            questions[str(qid)] = dict(
                id=str(qid), name=row.get("name", ""), category=row.get("direction", ""),
                score=row.get("score"), solves=row.get("solved"),
                is_solved=bool(row.get("is_solved")))
        status = dict(
            name="长城杯 · 初赛",
            team=sum(1 for row in rows if row.get("is_solved")),
            total=len(rows), updated=time.time(), questions=questions, url=PAGE,
            rank=info.get("rank"), score=info.get("score"), team_name=info.get("team_name"))
        out = Path(root) / "contest.json"
        temp = out.with_suffix(".tmp")
        temp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf8")
        os.replace(temp, out)

    def _race_path(self, suffix):
        path = self.cfg["list_path"]
        base = path.split("/checkpoints", 1)[0]
        return base + suffix

    def items(self):
        if self.cfg.get("adapter") == "ccb":
            obj = self.read_json(self.cfg["list_path"])
            rows = get(obj, self.fields["items"])
            if not isinstance(rows, list):
                raise FeedError("题目列表必须是数组，请核对 fields.items")
            self._ccb_snapshot(rows)
            for row in rows:
                if row.get("is_solved"):
                    continue
                yield row
            return
        if self.cfg.get("adapter") == "ccb_visible":
            from .ccb_live import snapshot
            yield from snapshot(self.cfg["board_root"])
            return
        # 每次产出一条题目摘要。框架负责按题号去重。
        path = self.cfg["list_path"]
        for page in range(1, MAX_PAGES + 1):
            obj = self.read_json(path.replace("{page}", str(page)))
            rows = get(obj, self.fields["items"])
            if not isinstance(rows, list):
                raise FeedError("题目列表必须是数组，请核对 fields.items")
            yield from rows
            if "{page}" not in path or not rows:
                return
            if self.fields.get("has_more") and not get(obj, self.fields["has_more"]):
                return
        raise FeedError("分页超过上限，请检查分页字段")

    def detail(self, row, qid):
        # 列表已有完整题面时原样返回，详情中的题号必须匹配。
        path = self.cfg.get("detail_path")
        if not path:
            return row
        extra = get(self.read_json(path.replace("{id}", qid)), self.fields["detail"])
        if not isinstance(extra, dict):
            raise FeedError("题目详情字段不正确")
        if str(get(extra, self.fields["id"], qid)) != qid:
            raise FeedError("详情题号不一致")
        if self.cfg.get("adapter") == "ccb":
            att = extra.get("attachment")
            if not isinstance(att, dict) or not att.get("url"):
                extra["attachment"] = []
            else:
                extra["attachment"] = [{"name": att.get("name") or "attachment", "url": att["url"]}]
            if extra.get("with_scene"):
                try:
                    dyn = self.read_json(
                        self._race_path(f"/scenes/dynamic/{qid}/?reference=302"))
                    urls = ((dyn.get("data") or {}).get("domains") or {}).get("web") or []
                    if urls:
                        extra["desc"] = (extra.get("desc") or "") + "\n\n在线场景：" + " ".join(urls)
                except Exception:
                    pass
        return {**row, **extra}

    def open(self, path):
        # 返回二进制响应流，框架负责限制附件大小和落盘。
        return self.request(path, file=True)
