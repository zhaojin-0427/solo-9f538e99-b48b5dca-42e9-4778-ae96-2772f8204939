"""业务操作层：录入、拆条、并条（含退回）。不依赖 Flask，便于自测。"""
from __future__ import annotations

import sqlite3

from . import logic, store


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
