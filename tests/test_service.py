"""业务层自测：录入落库、拆条、并条、并条被退回后现稿不变。

运行：python3 -m unittest discover -s tests -t . -v
"""
import os
import tempfile
import unittest

from regedit import service, store


class ServiceTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self.conn = store.connect(self.path)
        store.init_schema(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def fetch_lists(self, cid):
        return store.chapter_as_lists(store.fetch_chapter(self.conn, cid))


class EnterTest(ServiceTestBase):
    def test_enter_and_fetch(self):
        cid = service.enter_chapter(self.conn, "第一章 总则", "第1条 甲。\n第2条 乙 见[1]。\n")
        ch = store.fetch_chapter(self.conn, cid)
        self.assertEqual(ch["title"], "第一章 总则")
        self.assertEqual(self.fetch_lists(cid), [["甲。"], ["乙 见[1]。"]])
        self.assertEqual(store.list_chapters(self.conn)[0]["n_articles"], 2)

    def test_enter_invalid_leaves_no_draft(self):
        with self.assertRaises(ValueError):
            service.enter_chapter(self.conn, "", "第1条 甲。")
        with self.assertRaises(ValueError):
            service.enter_chapter(self.conn, "t", "第1条 见[9]。")
        self.assertEqual(store.list_chapters(self.conn), [])


class SplitTest(ServiceTestBase):
    RAW = (
        "第1条 总则 见[2]。\n"
        "第2条 第一段。\n"
        "第二段 见[4]。\n"
        "第3条 第三。\n"
        "第4条 第四。\n"
    )

    def setUp(self):
        super().setUp()
        self.cid = service.enter_chapter(self.conn, "第一章", self.RAW)

    def test_split_renumbers_and_rewrites_refs(self):
        msg = service.split_article(self.conn, self.cid, 2, 1)
        self.assertIn("第 2、3 两条", msg)
        self.assertEqual(
            self.fetch_lists(self.cid),
            [
                ["总则 见[2-3]。"],   # 引用整条 [2] -> 拆出的两条 [2-3]
                ["第一段。"],
                ["第二段 见[5]。"],   # 被拆条之后的引用整体后移
                ["第三。"],
                ["第四。"],
            ],
        )

    def test_split_invalid_boundary_keeps_draft(self):
        before = self.fetch_lists(self.cid)
        with self.assertRaises(ValueError):
            service.split_article(self.conn, self.cid, 2, 2)  # 第2条只有2段
        self.assertEqual(self.fetch_lists(self.cid), before)

    def test_split_missing_chapter(self):
        with self.assertRaises(ValueError):
            service.split_article(self.conn, 999, 1, 1)


class MergeTest(ServiceTestBase):
    def test_merge_ok(self):
        cid = service.enter_chapter(
            self.conn,
            "第一章",
            "第1条 甲 见[2-3]。\n第2条 乙。\n第3条 丙。\n第4条 丁 见[2-3]。\n",
        )
        ok, msgs = service.merge_articles(self.conn, cid, 2)
        self.assertTrue(ok)
        self.assertIn("并为第 2 条", msgs[0])
        self.assertEqual(
            self.fetch_lists(cid),
            [
                ["甲 见[2]。"],
                ["乙。", "丙。"],
                ["丁 见[2]。"],
            ],
        )

    def test_merge_rejected_keeps_current_draft(self):
        cid = service.enter_chapter(
            self.conn,
            "第一章",
            "第1条 甲 见[2]。\n"
            "第2条 乙。\n"
            "第二段 见[3-4]。\n"
            "第3条 丙。\n"
            "第4条 丁。\n",
        )
        before = self.fetch_lists(cid)
        ok, msgs = service.merge_articles(self.conn, cid, 2)
        self.assertFalse(ok)
        joined = "\n".join(msgs)
        # 退回说明须列出受影响引用的出处
        self.assertIn("退回改稿", joined)
        self.assertIn("第1条第1段", joined)
        self.assertIn("[2]", joined)
        self.assertIn("第2条第2段", joined)
        self.assertIn("[3-4]", joined)
        # 现稿不变
        self.assertEqual(self.fetch_lists(cid), before)

    def test_merge_last_article_param_invalid(self):
        cid = service.enter_chapter(self.conn, "第一章", "第1条 甲。\n第2条 乙。\n")
        with self.assertRaises(ValueError):
            service.merge_articles(self.conn, cid, 2)

    def test_merge_missing_chapter(self):
        with self.assertRaises(ValueError):
            service.merge_articles(self.conn, 999, 1)


if __name__ == "__main__":
    unittest.main()
