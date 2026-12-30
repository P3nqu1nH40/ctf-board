import asyncio
import hashlib
import json
import subprocess
import unittest

from ctfboard.agents import validate_report
from ctfboard.controller import Controller
from tools.ctf import ROOT, READ_ONLY, analyze
from .test_board import Files, Models, reply


def request(mode):
    return reply(next_tool=mode, next_file=1, next_offset=4, screenshot="operation",
                 work=dict(tried="", failed="", hypothesis="", next_step="", share="", near_finish=False))


class Toolbox(Files, unittest.IsolatedAsyncioTestCase):
    async def test_read_only_selection(self):
        for mode in READ_ONLY:
            validate_report(request(mode))
        for mode in ("py","gcc","new","bash","scanqr --help","../info"):
            with self.assertRaises(ValueError):
                validate_report(request(mode))
        with self.assertRaises(ValueError):
            analyze(self.root, dict(name="../file",size=0),"info")
        with self.assertRaises(ValueError):
            analyze(self.root, dict(name="test.png",size=0),"py")

    async def test_cli_and_board(self):
        sample=self.root/"样例 qr.png"
        script=self.root/"test.py"
        script.write_text("import qrcode\nqrcode.make('ctf-board-demo').save('样例 qr.png')\n")
        cli=ROOT/"ctf"
        def run(*args):
            return subprocess.check_output([str(cli),*args],text=True,cwd=self.root,timeout=30)
        await asyncio.to_thread(run,"py",str(script))
        qr=await asyncio.to_thread(run,"scanqr",str(sample))
        self.assertEqual("ctf-board-demo",json.loads(qr)["text"])
        self.c["preprocess"]=False
        self.add(1,attachments=[sample.name])
        inputs=[]
        models=Models()
        async def solve(ctx):
            inputs.append(ctx["assigned"]["preview"])
            return request(["scanqr","info","auto"][len(inputs)-1])
        models.solve=solve
        ctl=Controller(self.b,models)
        self.addAsyncCleanup(ctl.shutdown)
        ctl.approved.add("1")
        for _ in range(3):
            await ctl.schedule()
            job=next(iter(ctl.jobs.values()))
            await job.call
            await ctl.collect()
            job.ready=0
        self.assertEqual("ctf-board-demo",json.loads(inputs[1]["analysis"])["text"])
        self.assertEqual(inputs[1]["offset"],0)
        self.assertIn(hashlib.sha256(sample.read_bytes()).hexdigest(),inputs[2]["analysis"])
        self.assertEqual(len(self.b.rows("SELECT * FROM events WHERE kind='工具结果'")),2)
        with self.b.db:
            ctl.wp.sync(self.b.question("1"))
        actions=[json.loads(r["payload"]) for r in ctl.wp.rows("1") if r["stage"]=="重要操作"]
        self.assertTrue(any("ctf-board-demo" in a["body"] for a in actions))

    async def test_activation_restores_path(self):
        command = """
set -e
before=$PATH
source tools/ctf/activate
test "$(command -v ctf)" = "$PWD/tools/ctf/ctf"
test "$(command -v python)" = "$VIRTUAL_ENV/bin/python"
ctf py -c "import sys; assert sys.version_info[:2]==(3,12)"
deactivate
test "$before" = "$PATH"
"""
        await asyncio.to_thread(subprocess.run,["/bin/bash","-c",command],
                                cwd=ROOT.parents[1],check=True,timeout=30)
