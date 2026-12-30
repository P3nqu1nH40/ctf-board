"""Explicit opt-in test using five real headless Edge pages and a fresh board."""
import unittest
from pathlib import Path

from ctfboard.board import Board
from ctfboard.writeups import Writeups
from .test_board import Files


class EdgeCapture(Files,unittest.IsolatedAsyncioTestCase):
    async def test_actual_png_preview(self):
        self.c.update(omp_images=True,preprocess=False)
        (self.root/"input.png").write_bytes(Path("examples/mobile.png").read_bytes())
        self.add(1,attachments=["input.png"])
        wp=Writeups(self.b)
        await wp.tick(force=True)
        await wp.pump(drain=True)
        pics=wp.gallery("1",wp.doc("1"))
        self.assertEqual(len(pics),2)
        self.assertIn("image_sha",pics[1])
        self.assertNotIn("picture",pics[1])

    async def test_five_independent_tasks_restart(self):
        self.add(5,description="查看颜色表第二行的文字。")
        wp=Writeups(self.b)
        for task in self.b.all():
            with self.b.db:
                wp.sync(task)
        fresh=Board(self.c)
        self.addCleanup(fresh.db.close)
        wp=Writeups(fresh)
        await wp.pump()
        self.assertEqual(len(set(r["qid"] for r in wp.batch[0])),5)
        await wp.pump(drain=True)
        reopened=Writeups(self.b)
        seen=set()
        for q in self.b.all():
            pic,=reopened.detail(q["id"])["pics"]
            img=reopened.read(q["id"],pic["sha"]+".png")
            self.assertTrue(img.startswith(b"\x89PNG"))
            seen.add(pic["sha"])
        self.assertEqual(len(seen),5)
