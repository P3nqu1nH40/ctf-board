"""Persistent evidence queue and Markdown publishing. Only the controller loop writes SQLite."""
import asyncio
import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import zipfile

from tools.capture import clean, trace, render_batch, normalize, MAX_UPLOAD
from .agents import preview
from .board import DONE, dump
from .feed import safe_name
from .strategy import PASSED, CONFIRMED
from tools.verify import local_check
from tools.images import image_attachment
from tools.ctf.execution import EXECUTION

STAGES = ("题目描述", "附件分析", "重要操作", "关键发现", "获取 Flag", "解题结果")
INTERNAL = re.compile(r"(?i)\b(?:codex|opencode|omp(?:[-_ ]?\d+)?|gpt-[\w.-]+|magpie|deepseek|miniMax|claude|glm-\d+)\b|主控|智能体|交接记录|调度|槽位|内部对话")
REF = re.compile(r"!\[([^\]\n]*)\]\((screenshots/[^)\n]+)\)")
REDACT = re.compile(r"\b(?:https?://\S+[?&](?:token|key)=\S+)",re.I)


def prose(text):
    return "\n".join(line for line in clean(text).splitlines()
                     if not INTERNAL.search(line) and not REDACT.search(line)).strip()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def readable(s):
    return bool(s.strip()) and s.count("\ufffd") <= max(1,len(s)//40) and "\x00" not in s


def meaningful(s):
    if not readable(s):
        return False
    text = re.sub(r"[\W_]+", "", s).lower()
    return len(text) >= 3 and text not in {"暂无发现","暂无新发现","无新进展","没有新发现","继续分析","正在处理","正在分析","暂无进展","无有效信息"}


def evidence_record(row):
    data = json.loads(row["payload"])
    return dict(qid=row["qid"], stage=row["stage"], stamp=row["stamp"], **data)


def collect_images(rows,root,images):
    valid, results = [], {}
    for row in rows:
        r = evidence_record(row)
        try:
            if images and r.get("image_index"):
                folder=root/"tasks"/r["qid"]
                task=json.loads((folder/"task.json").read_text(encoding="utf8"))
                if task.get("id")!=r["qid"]:
                    raise ValueError("题包不匹配")
                task["preview"]=dict(index=r["image_index"])
                image=image_attachment(root,task)
                if image:
                    try:
                        r["picture"]=base64.b64encode(normalize(image[1],{})).decode("ascii")
                        r["image_sha"]=digest(image[1])
                        r["caption"]="原图预览和附件信息。"
                    except ValueError:
                        pass
            if "operation" in r:
                op = r["operation"]
                binary = base64.b64decode(op["input"])
                t = trace(binary, op["filename"], op["mode"])
                r.update(trace=t, stamp=t["time"], body=t["output"],
                         source="标准输入 · "+t["filename"]+" · 退出码 "+str(t["exit_code"]))
            valid.append((row,r))
        except Exception:
            results[row["id"]] = (None,None,"读取失败")
    if valid:
        try:
            images = render_batch([r for _,r in valid])
        except (RuntimeError, OSError, subprocess.SubprocessError):
            images = [None]*len(valid)
        for (row,r),png in zip(valid,images):
            results[row["id"]] = (r,png,"" if png else "截图无效或尺寸超限")
    return results


def md_text(text):
    return re.sub(r"([\\\x60\[\]<>*_])",r"\\\1",prose(text))


def fence(text,language=""):
    marker = "~"*max([3]+[len(s)+1 for s in re.findall("~+",text)])
    return marker+language+"\n"+text+"\n"+marker


def image_block(pic):
    return f"![{pic['stage']}]({pic['path']})\n\n*{md_text(pic['caption'])}*"


def trace_blocks(t):
    name = md_text(t["filename"])
    if t["mode"]=="python":
        how = f"用 Python 处理 {name}。脚本中的 data 是原始字节，text 是 UTF-8 文本，input() 逐行读取同一份输入。"
    elif t["mode"]=="gdb":
        how = f"在 tools/ctf/debug 中取对应源码，将 {name} 保存为 input。用 GDB 在指定位置停下，检查变量和调用栈。"
    else:
        action = {"read":"读取附件长度和开头的内容","hex":"把十六进制按字节还原","base64":"将 Base64 还原成原文"}[t["mode"]]
        how = f"{action}。下面的 Python 代码从标准输入读取 {name}。"
    return [how, fence(t["code"],t.get("language","python")), "实际输出如下。", fence(t["output"])]


def compose(task, doc, pics):
    title = md_text(task["name"])
    answer = doc.get("answer","")
    lines = ["# "+title,"## 题目描述",md_text(task["description"]) or "题目未提供文字描述。"]
    attachments = [f for f in task["files"] if not f.get("source")]
    if attachments:
        lines.append("附件为"+"、".join(md_text(f["name"]) for f in attachments[:12])+"。")
    traces = doc.get("traces",[])
    displayed = [p["trace"] for p in pics if p.get("trace")]
    mode = next((t["mode"] for t in traces if t["mode"] in ("hex","base64")), "")
    finding = doc.get("finding","")
    if mode=="hex":
        idea = "附件由成对的十六进制字符组成。每两个字符对应一个字节，按顺序读出字节，再用 UTF-8 转成文本。"
    elif mode=="base64":
        idea = "先按 Base64 格式检查附件，再把还原出的字节按 UTF-8 读成文本。"
    else:
        idea = md_text(finding) or "先核对题面给出的信息和答案格式。"
    lines.extend(["## 解题思路",idea,"## 解题步骤"])
    steps = doc.get("steps",[])
    if steps and not mode:
        lines.append("### 复现方法")
        for i,step in enumerate(steps[:15],1):
            action,obs=md_text(step["action"]),md_text(step["observation"])
            if action:
                lines.append(f"{i}. {action}"+(f"\n   核对要点为 {obs}" if obs else ""))
    for t in traces:
        if t not in displayed:
            lines.extend(["### 实际执行记录",*trace_blocks(t)])
    for i,p in enumerate(pics,1):
        stage=p["stage"]
        lines.append(f"### {i}. {stage}")
        if t:=p.get("trace"):
            lines.extend(trace_blocks(t))
            if t["mode"] in ("hex","base64") and answer and "{" in answer and "{" in t["output"]:
                src=t["output"].split("{",1)
                if src[1]==answer.split("{",1)[1] and src[0]!=answer.split("{",1)[0]:
                    lines.append("原文的前缀是 "+md_text(src[0])+"。按题目要求换成 "+md_text(answer.split("{",1)[0])+"，保留花括号里的内容。")
        elif stage in ("附件分析","关键发现","重要操作") and p.get("body"):
            lines.append(md_text(p["body"])[:1200])
        lines.append(image_block(p))
    if answer:
        lines.extend(["## Flag",fence(answer),"## 验证结果",md_text(doc.get("verdict","")) or "尚无独立复核记录。"])
    return "\n\n".join(lines).rstrip()+"\n"


class Writeups:
    def __init__(self,b):
        self.b=b
        self.db=b.db
        self.root=b.root
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS wp_docs(qid TEXT PRIMARY KEY, data TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS wp_shots(
            id INTEGER PRIMARY KEY AUTOINCREMENT, qid TEXT NOT NULL, stage TEXT NOT NULL,
            stamp REAL NOT NULL, payload TEXT NOT NULL, sig TEXT NOT NULL, pos INTEGER NOT NULL,
            state TEXT NOT NULL, sha TEXT DEFAULT '', error TEXT DEFAULT '', UNIQUE(qid,sig));
          CREATE INDEX IF NOT EXISTS wp_queue ON wp_shots(state,id);
          CREATE INDEX IF NOT EXISTS wp_gallery ON wp_shots(qid,pos);
        """)
        self.batch=None
        self.next_scan=0
        self.checked=set()
        self.disabled=False

    def doc(self,qid):
        row=self.db.execute("SELECT data FROM wp_docs WHERE qid=?",(qid,)).fetchone()
        return json.loads(row[0]) if row else None

    def store(self,qid,d):
        self.db.execute("INSERT OR REPLACE INTO wp_docs VALUES(?,?)",(qid,dump(d)))

    def task(self,qid):
        return json.loads((self.root/"tasks"/qid/"task.json").read_text(encoding="utf8"))

    def asset(self,qid,sha):
        if not re.fullmatch("[0-9a-f]{64}",sha):
            raise ValueError("无效图片")
        return self.root/"evidence"/qid/"screenshots"/(sha+".png")

    def put(self,qid,data):
        sha=digest(data)
        dest=self.asset(qid,sha)
        dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.exists() or digest(dest.read_bytes())!=sha:
            tmp=dest.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(dest)
        return sha

    def rows(self,qid):
        return self.b.rows("SELECT * FROM wp_shots WHERE qid=? AND state NOT IN ('deleted','excluded') ORDER BY pos,id",(qid,))

    def enqueue(self,task,stage,body,source,caption,stamp,**meta):
        body=clean(body)
        if not body or (stage=="关键发现" and "operation" not in meta and not meaningful(body)):
            return
        qid=task["id"]
        # Ignore superficial round numbers for public notes, never change case or data in a Flag.
        signature_text = re.sub(r"\s+","",body)
        if stage in ("重要操作","关键发现") and "operation" not in meta:
            signature_text = re.sub(r"第\d+轮|第\d+次", "", signature_text)
            if not meaningful(signature_text):
                return
        signature=digest(dump([stage,signature_text,meta.get("operation",{}).get("mode"),
                               meta.get("candidate")]).encode())
        count=self.db.execute("SELECT COUNT(*) FROM wp_shots WHERE qid=? AND stage=? AND state!='deleted'",
                              (qid,stage)).fetchone()[0]
        if count>=12 and stage not in ("获取 Flag","解题结果"):
            return
        payload=dict(title=prose(task["name"]) or qid,body=body[:2500],source=source,caption=caption,**meta)
        self.db.execute("""INSERT OR IGNORE INTO wp_shots(qid,stage,stamp,payload,sig,pos,state)
                    VALUES(?,?,?,?,?,(SELECT COALESCE(MAX(pos),0)+1 FROM wp_shots WHERE qid=?),'pending')""",
                    (qid,stage,stamp,dump(payload),signature,qid))

    def attachment(self,task,index=1,mode="read",request=None):
        if task["category"].strip().casefold() not in {s.strip().casefold() for s in self.b.config["categories"]}:
            return
        if not 1<=index<=len(task["files"]):
            return
        fi=task["files"][index-1]
        folder=self.root/"tasks"/task["id"]/"attachments"
        path=folder/fi["name"]
        if path.is_symlink() or path.resolve().parent!=folder.resolve() or not path.is_file():
            return
        name=clean(fi["name"])
        summary=clean(fi.get("summary",""))
        stamp=path.stat().st_mtime
        info=f"{name} · {fi['size']} 字节\n"+clean(fi.get("type",""))+"\n"+summary
        with path.open("rb") as f:
            raw=f.read(8193)
        if mode=="read" and (len(raw)>8192 or b"\0" in raw or not raw.isascii() or clean(raw.decode())!=raw.decode().strip()):
            self.enqueue(task,"附件分析",info,"题包 · 附件元数据","附件类型与预处理摘要。",stamp,request=request,image_index=index)
        elif raw and len(raw)<=8192:
            op=dict(filename=name,mode=mode,input=base64.b64encode(raw).decode())
            self.enqueue(task,"附件分析" if mode=="read" else "关键发现",info+digest(raw),
                         "只读附件检查","读取附件的原始内容。" if mode=="read" else "还原出的原文，注意连续字符的个数。",
                         stamp,operation=op,request=request)

    def sync(self,q,explicit=False):
        qid=q["id"]
        doc=self.doc(qid)
        work=q["work"]
        if not doc and not explicit and q["category"].strip().casefold() not in {s.strip().casefold() for s in self.b.config["categories"]}:
            return
        if not doc and q["status"]==DONE and not explicit and not work.get("candidate"):
            return
        current=dump([q["status"], work.get("review"),work.get("review_reason"),q["archive"]])
        if doc and current==doc.get("checked") and qid in self.checked and not self.db.execute(
                "SELECT 1 FROM turns WHERE qid=? AND seq>? AND role IN ('omp','local','tool') LIMIT 1",(qid,doc["cursor"])).fetchone():
            return
        task=self.task(qid)
        changed=False
        if doc and not doc.get("manual") and qid not in self.checked:
            # Older captures can contain a lossy UTF-8 rendering of raw image bytes.
            for row in self.rows(qid):
                data=json.loads(row["payload"])
                if row["stage"]=="重要操作" and data.get("turn") and not readable(data["body"]):
                    self.db.execute("UPDATE wp_shots SET state='excluded' WHERE id=?",(row["id"],))
                if (row["stage"]=="附件分析" and data["source"]=="题包 · 附件元数据"
                        and not data.get("image_index") and self.b.config.get("omp_images")):
                    for i,f in enumerate(task["files"],1):
                        if data["body"].startswith(f["name"]+" · "):
                            data["image_index"]=i
                            self.db.execute("UPDATE wp_shots SET payload=?,state='pending' WHERE id=?",
                                            (dump(data),row["id"]))
                            break
        if not doc:
            doc=dict(rev=0, cursor=0, skip=False, manual=False, text="", status="采集中",
                     missing=[],issues=[],names={},anchor=0)
            self.enqueue(task,"题目描述",task["description"] or task["name"],"本地题面 · task.json",
                         "题面和提交格式。",(self.root/"tasks"/qid/"task.json").stat().st_mtime)
            if task["category"].strip().casefold() in {s.strip().casefold() for s in self.b.config["categories"]}:
                for i,fi in enumerate(task["files"][:6],1):
                    if not fi.get("source"):
                        self.attachment(task,i)
            changed=True
        rows=self.b.rows("SELECT seq,stamp,payload,role FROM turns WHERE qid=? AND role IN ('omp','local','tool') AND seq>? ORDER BY seq",
                         (qid,doc["cursor"]))
        for row in rows:
            reply=json.loads(row["payload"])
            doc["cursor"]=seq=row["seq"]
            stamp=row["stamp"]
            if row["role"]=="tool":
                changed=True
                if (reply.get("exit_code")!=0 or reply.get("mode") not in EXECUTION or
                        not reply.get("code") or not readable(reply.get("output",""))):
                    continue
                body=reply["code"]+"\n"+reply["output"]
                if INTERNAL.search(body) or REDACT.search(body):
                    continue
                traces=doc.setdefault("traces",[])
                if any(all(t[k]==reply[k] for k in ("code","filename","output")) for t in traces):
                    continue
                traces.append(reply)
                name="Python" if reply["mode"]=="python" else "GDB"
                source=f"{name} · {reply['filename']} · 退出码 0"
                self.enqueue(task,"重要操作",body,source,name+" 的实际执行记录。",
                             reply["time"],turn=seq,trace=reply)
                continue
            request=reply.get("screenshot","none")
            fact=prose(reply.get("findings",""))
            changed=True
            if meaningful(fact) and row["role"]!="local":
                doc["finding"]=fact[:850]
                self.enqueue(task,"关键发现",fact,"解题记录 · 公开发现","记录本轮可以核对的线索。",stamp,turn=seq,request=request)
            tried=prose(reply.get("work",{}).get("tried",""))
            if meaningful(tried) and tried!=fact and (request=="operation" or reply.get("state")=="solved"):
                self.enqueue(task,"重要操作",tried,"解题记录 · 公开操作说明","本轮记录的处理方法。",stamp,turn=seq,request=request)
            part=self.b.rows("SELECT payload FROM turns WHERE qid=? AND role='controller' AND seq<? ORDER BY seq DESC LIMIT 1",
                             (qid,seq))
            assigned=json.loads(part[0]["payload"]).get("assigned",{}) if part else {}
            view=assigned.get("preview",{}) if isinstance(assigned,dict) else {}
            index=view.get("index",1)
            if request in ("attachment","terminal") or index>6:
                self.attachment(task,index,request=seq)
            if (view and view.get("tool") not in EXECUTION and
                    (request=="operation" or view.get("tool","auto")!="auto" or view.get("offset",0)>0)):
                text=prose(view.get("analysis","") or view.get("text",""))[:900]
                if readable(text):
                    self.enqueue(task,"重要操作",text,f"附件 {index} · {view.get('tool','auto')} · 偏移 {view.get('offset',0)}",
                                 "本次附件读取的实际内容。",stamp,turn=seq,request=request)
            if reply.get("state")=="solved":
                doc.update(anchor=seq,answer=clean(reply["answer"]),steps=reply["steps"],skip=False,checked="")
                t=preview(self.root,qid,work.get("cursor",(1,0)))
                verdict=local_check(t,reply["answer"])
                if verdict and verdict["state"]=="pass" and len(t["files"])==1:
                    raw=t["preview"]["text"].strip()
                    mode="hex" if re.fullmatch("[a-fA-F0-9]+",raw) else "base64"
                    self.attachment(task,1,mode)
                self.enqueue(task,"获取 Flag",doc["answer"],"解题记录 · 候选答案","按题目规定的格式整理候选答案。",
                             stamp,candidate=seq)
        if current!=doc.get("checked"):
            doc["checked"]=current
            changed=True
            review=work.get("review","")
            doc["solved"]=q["status"]==DONE
            doc["verified"]=doc["solved"] and review in (PASSED,CONFIRMED)
            passed="平台通过，判分结果来自比赛接口。" if work.get("submission")==CONFIRMED else "用户已确认平台通过。"
            doc["verdict"]=({"复核通过":"本地复核通过，尚未确认平台判分。","平台通过":passed}.get(review,review)
                            +prose(work.get("review_reason","")))
            if doc["solved"] and not review:
                doc["verdict"]="历史归档，没有保存独立复核结果。"
            if review and review!="等待复核" and doc.get("answer"):
                event=self.b.rows("SELECT stamp FROM events WHERE qid=? AND kind IN ('复核通过','平台反馈','复核失败','待人工核验','备注') ORDER BY seq DESC LIMIT 1",(qid,))
                self.enqueue(task,"解题结果",doc["answer"]+"\n"+doc["verdict"],"验证记录 · "+review,"逐字核对后的验证记录。",
                             event[0]["stamp"] if event else time.time(),candidate=doc["anchor"],verdict=doc["verdict"])
        if changed or qid not in self.checked:
            self.refresh(q,doc)
            self.checked.add(qid)

    def gallery(self,qid,d):
        pics=[]
        for r in self.rows(qid):
            if r["state"]!="ready":
                continue
            p=evidence_record(r)
            if p.get("candidate") and (p["candidate"]!=d["anchor"] or
                    (p.get("verdict") and p["verdict"]!=d.get("verdict"))):
                continue
            path=self.asset(qid,r["sha"])
            if not path.is_file() or path.is_symlink():
                continue
            name=f"screenshots/{len(pics)+1:02}_{r['stage'].replace(' ','')}.png"
            pics.append(dict(p,id=r["id"],path=name,sha=r["sha"]))
        return pics

    def refresh(self,q,d):
        qid=q["id"]
        task=self.task(qid)
        rows=self.rows(qid)
        pics=self.gallery(qid,d)
        bad=[r["id"] for r in rows if r["state"]=="ready" and not self.asset(qid,r["sha"]).is_file()]
        for p in pics:
            if digest(self.asset(qid,p["sha"]).read_bytes())!=p["sha"]:
                bad.append(p["id"])
        for sid in bad:
            self.db.execute("UPDATE wp_shots SET state='error',error='图片校验失败' WHERE id=?",(sid,))
        if bad:
            pics=self.gallery(qid,d)
        mapping={str(p["id"]):p["path"] for p in pics}
        if d["manual"]:
            old={v:k for k,v in d["names"].items()}
            def rename(m):
                key=old.get(m[2])
                if key is None:
                    return m[0]
                return "!["+m[1]+"]("+mapping[key]+")" if key in mapping else ""
            text=REF.sub(rename,d["text"])
            for p in pics:
                if str(p["id"]) not in d["names"] and p["path"] not in text:
                    text+="\n\n"+image_block(p)+"\n"
        else:
            text=compose(task,d,pics)
        issues=[]
        required={"题目描述","关键发现","解题结果"}
        if task["files"]:
            required.add("附件分析")
        if d.get("answer"):
            required.add("获取 Flag")
        present=set()
        refs=[m[2] for m in REF.finditer(text)]
        if set(refs)-set(mapping.values()):
            issues.append("存在失效的截图引用")
        if re.search(r"!\[[^\]\n]*\]\((?!screenshots/)",text):
            issues.append("仅支持本题截图的相对路径")
        for p in pics:
            if p["path"] not in refs:
                continue
            if p.get("candidate") and p["candidate"]!=d["anchor"]:
                continue
            if p.get("trace") and p["trace"]["exit_code"]!=0:
                continue
            if p.get("stage")=="解题结果" and p.get("candidate") and p["body"]!=d.get("answer","")+"\n"+d.get("verdict",""):
                continue
            if p.get("stage")=="获取 Flag" and p.get("candidate") and p["body"]!=d.get("answer",""):
                continue
            if p.get("turn") and not self.db.execute("SELECT 1 FROM turns WHERE seq=? AND qid=? AND role IN ('omp','local','tool')",
                                                     (p["turn"],qid)).fetchone():
                continue
            present.add(p["stage"])
        missing=[k for k in STAGES if k in required-present]
        if d["solved"]:
            if not d.get("steps") and not d.get("traces"):
                issues.append("缺少复现操作")
            if any(t["code"] not in text for t in d.get("traces",[])):
                issues.append("缺少实际执行的代码")
            for section in ("题目描述","解题思路","解题步骤","Flag","验证结果"):
                if not re.search(r"(?m)^#{1,4}\s+.*"+section,text):
                    issues.append("缺少章节 · "+section)
            if not d.get("answer") or d["answer"] not in text:
                issues.append("缺少当前答案")
            if d["verified"] and ("平台通过" if q["work"].get("review")==CONFIRMED else "复核通过") not in text:
                issues.append("请同步验证结果")
        pending=sum(r["state"]=="pending" for r in rows)
        errors=sum(r["state"]=="error" or r["id"] in bad for r in rows)
        status=("截图中" if pending else "采集中" if not d["solved"] else
                "待补图" if missing and not d["skip"] else "待修改" if issues else
                "历史草稿" if not d["verified"] else "已跳过缺图" if missing else "已完成")
        d.update(rev=d["rev"]+1,names=mapping,text=text,status=status,issues=list(dict.fromkeys(issues)),
                 pending=pending,errors=errors,missing=missing,count=len(pics))
        self.store(qid,d)
        if d["solved"] and not pending:
            self.publish(q,d,pics)

    def directory(self,q):
        return self.root/"writeups"/(safe_name(q["name"])+" ["+q["id"]+"]")

    def publish(self,q,d,pics):
        dest=self.directory(q)
        dest.parent.mkdir(parents=True,exist_ok=True)
        stage=Path(tempfile.mkdtemp(dir=dest.parent,prefix=".wp-"))
        try:
            (stage/"screenshots").mkdir()
            (stage/"WP.md").write_text(d["text"],encoding="utf8")
            for p in pics:
                shutil.copyfile(self.asset(q["id"],p["sha"]),stage/p["path"])
            backup=dest.with_name(".old-"+q["id"])
            if backup.exists() and dest.exists():
                shutil.rmtree(backup)
            if dest.exists():
                dest.rename(backup)
            try:
                stage.rename(dest)
            except OSError:
                if backup.exists() and not dest.exists():
                    backup.rename(dest)
                raise
            if backup.exists():
                shutil.rmtree(backup)
        finally:
            if stage.exists():
                shutil.rmtree(stage)

    def summary(self):
        out={}
        for qid,raw in self.db.execute("SELECT qid,data FROM wp_docs"):
            d=json.loads(raw)
            out[qid]={k:d[k] for k in ("rev","count","status","missing","pending","errors","verified")}
        return out

    def detail(self,qid):
        q=self.b.question(qid)
        with self.db:
            if not self.doc(qid):
                self.sync(q,explicit=True)
        d=self.doc(qid)
        pics=self.gallery(qid,d)
        return dict(name=q["name"],qid=qid,stages=STAGES,
                    pics=[{k:p[k] for k in ("id","sha","stage","caption","source","stamp","path")} for p in pics],
                    **{k:d[k] for k in ("rev","status","pending","errors","text","missing","issues","manual","solved","verified")})

    def read(self,qid,file):
        q=self.b.question(qid)
        d=self.doc(qid)
        if not d:
            raise ValueError("请先打开图文 WP")
        if file=="WP.md":
            return d["text"].encode()
        if file=="WP.zip":
            if d["pending"]:
                raise ValueError("截图仍在生成，请稍候")
            pics=self.gallery(qid,d)
            return [(p["path"],self.asset(qid,p["sha"]),p["sha"]) for p in pics], d["text"]
        if not re.fullmatch(r"[0-9a-f]{64}\.png",file):
            raise ValueError("图片不存在")
        sha=file[:-4]
        if not self.db.execute("SELECT 1 FROM wp_shots WHERE qid=? AND sha=? AND state='ready'",(qid,sha)).fetchone():
            raise ValueError("图片不可用")
        path=self.asset(qid,sha)
        if path.is_symlink() or not path.is_file():
            raise ValueError("图片已丢失")
        data=path.read_bytes()
        if digest(data)!=sha:
            raise ValueError("图片校验失败")
        return data

    async def edit(self,qid,body):
        q=self.b.question(qid)
        d=self.doc(qid)
        if not d or type(body.get("rev"))!=int or body["rev"]!=d["rev"]:
            raise ValueError("记录已更新，请重新载入后操作")
        op=body.get("op")
        sid=body.get("id")
        pics=self.gallery(qid,d)
        pic=next((p for p in pics if p["id"]==sid and type(sid)==int),None)
        if op in ("delete","replace","annotate") and not pic:
            raise ValueError("请选择本题截图")
        data=None
        if op in ("upload","replace","annotate"):
            if op=="annotate":
                raw=self.read(qid,pic["sha"]+".png")
            else:
                if not isinstance(body.get("data"),str):
                    raise ValueError("缺少图片")
                raw=base64.b64decode(body["data"],validate=True)
                if len(raw)>MAX_UPLOAD:
                    raise ValueError("请上传 5 MiB 以内的图片")
            data=await asyncio.to_thread(normalize,raw,body.get("geometry",{}))
            q=self.b.question(qid)
            if self.doc(qid)["rev"]!=d["rev"]:
                raise ValueError("操作期间记录已更新，请重试")
            if any(p["sha"]==digest(data) for p in pics):
                raise ValueError("图片重复或未作修改")
        with self.db:
            if op=="save":
                text=body.get("text")
                if not isinstance(text,str) or not text.strip() or len(text)>160000:
                    raise ValueError("正文为空或超过 16 万字")
                if INTERNAL.search(text):
                    raise ValueError("请移除内部调度、模型或智能体信息")
                if clean(text)!=text.strip():
                    raise ValueError("正文可能含敏感信息或控制字符，请检查")
                d.update(manual=True,text=text)
            elif op=="regenerate":
                d.update(manual=False,skip=False)
                self.db.execute("UPDATE wp_shots SET state='pending',error='' WHERE qid=? AND state='error' AND sha=''",(qid,))
            elif op=="skip":
                if not d["solved"] or d["pending"] or not d["missing"]:
                    raise ValueError("当前无缺图待确认")
                d["skip"]=True
            elif op=="delete":
                self.db.execute("UPDATE wp_shots SET state='deleted' WHERE id=? AND qid=?",(sid,qid))
                d["skip"]=False
            elif op=="order":
                ids=body.get("ids")
                if (not isinstance(ids,list) or not all(type(i)==int for i in ids)
                        or sorted(ids)!=sorted(p["id"] for p in pics)):
                    raise ValueError("截图顺序无效")
                self.db.executemany("UPDATE wp_shots SET pos=? WHERE id=? AND qid=?",
                                    [(n,i,qid) for n,i in enumerate(ids,1)])
            elif op=="upload":
                stage=body.get("stage")
                if stage not in STAGES or len(pics)>=60:
                    raise ValueError("请选择对应步骤，每题最多 60 张")
                sha=self.put(qid,data)
                payload=dict(title=q["name"],body="",source="手动上传",caption="补充截图 · "+stage)
                self.db.execute("""INSERT INTO wp_shots(qid,stage,stamp,payload,sig,pos,state,sha)
                    VALUES(?,?,?,?,?,(SELECT COALESCE(MAX(pos),0)+1 FROM wp_shots WHERE qid=?),'ready',?)""",
                    (qid,stage,time.time(),dump(payload),"upload:"+str(time.time_ns()),qid,sha))
            elif op in ("replace","annotate"):
                sha=self.put(qid,data)
                p=json.loads(self.db.execute("SELECT payload FROM wp_shots WHERE id=?",(sid,)).fetchone()[0])
                if op=="replace":
                    p=dict(title=q["name"],body="",source="手动替换",caption="补充截图 · "+pic["stage"])
                else:
                    p["source"]+=" · 手动标注"
                self.db.execute("UPDATE wp_shots SET payload=?,sha=? WHERE id=? AND qid=?",(dump(p),sha,sid,qid))
            else:
                raise ValueError("不支持的 WP 操作")
            self.refresh(q,d)
        return self.detail(qid)

    def finish(self,rows,result):
        changed=set()
        with self.db:
            for row in rows:
                sid,qid=row["id"],row["qid"]
                r,img,error=result.get(sid,(None,None,"后台截图失败，请检查 Edge 和工具依赖"))
                if not self.db.execute("SELECT 1 FROM wp_shots WHERE id=? AND state='pending'",(sid,)).fetchone():
                    continue
                if r and r.get("trace"):
                    doc=self.doc(qid)
                    traces=doc.setdefault("traces",[])
                    if not any(all(t[k]==r["trace"][k] for k in ("code","filename","output")) for t in traces):
                        traces.append(r["trace"])
                    else:
                        r["trace"]=next(t for t in traces if all(t[k]==r["trace"][k] for k in ("code","filename","output")))
                    self.store(qid,doc)
                if img:
                    sha=self.put(qid,img)
                    if self.db.execute("SELECT 1 FROM wp_shots WHERE qid=? AND sha=? AND state='ready'",(qid,sha)).fetchone():
                        self.db.execute("UPDATE wp_shots SET state='deleted' WHERE id=?",(sid,))
                    else:
                        payload={k:v for k,v in r.items() if k not in ("stamp","qid","stage","operation","picture")}
                        self.db.execute("UPDATE wp_shots SET state='ready',stamp=?,payload=?,sha=? WHERE id=?",
                                        (r["stamp"],dump(payload),sha,sid))
                else:
                    self.db.execute("UPDATE wp_shots SET state='error',error=? WHERE id=?",(error,sid))
                changed.add(qid)
            for qid in changed:
                self.refresh(self.b.question(qid),self.doc(qid))

    async def pump(self,drain=False):
        if self.disabled:
            return
        if self.batch:
            rows,task=self.batch
            if not drain and not task.done():
                return
            try:
                result=await task
            except Exception as exc:
                self.b.log("截图","截图服务调用失败 · "+type(exc).__name__)
                result={}
            self.batch=None
            self.finish(rows,result)
        if not drain:
            rows=self.b.rows("""SELECT * FROM (SELECT *,ROW_NUMBER() OVER (PARTITION BY qid ORDER BY id) n
                              FROM wp_shots WHERE state='pending') ORDER BY n,id LIMIT 5""")
            if rows:
                self.batch=rows,asyncio.create_task(asyncio.to_thread(collect_images,rows,self.root,self.b.config.get("omp_images") is True))

    async def tick(self,force=False):
        if self.disabled:
            return
        try:
            if force or time.monotonic()>=self.next_scan:
                self.next_scan=time.monotonic()+1
                for q in self.b.all():
                    try:
                        with self.db:
                            self.sync(q)
                    except (ValueError,OSError,KeyError) as exc:
                        if q["id"] not in self.checked:
                            self.b.log("图文 WP","题包读取失败 · "+type(exc).__name__,q["id"])
                            self.checked.add(q["id"])
            await self.pump()
        except Exception as exc:
            self.b.log("图文 WP","证据处理失败 · "+type(exc).__name__)


def bundle(items,text):
    import io
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("WP.md",text)
        for name,path,sha in items:
            if path.is_symlink() or not path.is_file() or buf.tell()>125*1024*1024:
                raise ValueError("图片缺失或压缩包过大")
            data=path.read_bytes()
            if digest(data)!=sha:
                raise ValueError("图片校验失败")
            z.writestr(name,data)
    return buf.getvalue()
