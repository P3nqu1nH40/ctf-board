"""OpenCode v2 one-shot master. No shared sessions, host tools or project hooks."""
import json
import os
from pathlib import Path
import re


def provider_for(model):
    provider, sep, mid = (model or "").partition("/")
    if not sep or not provider or not mid:
        raise ValueError("OpenCode 模型需要 provider/model 格式")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")/"opencode/opencode.json"
    try:
        entry = json.loads(config.read_text(encoding="utf-8"))["provider"][provider]
        options = entry["options"]
        key = options["apiKey"]
        base = options["baseURL"]
        sdk = entry["npm"]
        spec = entry["models"][mid]
    except (KeyError, TypeError, OSError, ValueError):
        raise ValueError("无法读取本机 OpenCode 模型配置，请检查服务商、模型和认证") from None
    if isinstance(key, str) and key.startswith("{env:") and key.endswith("}"):
        key = os.getenv(key[5:-1])
    if not key or not isinstance(key, str) or key.startswith("{"):
        raise ValueError("OpenCode 未配置可用的服务商密钥")
    if sdk not in {"@ai-sdk/anthropic", "@ai-sdk/openai", "@ai-sdk/openai-compatible"}:
        raise ValueError("OpenCode 主控需要内置的模型服务商")
    if not re.fullmatch(r"(?:https://[^/\s@]+|http://(?:127\.0\.0\.1|localhost)(?::\d+)?)(?:/[^\s?#]*)?", base):
        raise ValueError("OpenCode 模型接口需要 HTTPS 或本机回环地址")
    public = {k: spec[k] for k in ("name", "limit", "modalities") if k in spec}
    endpoint = dict(npm=sdk, name=provider, models={mid: public},
                    options=dict(baseURL=base, apiKey="{env:BOARD_OC_KEY}"))
    return provider, endpoint, key


def launch(folder, model, prompt, schema, image):
    provider, endpoint, key = provider_for(model)
    root = folder / "home"
    cfg = root / ".config/opencode/opencode.json"
    cfg.parent.mkdir(parents=True, mode=0o700)
    cfg.write_text(json.dumps(dict(model=model, provider={provider: endpoint},
        permissions=[dict(action="*", resource="*", effect="deny")])), encoding="utf-8")
    env = dict(HOME=str(root), PATH=os.environ["PATH"], LANG="C.UTF-8", NO_COLOR="1",
               XDG_CONFIG_HOME=str(root/".config"), XDG_DATA_HOME=str(root/".local/share"),
               XDG_STATE_HOME=str(root/".local/state"), XDG_CACHE_HOME=str(root/".cache"),
               OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DISABLE_MODELS_FETCH="1", BOARD_OC_KEY=key)
    args = ["run", "--standalone", "--archived", "--title", "CTF Board",
            "--format", "json", "--model", model]
    if image is not None:
        spec = next(iter(endpoint["models"].values()))
        if "image" not in spec.get("modalities", {}).get("input", []):
            raise ValueError("当前 OpenCode 模型不支持图片，请切换支持图片的主控模型")
        ext, raw = image
        path = folder / ("attachment" + ext)
        path.write_bytes(raw)
        args += ["--file", str(path)]
    prompt = ("仅依据消息和附图完成任务。禁用所有工具。严格返回一个 JSON 对象，所有字段必填，"
              "不要代码围栏、解释前缀或额外字段。以下是输出 JSON Schema。请返回符合它的数据实例。\n"
              + json.dumps(schema, ensure_ascii=False, separators=(",", ":")) + "\n" + prompt)
    return args, env, prompt


def reply_bytes(stdout):
    # Only public text belongs to the response. Never save a raw event stream.
    chunks = []
    stopped = False
    for line in stdout.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        kind = event.get("type")
        part = event.get("part", {})
        if kind in ("error", "tool_use", "tool_call"):
            raise ValueError("OpenCode 主控调用未完成，请检查模型连接和权限")
        if kind == "text" and isinstance(part.get("text"), str):
            chunks.append(part["text"])
        if kind == "step_finish":
            stopped = part.get("reason") == "stop"
    if not chunks or not stopped:
        raise ValueError("OpenCode 未返回完整的主控回报")
    text = "".join(chunks).strip()
    fence = re.fullmatch(r"\x60{3}(?:json)?\s*(.*?)\s*\x60{3}", text, re.S|re.I)
    return (fence[1] if fence else text).encode("utf-8")
