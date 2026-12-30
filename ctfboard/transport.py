"""Shared, same-origin transport for administrator-maintained contest adapters."""
import hashlib
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

MIB = 1024 * 1024
ID = re.compile(r"[A-Za-z0-9_-]{1,96}\Z")


def source_key(api):
    # Avoid persisting URLs, queries or credentials in task files.
    if not api.get("contest_id") or not api.get("list_path"):
        return ""
    identity = [api["contest_id"], api["base_url"].rstrip("/"), api["list_path"]]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def get(obj, field, default=None):
    if not field:
        return obj
    for part in field.split("."):
        if not isinstance(obj, dict) or part not in obj:
            return default
        obj = obj[part]
    return obj


class FeedError(ValueError):
    """A diagnostic safe to display without leaking request details."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Client:
    def __init__(self, config):
        self.cfg = config
        self.url = config["base_url"].rstrip("/") + "/"
        self.base = urlsplit(self.url)
        local = self.base.hostname in ("127.0.0.1", "::1", "localhost")
        if (not self.base.hostname or self.base.username is not None
                or self.base.query or self.base.fragment
                or self.base.scheme != "https" and not (local and self.base.scheme == "http")):
            raise FeedError("API 需要 HTTPS，只有本机测试允许 HTTP")
        self.opener = build_opener(NoRedirect)

    def resolve(self, path):
        url = urljoin(self.url, path)
        target = urlsplit(url)
        if (target.scheme, target.netloc) != (self.base.scheme, self.base.netloc):
            raise FeedError("拒绝跨域访问")
        return url

    def request(self, path, file=False, *, data=None, content_type=None):
        url = self.resolve(path)
        headers = {"Accept": "*/*" if file else "application/json"}
        key = os.getenv("CTF_TOKEN")
        if data is not None:
            if self.cfg.get("auth_header") and not key:
                raise FeedError("未设置比赛授权，未提交")
            headers["Content-Type"] = content_type
        if key and self.cfg.get("auth_header"):
            headers[self.cfg["auth_header"]] = self.cfg.get("auth_prefix", "") + key
        try:
            return self.opener.open(Request(url, headers=headers, data=data), timeout=12)
        except HTTPError as exc:
            exc.close()
            raise FeedError(f"平台 HTTP {exc.code}，请核对开赛时间、授权和路径") from None
        except (URLError, TimeoutError, OSError):
            raise FeedError("平台连接失败或超时") from None

    def read_json(self, path, **kwargs):
        with self.request(path, **kwargs) as response:
            length = response.headers.get("Content-Length")
            data = response.read(4 * MIB + 1)
        if len(data) > 4 * MIB:
            raise FeedError("JSON 超过 4 MiB")
        if length is not None and len(data) != int(length):
            raise FeedError("接口响应不完整")
        return json.loads(data)

    def post(self, path, payload, *, form=False):
        if form:
            data = urlencode(payload).encode()
            mime = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(payload, ensure_ascii=False).encode()
            mime = "application/json"
        return self.read_json(path, data=data, content_type=mime)
