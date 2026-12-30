"""Bounded read-only text and binary views."""
import csv
import io
import json
import re


def strings(data):
    return "\n".join(x.decode("ascii")[:240] for x in re.findall(rb"[\x20-\x7e]{5,}", data[:65536])[:32])


def inspect(path, data):
    for enc in (["utf-16"] if data.startswith((b'\xff\xfe', b'\xfe\xff')) else ["utf-8-sig", "gb18030"]):
        try:
            text = data.decode(enc)
        except UnicodeError:
            continue
        if sum(not (c.isprintable() or c.isspace()) for c in text) > len(text) * .02:
            break
        kind = "文本"
        try:
            if path.suffix in (".csv", ".tsv"):
                rows = csv.reader(io.StringIO(text), delimiter="\t" if path.suffix == ".tsv" else ",")
                text = "\n".join(" | ".join(row[:20]) for _, row in zip(range(20), rows))
                kind = "表格"
            elif path.suffix == ".json":
                text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
                kind = "JSON"
        except (ValueError, csv.Error, RecursionError):
            pass
        return f"{kind} · {enc}", text[:4000]
    return "二进制", "文件头 " + data[:16].hex(" ") + "\n" + strings(data)
