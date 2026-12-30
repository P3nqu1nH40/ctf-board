import base64
import io
import unittest
import zipfile
from pathlib import Path

from ctfboard.board import DONE
from ctfboard.controller import Controller
from ctfboard.web import Console
from ctfboard.writeups import Writeups, bundle, readable
from tools.capture import HIDDEN,clean,normalize,trace
from .test_board import Files, Models, reply


class Evidence(Files, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.add(2)
        self.ctl=Controller(self.b,Models())
        self.wp=self.ctl.wp
        self.panel=Console(self.ctl)
        self.addAsyncCleanup(self.ctl.shutdown)

    def sync(self,qid="1"):
        with self.b.db:
            self.wp.sync(self.b.question(qid))

    async def solve(self):
        self.b.assign("1",1)
        self.b.report("1",1,reply(state="solved",answer="blue",
                     steps=[dict(action="核对第二行",observation="blue")]),0,dict(cursor=[0,0]))
        await self.ctl.reviews()
        await self.ctl.checking[2]
        await self.ctl.reviews()
        self.sync()

    async def edit(self,op,**opts):
        return await self.wp.edit("1",dict(op=op,rev=self.wp.doc("1")["rev"],**opts))

    async def test_missing_skip_and_recovery(self):
        await self.solve()
        self.wp.finish(self.wp.rows("1"),{})
        d=self.wp.detail("1")
        self.assertEqual(d["status"],"待补图")
        self.assertTrue(d["missing"])
        await self.edit("skip")
        self.assertEqual(self.b.question("1")["status"],DONE)
        self.assertFalse(self.b.requests())
        self.assertEqual(Writeups(self.b).doc("1")["status"],"已跳过缺图")
        with self.assertRaises(ValueError):
            await self.wp.edit("1",dict(op="save",rev=d["rev"],text="old"))
        d=await self.edit("regenerate")
        self.assertGreater(d["pending"],0)
        self.assertEqual(self.b.question("1")["status"],DONE)

    async def test_handoff_no_repeated_evidence(self):
        for i in range(1,4):
            self.b.assign("1",i)
            self.b.report("1",i,reply(findings=f"第{i}轮 确认表头共有三列"),0)
            self.b.checkpoint("1","交接",True)
            self.sync()
        self.b.enqueue("hold","1")
        self.ctl.commands()
        self.sync()
        self.assertEqual([r["stage"] for r in self.wp.rows("1")],["题目描述","关键发现"])
        self.b.enqueue("release","1")
        self.ctl.commands()
        again=Writeups(self.b)
        with self.b.db:
            again.sync(self.b.question("1"))
        self.assertEqual(len(again.rows("1")),2)
        self.assertFalse(self.b.question("1")["held"])

    async def test_manual_image_and_archive(self):
        await self.solve()
        self.wp.finish(self.wp.rows("1"),{})
        raw=Path("examples/mobile.png").read_bytes()
        enc=base64.b64encode(raw).decode()
        d=await self.edit("upload",data=enc,stage="题目描述")
        pic=d["pics"][0]
        with self.assertRaises(ValueError):
            await self.edit("upload",data=enc,stage="题目描述")
        self.sync("2")
        with self.assertRaises(ValueError):
            self.wp.read("2",pic["sha"]+".png")
        with self.assertRaises(ValueError):
            await self.edit("order",ids=[pic["id"],999])
        text=d["text"]+"\n\n手动调整正文\n"
        await self.edit("save",text=text)
        data=bundle(*self.wp.read("1","WP.zip"))
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(z.namelist(),["WP.md",pic["path"]])
            self.assertEqual(text,z.read("WP.md").decode())
        self.assertEqual(Writeups(self.b).detail("1")["text"],text)
        d=await self.edit("delete",id=pic["id"])
        self.assertNotIn(pic["path"],d["text"])
        self.assertEqual(self.b.question("1")["status"],DONE)
        self.assertTrue((self.root/self.b.question("1")["archive"]/"session.jsonl").is_file())

    async def test_security(self):
        self.sync()
        for name in ("../../etc/passwd","TASK.json","images.png","../WP.md"):
            with self.assertRaises(ValueError):
                self.wp.read("1",name)
        for op in ("shell","navigate","open"):
            with self.assertRaises(ValueError):
                await self.edit(op)
        with self.assertRaises(ValueError):
            await self.edit("upload",data=base64.b64encode(b"<svg/>").decode(),stage="题目描述")
        with self.assertRaises(ValueError):
            await self.edit("save",text="Authorization: Bearer test-only-value")
        self.assertEqual(clean("token=unit-test"),HIDDEN)
        self.assertFalse(readable("ab\ufffd\ufffdcd\ufffd"))
        self.assertTrue(readable("第一行显示 46 字节。"))
        self.assertNotIn("abcdefghijk",clean("sk-abcdefghijk"))
        with self.assertRaises(ValueError):
            normalize(Path("examples/mobile.png").read_bytes(),{"crop":[0,0,999999,60]})

    async def test_terminal_provenance(self):
        t=trace(b"41424344","sample.txt","hex")
        self.assertEqual(t["output"],"ABCD")
        self.assertEqual(t["exit_code"],0)
        self.assertIn("fromhex",t["code"])
        with self.assertRaises(KeyError):
            trace(b"hello","sample","arbitrary code")

    async def test_historical_archive_untouched(self):
        self.b.assign("1",1)
        r=reply(state="solved",answer="blue",steps=[dict(action="读",observation="蓝")])
        self.b.report("1",1,r,0)
        self.b.archive("1",1,r)
        path=self.root/self.b.question("1")["archive"]/"WP.md"
        previous=path.read_bytes()
        self.sync()
        self.assertIsNone(self.wp.doc("1"))
        self.wp.detail("1")
        self.assertEqual(previous,path.read_bytes())
        self.assertFalse(self.wp.doc("1")["verified"])
