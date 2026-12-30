"""Build an isolated WP from the original, local P3887 package. No API or model calls."""
import asyncio
import json
from pathlib import Path
import shutil
import tempfile
from ctfboard.__main__ import configuration
from ctfboard.board import Board
from ctfboard.controller import Controller
from ctfboard.writeups import bundle
from . import trace


async def build(root, source):
    qid="P3887"
    task=json.loads((source/"task.json").read_text())
    assert task["id"]==qid and "NSSCTF{}" in task["description"] and len(task["files"])==1
    name=task["files"][0]["name"]
    assert name=="01-1.txt"
    target=root/"tasks"/qid
    shutil.copytree(source,target)
    raw=(target/"attachments"/name).read_bytes()
    read=trace(raw,name)
    decoded=trace(raw,name,"hex")
    prefix,sep,content=decoded["output"].partition("{")
    assert sep and content.endswith("}")
    answer="NSSCTF{"+content
    cfg=dict(configuration("ccb.json"),state=str(root))
    b=Board(cfg)
    ctl=Controller(b,None)
    b.add(task)
    b.assign(qid,1)
    with b.db:
        for t in (read,decoded):
            b.record(qid,None,"terminal",t)
    steps=[dict(action="读取文本附件。",observation=read["output"]),
           dict(action="将十六进制还原为字节并按 UTF-8 读取。",observation=decoded["output"]),
           dict(action="按题面指定的格式修改前缀。",observation=answer)]
    reply=dict(state="solved",difficulty="低",findings="附件是十六进制文本。",message="",
               answer=answer,steps=steps,next_file=0,next_offset=0)
    b.report(qid,1,reply,0,dict(cursor=[1,0]),local=True)
    await ctl.reviews()
    await ctl.checking[2]
    await ctl.reviews()
    assert b.question(qid)["work"]["review"]=="复核通过"
    await ctl.wp.tick(force=True)
    while ctl.wp.batch:
        await ctl.wp.pump(drain=True)
        await ctl.wp.pump()
    detail=ctl.wp.detail(qid)
    assert detail["status"]=="已完成", (detail["status"],detail["missing"],detail["issues"])
    return b,ctl


async def main():
    base=Path("runtime/wp-examples")
    base.mkdir(exist_ok=True,parents=True)
    root=Path(tempfile.mkdtemp(prefix="p3887-",dir=base)).resolve()
    b,ctl=await build(root,Path("runtime/nssctf-10/board/tasks/P3887"))
    directory=ctl.wp.directory(b.question("P3887"))
    export=Path("examples/wp")
    export.mkdir(exist_ok=True)
    out=export/"P3887-Hex"
    if out.exists():
        out=export/root.name
    shutil.copytree(directory,out)
    out.with_suffix(".zip").write_bytes(bundle(*ctl.wp.read("P3887","WP.zip")))
    print(out,root)
    b.db.close()


if __name__=="__main__":
    asyncio.run(main())
