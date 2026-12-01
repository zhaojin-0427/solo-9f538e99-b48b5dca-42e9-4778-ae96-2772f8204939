"""签发排期与适用稿判定（纯函数，不依赖 Flask / 数据库）。

约定：
- 时间统一归一化为 ``YYYY-MM-DD HH:MM`` 字符串（精确到分钟），可直接做字典序比较。
- 临时版排期是半开区间 ``[start_at, end_at)``：开工落在起点算临时版，落在终点不算。
- 某开工时刻的适用稿：在排临时版窗口内 -> 该临时版；否则 -> 最新常规版。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

NORMALIZED_FMT = "%Y-%m-%d %H:%M"
# 允许的录入格式（HTML datetime-local 给的是带 T 的形式）
ACCEPTED_FMTS = (
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
)


def parse_dt(value: str, field: str = "时间") -> str:
    """把用户输入解析并归一化为 ``YYYY-MM-DD HH:MM``；非法输入抛 ValueError。"""
    text = (value or "").strip()
    if not text:
        raise ValueError(f"请填写{field}")
    for fmt in ACCEPTED_FMTS:
        try:
            return datetime.strptime(text, fmt).strftime(NORMALIZED_FMT)
        except ValueError:
            continue
    raise ValueError(f"{field}格式无效：{text}（应为 年-月-日 时:分）")


def validate_window(start_at: str, end_at: str) -> None:
    """排期窗口必须满足 起点 < 终点（终点不含），否则抛 ValueError。"""
    if not (start_at < end_at):
        raise ValueError(f"排期起止时间无效：起点（{start_at}）必须早于终点（{end_at}）")


def in_window(start_at: str, end_at: str, moment: str) -> bool:
    """moment 是否落在半开区间 [start_at, end_at) 内（含起点、不含终点）。"""
    return start_at <= moment < end_at


def pick_applicable(
    moment: str,
    regular_version_id: Optional[int],
    temporary: Optional[dict],
) -> Optional[int]:
    """判定某开工时刻适用的版本 id。

    - temporary 为在排临时版（含 start_at/end_at 字段）；
    - moment 落在其窗口内 -> 临时版 id；
    - 否则 -> 最新常规版 id（尚未签发常规版时为 None）。
    """
    if temporary is not None and in_window(
        temporary["start_at"], temporary["end_at"], moment
    ):
        return temporary["id"]
    return regular_version_id
