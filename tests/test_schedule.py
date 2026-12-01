"""排期与适用稿判定自测：时间归一化、半开窗口、适用版本选择。

运行：python3 -m unittest discover -s tests -t . -v
"""
import unittest

from regedit import schedule


class ParseDtTest(unittest.TestCase):
    def test_datetime_local_format(self):
        self.assertEqual(
            schedule.parse_dt("2026-12-01T08:30"), "2026-12-01 08:30"
        )

    def test_normalized_format(self):
        self.assertEqual(
            schedule.parse_dt("2026-12-01 08:30"), "2026-12-01 08:30"
        )

    def test_seconds_are_truncated_to_minute(self):
        self.assertEqual(
            schedule.parse_dt("2026-12-01 08:30:45"), "2026-12-01 08:30"
        )

    def test_empty_and_garbage(self):
        with self.assertRaises(ValueError):
            schedule.parse_dt("", "开工时间")
        with self.assertRaises(ValueError):
            schedule.parse_dt("下周一八点", "开工时间")
        with self.assertRaises(ValueError):
            schedule.parse_dt("2026-13-40 99:99", "开工时间")


class WindowTest(unittest.TestCase):
    START = "2026-12-01 08:00"
    END = "2026-12-01 20:00"

    def test_half_open_includes_start_excludes_end(self):
        self.assertTrue(schedule.in_window(self.START, self.END, "2026-12-01 08:00"))
        self.assertTrue(schedule.in_window(self.START, self.END, "2026-12-01 12:00"))
        self.assertFalse(schedule.in_window(self.START, self.END, "2026-12-01 20:00"))

    def test_outside_window(self):
        self.assertFalse(schedule.in_window(self.START, self.END, "2026-12-01 07:59"))
        self.assertFalse(schedule.in_window(self.START, self.END, "2026-12-02 08:00"))

    def test_validate_window(self):
        schedule.validate_window("2026-12-01 08:00", "2026-12-01 20:00")
        with self.assertRaises(ValueError):
            schedule.validate_window("2026-12-01 20:00", "2026-12-01 08:00")
        with self.assertRaises(ValueError):
            schedule.validate_window("2026-12-01 08:00", "2026-12-01 08:00")


class PickApplicableTest(unittest.TestCase):
    TEMP = {"id": 7, "start_at": "2026-12-01 08:00", "end_at": "2026-12-01 20:00"}

    def test_inside_window_picks_temporary(self):
        # 含起点
        self.assertEqual(
            schedule.pick_applicable("2026-12-01 08:00", 3, self.TEMP), 7
        )

    def test_end_moment_falls_back_to_regular(self):
        # 不含终点
        self.assertEqual(
            schedule.pick_applicable("2026-12-01 20:00", 3, self.TEMP), 3
        )

    def test_outside_window_picks_regular(self):
        self.assertEqual(
            schedule.pick_applicable("2026-12-02 08:00", 3, self.TEMP), 3
        )

    def test_no_temporary_picks_regular(self):
        self.assertEqual(schedule.pick_applicable("2026-12-01 09:00", 5, None), 5)

    def test_nothing_signed(self):
        self.assertIsNone(schedule.pick_applicable("2026-12-01 09:00", None, None))
        # 窗口内即便没有常规版，也能用临时版
        self.assertEqual(
            schedule.pick_applicable("2026-12-01 09:00", None, self.TEMP), 7
        )


if __name__ == "__main__":
    unittest.main()
