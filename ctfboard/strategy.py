"""Per-contest progress, bounded handovers and reproducible candidate checks."""
import re
from difflib import SequenceMatcher

REVIEWING = "等待复核"
PASSED = "复核通过"
FAILED = "复核失败"
UNCERTAIN = "待人工核验"
CONFIRMED = "平台通过"
REJECTED = "平台驳回"


def compact(text):
    text = re.sub(r"第\s*\d+\s*轮|第\s*\d+\s*次|(?:round|turn)\s*\d+", "", text.lower())
    return re.sub(r"[\W_]+", "", text)[:800]


def progress(previous, report, cursor, threshold):
    """A fresh segment is evidence of work. A repeated read alone is not a stall."""
    p = previous.copy()
    work = report.get("work", {})
    signature = compact(report["findings"])
    attempt = compact(work.get("tried", ""))
    recent = p.get("recent", [])
    repeated = any(SequenceMatcher(None, signature, h[0], autojunk=False).ratio() >= .9
                   or (attempt and attempt == h[1] and work.get("failed") and
                       compact(work["failed"]) == h[3]) for h in recent)
    seen = any(h[2] == list(cursor) for h in recent)
    p["recent"] = (recent + [[signature, attempt, list(cursor), compact(work.get("failed", ""))]])[-6:]
    for key, value in (("facts", report["findings"]), ("tried", work.get("tried")),
                       ("failed", work.get("failed")), ("shared", work.get("share"))):
        if value and value.strip():
            item = value.strip()[:550]
            p[key] = ([v for v in p.get(key, []) if v != item] + [item])[-4:]
    p.update(hypothesis=work.get("hypothesis", "")[:500], next_step=work.get("next_step", "")[:500],
             near=bool(work.get("near_finish")), rounds=p.get("rounds", 0) + 1)
    p["streak"] = p.get("streak", 1) + 1 if seen and repeated else 1
    p["stalled"] = report["state"] == "progress" and p["streak"] >= threshold
    if p["stalled"]:
        p.update(near=False, streak=0, stalls=p.get("stalls", 0) + 1)
    elif not repeated:
        p["stalls"] = 0
    return p


def handover(p):
    return {k: p[k] for k in ("facts", "tried", "failed", "hypothesis", "next_step", "rounds",
                               "review_reason", "stalls", "shared") if p.get(k)}


def priority(q, rank, closing=False):
    p = q.get("work", {})
    return (not p.get("pinned"), not (closing and p.get("near")),
            q["status"] != "未做" and not p.get("urgent"), not p.get("urgent"),
            rank.get(q["id"], len(rank)), q["difficulty"] != "低", q["touched"])
