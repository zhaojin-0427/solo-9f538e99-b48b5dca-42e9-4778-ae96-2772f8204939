"""Flask 路由层端到端冒烟：签发 -> 预览 -> 领用 -> 撤回 -> 取回全文。

运行：python3 -m unittest discover -s tests -t . -v
"""
import os
import tempfile
import unittest

from regedit import store, web


class WebFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "web.db")
        self.app = web.create_app({"TESTING": True, "DATABASE": self.db})
        self.client = self.app.test_client()
        resp = self.client.post(
            "/chapters/new",
            data={
                "title": "第一章 总则",
                "body": "第1条 总则 见[2]。\n第2条 操作要求。\n第3条 附则。\n",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.cid = store.list_chapters(
            store.connect(self.db)
        )[0]["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_flow_normal_checkout(self):
        # 1) 签常规版 + 临时版
        r = self.client.post(f"/chapters/{self.cid}/sign/regular", follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        r = self.client.post(
            f"/chapters/{self.cid}/sign/temporary",
            data={"start": "2026-12-01T08:00", "end": "2026-12-01T20:00"},
            follow_redirects=True,
        )
        self.assertEqual(r.status_code, 200)
        body = r.get_data(as_text=True)
        self.assertIn("已签为临时版", body)

        # 2) 第二份临时版被拒
        r = self.client.post(
            f"/chapters/{self.cid}/sign/temporary",
            data={"start": "2026-12-02T08:00", "end": "2026-12-02T20:00"},
            follow_redirects=True,
        )
        self.assertIn("已有在排临时版", r.get_data(as_text=True))

        # 3) 窗口外预览常规版
        r = self.client.get(f"/chapters/{self.cid}?start=2026-12-01 21:00")
        self.assertIn("常规版", r.get_data(as_text=True))
        # 窗口内（含起点）预览临时版
        r = self.client.get(f"/chapters/{self.cid}?start=2026-12-01 08:00")
        text = r.get_data(as_text=True)
        self.assertIn("临时版", text)
        self.assertIn("确认领用此稿", text)

        # 4) 确认领用（窗口外时刻 -> 常规版）
        r = self.client.post(
            f"/chapters/{self.cid}/checkout/confirm",
            data={"start": "2026-12-01 21:00"},
            follow_redirects=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertIn("已记领用", r.get_data(as_text=True))

        # 5) 重复确认只领一份，取回首次入账全文
        r = self.client.post(
            f"/chapters/{self.cid}/checkout/confirm",
            data={"start": "2026-12-01T21:00"},
            follow_redirects=True,
        )
        self.assertIn("只领一份", r.get_data(as_text=True))
        r = self.client.get(f"/chapters/{self.cid}/checkout?start=2026-12-01 21:00")
        self.assertIn("领用稿", r.get_data(as_text=True))
        # 全文内容仍在（引用标记会被 <mark> 高亮包裹，这里核对条段正文）
        self.assertIn("操作要求。", r.get_data(as_text=True))
        self.assertIn("领用稿", r.get_data(as_text=True))

    def test_preview_then_withdraw_flow(self):
        self.client.post(f"/chapters/{self.cid}/sign/regular")
        r = self.client.post(
            f"/chapters/{self.cid}/sign/temporary",
            data={"start": "2026-12-01T08:00", "end": "2026-12-01T20:00"},
            follow_redirects=True,
        )
        conn = store.connect(self.db)
        temp_id = store.active_temporary_version(conn, self.cid)["id"]
        conn.close()

        # 班组先预览到临时版
        r = self.client.get(f"/chapters/{self.cid}?start=2026-12-01 09:00")
        self.assertIn("临时版", r.get_data(as_text=True))

        # 编校员撤回，无需班组确认
        r = self.client.post(f"/versions/{temp_id}/withdraw", follow_redirects=True)
        self.assertIn("已撤回", r.get_data(as_text=True))

        # 同一开工时间再预览，变为常规版
        r = self.client.get(f"/chapters/{self.cid}?start=2026-12-01 09:00")
        text = r.get_data(as_text=True)
        self.assertIn("常规版", text)
        self.assertNotIn("当前适用：<strong>临时版", text)

        # 确认后入账常规版
        r = self.client.post(
            f"/chapters/{self.cid}/checkout/confirm",
            data={"start": "2026-12-01 09:00"},
            follow_redirects=True,
        )
        self.assertIn("已记领用", r.get_data(as_text=True))
        conn = store.connect(self.db)
        record = store.fetch_checkout_by_start(conn, self.cid, "2026-12-01 09:00")
        regular_id = store.latest_regular_version(conn, self.cid)["id"]
        self.assertEqual(record["version_id"], regular_id)
        conn.close()

    def test_reschedule_shifts_preview_without_confirmation(self):
        self.client.post(f"/chapters/{self.cid}/sign/regular")
        r = self.client.post(
            f"/chapters/{self.cid}/sign/temporary",
            data={"start": "2026-12-01T08:00", "end": "2026-12-01T20:00"},
            follow_redirects=True,
        )
        conn = store.connect(self.db)
        temp_id = store.active_temporary_version(conn, self.cid)["id"]
        conn.close()

        # 终点 20:00 原本不含 -> 常规版
        r = self.client.get(f"/chapters/{self.cid}?start=2026-12-01 20:00")
        self.assertIn("常规版", r.get_data(as_text=True))

        # 改期延长到 22:00，立即生效
        r = self.client.post(
            f"/versions/{temp_id}/reschedule",
            data={"start": "2026-12-01T08:00", "end": "2026-12-01T22:00"},
            follow_redirects=True,
        )
        self.assertIn("已改期", r.get_data(as_text=True))
        r = self.client.get(f"/chapters/{self.cid}?start=2026-12-01 20:00")
        self.assertIn("临时版", r.get_data(as_text=True))

    def test_bad_datetime_input_flashes_error(self):
        r = self.client.get(f"/chapters/{self.cid}?start=not-a-time")
        self.assertEqual(r.status_code, 200)
        self.assertIn("开工时间格式无效", r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
