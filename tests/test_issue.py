"""签发 / 排期 / 班组领用业务自测（service + store，临时 SQLite 库）。

覆盖：
- 常规版、临时版签发快照保留当时条段与引用，改稿不影响已签发版本；
- 每章只排一份临时版、改期、撤回；
- 开工落在排期内（含起点不含终点）预览临时版，其余班次预览常规版；
- 首次确认即记领用（哪怕排期变过）；适用稿已换则显示新稿，重新确认后才记；
- 改期 / 撤回无需班组确认；同章同一开工时间只领一份，可重复取回全文；
- 并发同时提交由唯一约束兜底，按首次入账版本判定。

运行：python3 -m unittest discover -s tests -t . -v
"""
import os
import tempfile
import threading
import unittest

from regedit import service, store

RAW_A = (
    "第1条 总则 见[2]。\n"
    "第2条 操作要求。\n"
    "第二段 见[1]。\n"
    "第3条 附则。\n"
)


class IssueTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self.conn = store.connect(self.path)
        store.init_schema(self.conn)
        self.cid = service.enter_chapter(self.conn, "第一章 总则", RAW_A)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def current_lists(self):
        return store.chapter_as_lists(store.fetch_chapter(self.conn, self.cid))


class SignSnapshotTest(IssueTestBase):
    def test_regular_snapshot_keeps_articles_and_refs(self):
        vid = service.sign_regular(self.conn, self.cid)
        version = store.fetch_version(self.conn, vid)
        self.assertEqual(version["kind"], "regular")
        self.assertEqual(store.version_as_lists(version), self.current_lists())
        self.assertIsNone(version["start_at"])

    def test_signed_snapshot_immune_to_later_edits(self):
        vid = service.sign_regular(self.conn, self.cid)
        before = store.version_as_lists(store.fetch_version(self.conn, vid))
        # 签发后再拆条：现稿变化，签发稿不变
        service.split_article(self.conn, self.cid, 2, 1)
        after = store.version_as_lists(store.fetch_version(self.conn, vid))
        self.assertEqual(before, after)
        self.assertNotEqual(before, self.current_lists())

    def test_new_regular_version_replaces_applicable_but_keeps_old_checkout(self):
        v1 = service.sign_regular(self.conn, self.cid)
        r = service.confirm_checkout(self.conn, self.cid, "2026-12-01 09:00")
        self.assertEqual(r["version"]["id"], v1)
        # 重新签发常规版
        service.split_article(self.conn, self.cid, 2, 1)
        v2 = service.sign_regular(self.conn, self.cid)
        self.assertNotEqual(v1, v2)
        # 新班次预览到新常规版
        pv = service.preview(self.conn, self.cid, "2026-12-02 09:00")
        self.assertEqual(pv["applicable"]["id"], v2)
        # 旧领用记录仍取回旧版全文
        record = store.fetch_checkout_by_start(self.conn, self.cid, "2026-12-01 09:00")
        self.assertEqual(record["version_id"], v1)


class TemporaryVersionTest(IssueTestBase):
    def test_only_one_active_temporary_per_chapter(self):
        service.sign_temporary(
            self.conn, self.cid, "2026-12-01 08:00", "2026-12-01 20:00"
        )
        with self.assertRaises(ValueError):
            service.sign_temporary(
                self.conn, self.cid, "2026-12-03 08:00", "2026-12-03 20:00"
            )
        # 撤回后可再签
        temp = store.active_temporary_version(self.conn, self.cid)
        service.withdraw_temporary(self.conn, temp["id"])
        vid2 = service.sign_temporary(
            self.conn, self.cid, "2026-12-03 08:00", "2026-12-03 20:00"
        )
        self.assertEqual(store.active_temporary_version(self.conn, self.cid)["id"], vid2)

    def test_invalid_window_rejected(self):
        with self.assertRaises(ValueError):
            service.sign_temporary(
                self.conn, self.cid, "2026-12-01 20:00", "2026-12-01 08:00"
            )
        with self.assertRaises(ValueError):
            service.sign_temporary(
                self.conn, self.cid, "2026-12-01 08:00", "2026-12-01 08:00"
            )
        self.assertIsNone(store.active_temporary_version(self.conn, self.cid))

    def test_reschedule_takes_effect_immediately(self):
        vid = service.sign_temporary(
            self.conn, self.cid, "2026-12-01 08:00", "2026-12-01 20:00"
        )
        # 改期把 21:00 纳入窗口（原终点 20:00 不含）
        service.reschedule_temporary(
            self.conn, vid, "2026-12-01 08:00", "2026-12-01 22:00"
        )
        pv = service.preview(self.conn, self.cid, "2026-12-01 21:00")
        self.assertEqual(pv["applicable"]["id"], vid)

    def test_withdraw_restores_regular_preview(self):
        regular = service.sign_regular(self.conn, self.cid)
        temp = service.sign_temporary(
            self.conn, self.cid, "2026-12-01 08:00", "2026-12-01 20:00"
        )
        self.assertEqual(
            service.preview(self.conn, self.cid, "2026-12-01 09:00")["applicable"]["id"],
            temp,
        )
        service.withdraw_temporary(self.conn, temp)
        self.assertEqual(
            service.preview(self.conn, self.cid, "2026-12-01 09:00")["applicable"]["id"],
            regular,
        )
        # 撤回后快照仍可读
        self.assertTrue(store.fetch_version(self.conn, temp)["withdrawn"])

    def test_cannot_reschedule_or_withdraw_twice(self):
        vid = service.sign_temporary(
            self.conn, self.cid, "2026-12-01 08:00", "2026-12-01 20:00"
        )
        service.withdraw_temporary(self.conn, vid)
        with self.assertRaises(ValueError):
            service.withdraw_temporary(self.conn, vid)
        with self.assertRaises(ValueError):
            service.reschedule_temporary(
                self.conn, vid, "2026-12-01 08:00", "2026-12-01 22:00"
            )


class PreviewCheckoutTest(IssueTestBase):
    def setUp(self):
        super().setUp()
        self.regular = service.sign_regular(self.conn, self.cid)
        self.temp = service.sign_temporary(
            self.conn, self.cid, "2026-12-01 08:00", "2026-12-01 20:00"
        )

    def test_window_includes_start_excludes_end(self):
        inside_start = service.preview(self.conn, self.cid, "2026-12-01T08:00")
        self.assertEqual(inside_start["applicable"]["id"], self.temp)
        at_end = service.preview(self.conn, self.cid, "2026-12-01 20:00")
        self.assertEqual(at_end["applicable"]["id"], self.regular)
        outside = service.preview(self.conn, self.cid, "2026-12-01 07:59")
        self.assertEqual(outside["applicable"]["id"], self.regular)

    def test_first_confirm_records_even_after_schedule_change(self):
        # 先预览到临时版
        pv = service.preview(self.conn, self.cid, "2026-12-01 09:00")
        self.assertEqual(pv["applicable"]["id"], self.temp)
        # 班组确认前，编校员改期把该时刻移出窗口
        service.reschedule_temporary(
            self.conn, self.temp, "2026-12-01 10:00", "2026-12-01 20:00"
        )
        # 预览稿（临时版）已不再适用 -> 页面显示新稿（常规版）
        pv2 = service.preview(self.conn, self.cid, "2026-12-01 09:00")
        self.assertEqual(pv2["applicable"]["id"], self.regular)
        # 未重新确认前不记账
        self.assertIsNone(
            store.fetch_checkout_by_start(self.conn, self.cid, "2026-12-01 09:00")
        )
        # 班组按新稿重新确认后记常规版
        r = service.confirm_checkout(self.conn, self.cid, "2026-12-01 09:00")
        self.assertTrue(r["created"])
        self.assertEqual(r["version"]["id"], self.regular)

    def test_confirm_still_records_when_preview_version_remains_applicable(self):
        service.preview(self.conn, self.cid, "2026-12-01 09:00")
        # 排期变过（窗口收窄但仍覆盖 09:00），预览稿仍适用 -> 照样记临时版
        service.reschedule_temporary(
            self.conn, self.temp, "2026-12-01 08:30", "2026-12-01 18:00"
        )
        r = service.confirm_checkout(self.conn, self.cid, "2026-12-01 09:00")
        self.assertEqual(r["version"]["id"], self.temp)

    def test_same_chapter_and_start_checks_out_once(self):
        r1 = service.confirm_checkout(self.conn, self.cid, "2026-12-01 09:00")
        self.assertTrue(r1["created"])
        r2 = service.confirm_checkout(self.conn, self.cid, "2026-12-01T09:00")
        self.assertFalse(r2["created"])
        self.assertEqual(r2["version"]["id"], r1["version"]["id"])
        records = store.list_checkouts(self.conn, self.cid)
        self.assertEqual(len(records), 1)

    def test_restart_retrieves_full_text_of_first_checkout(self):
        service.confirm_checkout(self.conn, self.cid, "2026-12-01 09:00")
        record = store.fetch_checkout_by_start(self.conn, self.cid, "2026-12-01 09:00")
        full = store.fetch_version(self.conn, record["version_id"])
        # 取回的全文与签发快照逐条逐段一致
        self.assertEqual(
            store.version_as_lists(full),
            store.version_as_lists(store.fetch_version(self.conn, self.temp)),
        )

    def test_different_starts_are_separate_checkouts(self):
        service.confirm_checkout(self.conn, self.cid, "2026-12-01 09:00")  # 临时版
        service.confirm_checkout(self.conn, self.cid, "2026-12-01 21:00")  # 常规版
        records = {r["start_at"]: r for r in store.list_checkouts(self.conn, self.cid)}
        self.assertEqual(records["2026-12-01 09:00"]["version_id"], self.temp)
        self.assertEqual(records["2026-12-01 21:00"]["version_id"], self.regular)

    def test_withdraw_before_confirm_needs_no_team_acknowledgement(self):
        # 班组预览过临时版，但还没确认
        service.preview(self.conn, self.cid, "2026-12-01 09:00")
        # 编校员直接撤回，无需班组确认；班组再确认时入账常规版
        service.withdraw_temporary(self.conn, self.temp)
        r = service.confirm_checkout(self.conn, self.cid, "2026-12-01 09:00")
        self.assertEqual(r["version"]["id"], self.regular)


class NoApplicableVersionTest(IssueTestBase):
    def test_confirm_without_any_version_raises(self):
        with self.assertRaises(ValueError):
            service.confirm_checkout(self.conn, self.cid, "2026-12-01 09:00")
        pv = service.preview(self.conn, self.cid, "2026-12-01 09:00")
        self.assertIsNone(pv["applicable"])

    def test_temporary_only_covers_its_window(self):
        temp = service.sign_temporary(
            self.conn, self.cid, "2026-12-01 08:00", "2026-12-01 20:00"
        )
        self.assertEqual(
            service.preview(self.conn, self.cid, "2026-12-01 12:00")["applicable"]["id"],
            temp,
        )
        self.assertIsNone(
            service.preview(self.conn, self.cid, "2026-12-02 12:00")["applicable"]
        )


class ConcurrentCheckoutTest(IssueTestBase):
    def test_simultaneous_conflicts_resolve_to_first_record(self):
        service.sign_regular(self.conn, self.cid)
        start = "2026-12-01 09:00"
        errors = []

        def worker():
            # 每个线程用独立连接，模拟两边同时提交
            conn = store.connect(self.path)
            try:
                service.confirm_checkout(conn, self.cid, start)
            except Exception as exc:  # pragma: no cover - 仅用于暴露问题
                errors.append(exc)
            finally:
                conn.close()

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        records = store.list_checkouts(self.conn, self.cid)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["start_at"], start)


if __name__ == "__main__":
    unittest.main()
