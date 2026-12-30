"""Deterministic verification for plain byte representations."""
import base64
import binascii
import re


def local_check(task, answer):
    """Only decide from unambiguous, whole input representations. Never run suggested code."""
    prompt = task["description"]
    raw = task.get("preview", {}).get("text", "").strip()
    if len(task["files"]) > 1:
        return None
    if task["files"]:
        part = task.get("preview", {})
        if part.get("offset") or part.get("end") != task["files"][0]["size"]:
            return None
        inputs = [raw]
    else:
        inputs = re.findall(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{16,}={0,2}(?![A-Za-z0-9+/])", prompt)
    choices = {}
    for value in inputs[:10]:
        for depth in range(3):
            try:
                if re.fullmatch(r"(?:[0-9A-Fa-f]{2}){5,}", value):
                    value = bytes.fromhex(value).decode("utf8")
                elif re.fullmatch(r"[A-Za-z0-9+/]{12,}={0,2}", value):
                    value = base64.b64decode(value, validate=True).decode("utf8")
                else:
                    break
            except (UnicodeError, binascii.Error, ValueError):
                break
            if re.fullmatch(r"[\w-]{2,32}\{[^{}\r\n]{1,256}\}", value):
                choices[value] = "原始输入逐层转为字节并逐字符比对"
                break
    if len(choices) != 1:
        return None
    expected, method = next(iter(choices.items()))
    wrappers = set(re.findall(r"([A-Za-z][\w-]{1,31})\{\}", prompt))
    if len(wrappers) > 1:
        return None
    if wrappers:
        expected = next(iter(wrappers)) + expected[expected.index("{"):]
    if answer == expected:
        return dict(state="pass", reason=method + "，完全一致。")
    n = next((i for i, pair in enumerate(zip(expected, answer)) if pair[0] != pair[1]),
             min(len(expected), len(answer)))
    return dict(state="fail", reason=f"{method}，第 {n+1} 个字符开始不符。请复查大小写、重复字符和前缀。")

