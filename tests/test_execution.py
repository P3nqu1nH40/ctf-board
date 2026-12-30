import asyncio
import json
import unittest
from threading import Event
from unittest.mock import patch

from ctfboard.agents import Agents, TURN, validate_report
from ctfboard.controller import Controller
from ctfboard.writeups import compose, evidence_record
from tools.ctf.execution import execute, perform, LIMIT
from .test_board import Files, Models
from .test_ctf_toolbox import request


def job(mode, spec):
    return dict(request(mode), next_offset=0, tool_input=spec)


class Execution(Files, unittest.IsolatedAsyncioTestCase):
    async def test_scope(self):
        validate_report(job("python","print(text)"))
        validate_report(job("gdb","numbers:summarize:2"))
        for r in (request("gdb"), job("python",""), job("python","字"*3000),
                  job("auto","print(1)"), job("gdb","../demo"), job("gdb","numbers:main:4"),
                  job("gdb","numbers:main:0\nrun"), job("gdb","attach 1"),
                  dict(job("python","print(1)"),state="blocked")):
            with self.assertRaises(ValueError):
                validate_report(r)
        self.c["omp_execution"]=False
        agents=Agents(self.c)
        with patch.object(agents, "invoke", return_value=request("auto")) as call:
            await agents.solve({})
            self.assertIs(call.await_args.args[2],TURN)

    async def test_python_limits_and_cancel(self):
        for code in ('print(open("test.txt"))','import os','import socket','print(text.__class__)'):
            t=await asyncio.to_thread(execute,"python",code,b"1 2 3","numbers.txt")
            self.assertNotEqual(t["exit_code"],0)
        with self.assertRaises(ValueError):
            execute("python","print(len(data))",b"x"*(LIMIT+1),"sample.txt")
        stop=Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            await asyncio.to_thread(execute,"python","print(0)",b"","sample.txt",stop)
        t=await asyncio.to_thread(perform,self.root,dict(files=[],description="12 7 23"),
                                  "python","print(sum(map(int,input().split())))",1,None)
        self.assertEqual(t["output"],"42")
        self.assertEqual(t["filename"],"题面文本")

    async def test_concurrent(self):
        jobs=[("python","import re\nprint(sum(map(int,re.findall('[0-9]+',text))))"),
              ("gdb","numbers:summarize:2"),("gdb","lines:report:0"),
              ("python","print(len(data))"),("python","print(text.strip())")]
        runs=await asyncio.gather(*(asyncio.to_thread(execute,m,s,b"12 7 23\n","sample.txt")
                                    for m,s in jobs))
        for r,want in zip(runs,["42","mean = 14","bytes = 8","8","12 7 23"]):
            self.assertEqual(r["exit_code"],0,r["output"])
            self.assertIn(want,r["output"])
        self.assertIn("total = 42",runs[1]["output"])
        bad=await asyncio.to_thread(execute,"gdb","numbers",b"bad input","bad.txt")
        self.assertNotEqual(bad["exit_code"],0)

    async def test_recovery_and_evidence(self):
        self.c.update(omp_execution=True,preprocess=False)
        (self.root/"sample.txt").write_text("12 7 23\n")
        self.add(1,attachments=["sample.txt"])
        calls=[]
        models=Models()
        async def solve(ctx):
            calls.append(ctx.get("tool_result"))
            if len(calls)==1:
                return job("python","print(sum(map(int,text.split())))")
            if len(calls)==2:
                raise RuntimeError("model unavailable")
            if len(calls)==3:
                return job("gdb","numbers:summarize:2")
            return job("auto","")
        models.solve=solve
        for i in range(4):
            if i in (0,2):
                if i:
                    await ctl.shutdown()
                ctl=Controller(self.b,models)
                ctl.approved.add("1")
            await ctl.schedule()
            current=next(iter(ctl.jobs.values()))
            await asyncio.gather(current.call,return_exceptions=True)
            await ctl.collect()
            current.ready=0
        self.addAsyncCleanup(ctl.shutdown)
        self.assertEqual(calls[1],calls[2])
        self.assertEqual(calls[1]["output"],"42")
        self.assertIn("mean = 14",calls[3]["output"])
        self.assertEqual(len(self.b.rows("SELECT seq FROM turns WHERE role='tool'")),2)
        self.assertNotIn("print(sum",json.dumps(self.b.summary()))
        wp=ctl.wp
        for _ in range(2):
            with self.b.db:
                wp.sync(self.b.question("1"))
        doc=wp.doc("1")
        self.assertEqual(len(doc["traces"]),2)
        pics=[evidence_record(row) for row in wp.rows("1") if row["stage"]=="重要操作"]
        selected=[dict(p,path=f"screenshots/{i}.png") for i,p in enumerate(pics) if p.get("trace")]
        self.assertEqual(len(selected),2)
        md=compose(wp.task("1"),doc,selected)
        self.assertIn("~~~python\nprint(sum",md)
        self.assertIn("~~~bash\ngcc",md)
        self.assertIn("total = 42",md)
        self.assertEqual(md.count("gdb --return-child-result"),1)
        self.assertNotIn("tool_input",md)
