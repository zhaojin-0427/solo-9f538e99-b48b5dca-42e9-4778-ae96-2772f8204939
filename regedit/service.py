"""业务操作层：录入、拆条、并条（含退回），以及签发、排期与班组领用。不依赖 Flask。"""
from __future__ import annotations

import sqlite3

from . import logic, schedule, store


def enter_chapter(conn: sqlite3.Connection, title: str, raw_text: str) -> int:
    """录入一章并保存为现稿，返回章 id。格式或引用有误抛 ValueError。"""
    title = (title or "").strip()
    if not title:
        raise ValueError("请填写章标题")
    articles = logic.parse_chapter(raw_text)
    return store.insert_chapter(conn, title, articles)


def split_article(conn: sqlite3.Connection, cid: int, k: int, after: int) -> str:
    """把第 k 条在第 after 段后拆成两条，落库并返回操作说明。"""
    chapter = store.fetch_chapter(conn, cid)
    if chapter is None:
        raise ValueError("章不存在")
    articles = store.chapter_as_lists(chapter)
    new = logic.split_articles(articles, k, after)
    store.replace_articles(conn, cid, new)
    return f"已把第 {k} 条在第 {after} 段后拆为第 {k}、{k + 1} 两条，全文已重新编号。"


def merge_articles(conn: sqlite3.Connection, cid: int, k: int) -> tuple[bool, list[str]]:
    """把第 k、k+1 条并为一条。

    返回 (是否已改稿, 消息列表)。
    若并条会扩大某处引用的范围，则不改动现稿（退回改稿），
    消息中逐条列出受影响引用的出处。
    """
    chapter = store.fetch_chapter(conn, cid)
    if chapter is None:
        raise ValueError("章不存在")
    articles = store.chapter_as_lists(chapter)
    n = len(articles)
    if not 1 <= k < n:
        raise ValueError(f"第 {k} 条没有下一条可并（本章共 {n} 条）")
    bad = logic.merge_conflicts(articles, k)
    if bad:
        msgs = [f"并第 {k}、{k + 1} 条会扩大以下引用的范围，已退回改稿，现稿不变："]
        msgs += [f"{loc}的引用 {ref}" for loc, ref in bad]
        return False, msgs
    new = logic.merge_articles(articles, k)
    store.replace_articles(conn, cid, new)
    return True, [f"已把第 {k}、{k + 1} 条并为第 {k} 条，全文已重新编号。"]


# ---------- 签发：常规版 / 临时版（保留签发时刻的条段与引用） ----------

def _current_articles(conn: sqlite3.Connection, cid: int) -> list[list[str]]:
    chapter = store.fetch_chapter(conn, cid)
    if chapter is None:
        raise ValueError("章不存在")
    return store.chapter_as_lists(chapter)


def sign_regular(conn: sqlite3.Connection, cid: int) -> int:
    """把当前现稿签为常规版，保留此刻的条段与引用，返回版本 id。"""
    articles = _current_articles(conn, cid)
    return store.insert_snapshot(conn, cid, "regular", articles)


def sign_temporary(conn: sqlite3.Connection, cid: int, start_raw: str, end_raw: str) -> int:
    """把当前现稿签为该章唯一的临时版并填写排期，返回版本 id。

    每章只排一份临时版：已有未撤回临时版时拒绝；排期须起点早于终点。
    """
    start_at = schedule.parse_dt(start_raw, "起始时间")
    end_at = schedule.parse_dt(end_raw, "结束时间")
    schedule.validate_window(start_at, end_at)
    if store.active_temporary_version(conn, cid) is not None:
        raise ValueError("本章已有在排临时版，请先改期或撤回后再签发")
    articles = _current_articles(conn, cid)
    try:
        return store.insert_snapshot(
            conn, cid, "temporary", articles, start_at=start_at, end_at=end_at
        )
    except sqlite3.IntegrityError:
        # 并发下两份临时版同时插入：部分唯一索引只放行一份
        raise ValueError("本章已有在排临时版，每章只排一份临时版")


def reschedule_temporary(
    conn: sqlite3.Connection, vid: int, start_raw: str, end_raw: str
) -> None:
    """临时版改期：只改起止时间，快照与已领用记录不变；立即生效，无需班组确认。"""
    start_at = schedule.parse_dt(start_raw, "起始时间")
    end_at = schedule.parse_dt(end_raw, "结束时间")
    schedule.validate_window(start_at, end_at)
    version = store.fetch_version(conn, vid)
    if version is None or version["kind"] != "temporary":
        raise ValueError("临时版不存在")
    if version["withdrawn"]:
        raise ValueError("该临时版已撤回，不能改期")
    store.reschedule_temporary(conn, vid, start_at, end_at)


def withdraw_temporary(conn: sqlite3.Connection, vid: int) -> None:
    """撤回临时版：立即生效，无需班组确认；快照与已领用记录保留。"""
    version = store.fetch_version(conn, vid)
    if version is None or version["kind"] != "temporary":
        raise ValueError("临时版不存在")
    if version["withdrawn"]:
        raise ValueError("该临时版已撤回")
    store.withdraw_temporary(conn, vid)


# ---------- 班组预览与领用 ----------

def applicable_version(conn: sqlite3.Connection, cid: int, moment: str) -> dict | None:
    """某开工时刻当前适用的签发稿（含快照全文）；无任何适用稿时 None。"""
    regular = store.latest_regular_version(conn, cid)
    temporary = store.active_temporary_version(conn, cid)
    vid = schedule.pick_applicable(
        moment,
        regular["id"] if regular else None,
        temporary,
    )
    if vid is None:
        return None
    return store.fetch_version(conn, vid)


def preview(conn: sqlite3.Connection, cid: int, start_raw: str) -> dict:
    """班组填开工时间后的预览：返回归一化时间、适用稿与既有领用情况。"""
    moment = schedule.parse_dt(start_raw, "开工时间")
    existing = store.fetch_checkout_by_start(conn, cid, moment)
    applicable = applicable_version(conn, cid, moment)
    return {
        "start_at": moment,
        "applicable": applicable,
        "existing": existing,
    }


def confirm_checkout(conn: sqlite3.Connection, cid: int, start_raw: str) -> dict:
    """班组确认领用。

    以确认时刻重新判定适用稿，不采信页面上的旧版本号：
    - 首次确认：只要预览稿仍适用（即当前适用稿仍是它）就记领用，哪怕排期变过；
    - 适用稿已换：不记新领用，返回新适用稿，等班组重新确认；
    - 同章同一开工时间只领一份：重复确认或重启后都取回首次入账的全文。
    两边同时提交时由 UNIQUE(chapter_id, start_at) 兜底，按首次入账的稿件判定。
    """
    moment = schedule.parse_dt(start_raw, "开工时间")
    existing = store.fetch_checkout_by_start(conn, cid, moment)
    if existing is not None:
        version = store.fetch_version(conn, existing["version_id"])
        return {
            "start_at": moment,
            "recorded": True,
            "created": False,
            "version": version,
        }
    applicable = applicable_version(conn, cid, moment)
    if applicable is None:
        raise ValueError("该章尚未签发常规版，且开工时间不在任何临时版排期内，无适用稿")
    _, created = store.insert_checkout(conn, cid, moment, applicable["id"])
    version = store.fetch_version(conn, applicable["id"])
    return {
        "start_at": moment,
        "recorded": True,
        "created": created,
        "version": version,
    }
