"""核心改稿逻辑自测：引用解析、拆条、并条、并条退回判定。

运行：python3 -m unittest discover -s tests -t . -v
"""
import unittest

from regedit import logic


def resolve(articles, ref):
    """引用实际覆盖的段正文（剥掉引用标记后比较，排除编号重写本身的干扰）。"""
    out = []
    for i in range(ref.a, ref.b + 1):
        out.extend(logic.REF_RE.sub("", t) for t in articles[i - 1])
    return out


class FindRefsTest(unittest.TestCase):
    def test_single_and_range(self):
        refs = logic.find_refs("按[2]执行，并见[3-5]。")
        self.assertEqual(refs, [logic.Ref(2, 2), logic.Ref(3, 5)])

    def test_ignores_non_digit_brackets(self):
        self.assertEqual(logic.find_refs("[x] [ ] [一]"), [])

    def test_str(self):
        self.assertEqual(str(logic.Ref(2, 2)), "[2]")
        self.assertEqual(str(logic.Ref(2, 4)), "[2-4]")


class SplitMapTest(unittest.TestCase):
    def test_before_unchanged(self):
        self.assertEqual(logic.map_ref_split(1, 1, 2), (1, 1))
        self.assertEqual(logic.map_ref_split(1, 2, 3), (1, 2))

    def test_split_article_itself_expands_to_two(self):
        # 原先引用整条 [2] -> 拆后引用拆出的两条 [2-3]
        self.assertEqual(logic.map_ref_split(2, 2, 2), (2, 3))

    def test_spanning(self):
        self.assertEqual(logic.map_ref_split(2, 4, 3), (2, 5))
        self.assertEqual(logic.map_ref_split(1, 3, 3), (1, 4))
        self.assertEqual(logic.map_ref_split(3, 5, 3), (3, 6))

    def test_after_shifted(self):
        self.assertEqual(logic.map_ref_split(4, 4, 3), (5, 5))
        self.assertEqual(logic.map_ref_split(4, 6, 3), (5, 7))


class MergeMapTest(unittest.TestCase):
    def test_pair_collapses(self):
        self.assertEqual(logic.map_ref_merge(2, 3, 2), (2, 2))

    def test_before_unchanged(self):
        self.assertEqual(logic.map_ref_merge(1, 1, 2), (1, 1))

    def test_after_shifted(self):
        self.assertEqual(logic.map_ref_merge(4, 4, 2), (3, 3))
        self.assertEqual(logic.map_ref_merge(4, 5, 2), (3, 4))

    def test_spanning_pair(self):
        self.assertEqual(logic.map_ref_merge(1, 3, 2), (1, 2))
        self.assertEqual(logic.map_ref_merge(1, 4, 2), (1, 3))


class MergeConflictsTest(unittest.TestCase):
    ARTS = [
        ["甲"],                          # 第1条
        ["乙 见[1-2]", "乙二"],           # 第2条：[1-2] 止于第2条 -> 冲突
        ["丙 见[2-3]"],                  # 第3条：[2-3] 跨两条 -> 不冲突
        ["丁 见[3] 与[4-5] 与[1]"],      # 第4条：[3] 起于第3条 -> 冲突；[4-5]、[1] 不冲突
        ["戊"],                          # 第5条
    ]

    def test_conflicts_with_locations(self):
        bad = logic.merge_conflicts(self.ARTS, 2)
        got = [(loc, str(r)) for loc, r in bad]
        self.assertEqual(
            got,
            [("第2条第1段", "[1-2]"), ("第4条第1段", "[3]")],
        )

    def test_no_conflict_when_refs_cover_both_or_neither(self):
        arts = [["见[2-3]"], ["x"], ["y"], ["见[1]与[4]"]]
        self.assertEqual(logic.merge_conflicts(arts, 2), [])


class SplitArticlesTest(unittest.TestCase):
    def setUp(self):
        self.arts = [
            ["甲1 见[2]", "甲2 见[2-3]"],
            ["乙1", "乙2 见[4]", "乙3"],
            ["丙1 见[1-2]"],
            ["丁1"],
        ]

    def test_structure_and_renumber(self):
        new = logic.split_articles(self.arts, 2, 1)
        self.assertEqual(len(new), 5)
        self.assertEqual(new[0], ["甲1 见[2-3]", "甲2 见[2-4]"])
        self.assertEqual(new[1], ["乙1"])
        self.assertEqual(new[2], ["乙2 见[5]", "乙3"])
        self.assertEqual(new[3], ["丙1 见[1-3]"])
        self.assertEqual(new[4], ["丁1"])

    def test_every_ref_still_points_to_same_paragraphs(self):
        before = logic.collect_refs(self.arts)
        new = logic.split_articles(self.arts, 2, 2)
        after = logic.collect_refs(new)
        self.assertEqual(len(before), len(after))
        for (_, r0), (_, r1) in zip(before, after):
            self.assertEqual(resolve(self.arts, r0), resolve(new, r1))

    def test_invalid_boundary(self):
        with self.assertRaises(ValueError):
            logic.split_articles(self.arts, 2, 3)  # 第2条只有3段，不能在第3段后拆
        with self.assertRaises(ValueError):
            logic.split_articles(self.arts, 1, 2)  # 第1条只有2段
        with self.assertRaises(ValueError):
            logic.split_articles(self.arts, 9, 1)  # 没有第9条


class MergeArticlesTest(unittest.TestCase):
    def test_merge_and_renumber(self):
        arts = [
            ["甲 见[2-3]"],
            ["乙1", "乙2"],
            ["丙 见[4]"],
            ["丁"],
        ]
        new = logic.merge_articles(arts, 2)
        self.assertEqual(len(new), 3)
        self.assertEqual(new[0], ["甲 见[2]"])
        self.assertEqual(new[1], ["乙1", "乙2", "丙 见[3]"])
        self.assertEqual(new[2], ["丁"])

    def test_merge_preserves_targets(self):
        arts = [
            ["甲 见[2-3]", "甲二 见[1-4]"],
            ["乙"],
            ["丙"],
            ["丁 见[1]"],
        ]
        before = logic.collect_refs(arts)
        new = logic.merge_articles(arts, 2)
        after = logic.collect_refs(new)
        self.assertEqual(len(before), len(after))
        for (_, r0), (_, r1) in zip(before, after):
            self.assertEqual(resolve(arts, r0), resolve(new, r1))

    def test_merge_with_conflict_raises(self):
        arts = [["甲 见[2]"], ["乙"], ["丙"]]
        with self.assertRaises(ValueError):
            logic.merge_articles(arts, 2)

    def test_merge_last_article_raises(self):
        with self.assertRaises(ValueError):
            logic.merge_articles([["甲"], ["乙"]], 2)


class RewriteTextTest(unittest.TestCase):
    def test_rewrite(self):
        text = "见[2]与[3-4]，保留[非引用]。"
        out = logic.rewrite_text(text, lambda a, b: (a + 10, b + 10))
        self.assertEqual(out, "见[12]与[13-14]，保留[非引用]。")


class ParseChapterTest(unittest.TestCase):
    def test_basic(self):
        raw = (
            "\n第1条 总则，适用[2]。\n"
            "本条规定范围。\n"
            "\n"
            "第2条 操作要求。\n"
            "按[1-2]记录。\n"
        )
        arts = logic.parse_chapter(raw)
        self.assertEqual(
            arts,
            [["总则，适用[2]。", "本条规定范围。"], ["操作要求。", "按[1-2]记录。"]],
        )

    def test_head_on_own_line_and_colon(self):
        arts = logic.parse_chapter("第1条\n第一段。\n第2条：首段。\n")
        self.assertEqual(arts, [["第一段。"], ["首段。"]])

    def test_paragraph_before_any_article(self):
        with self.assertRaises(ValueError):
            logic.parse_chapter("没有条头的段。")

    def test_non_sequential_article_numbers(self):
        with self.assertRaises(ValueError):
            logic.parse_chapter("第1条 甲。\n第3条 乙。")

    def test_article_without_paragraph(self):
        with self.assertRaises(ValueError):
            logic.parse_chapter("第1条\n第2条 乙。")

    def test_empty(self):
        with self.assertRaises(ValueError):
            logic.parse_chapter("  \n ")

    def test_ref_out_of_range(self):
        with self.assertRaises(ValueError):
            logic.parse_chapter("第1条 见[2]。")

    def test_ref_reversed_range(self):
        with self.assertRaises(ValueError):
            logic.parse_chapter("第1条 见[1]。\n第2条 见[2-1]。")


if __name__ == "__main__":
    unittest.main()
