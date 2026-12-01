"""SQLite 存取层：现稿的保存与读取。"""
from __future__ import annotations

import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS chapter (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS article (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter_id INTEGER NOT NULL REFERENCES chapter(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    UNIQUE (chapter_id, seq)
);
CREATE TABLE IF NOT EXISTS paragraph (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL REFERENCES article(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    text TEXT NOT NULL,
    UNIQUE (article_id, seq)
);
"""

DEFAULT_DB = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "regedit.db"
)


def db_path() -> str:
    """数据库文件路径：环境变量 REGEDIT_DB 优先，默认 <项目根>/data/regedit.db。"""
    return os.environ.get("REGEDIT_DB", DEFAULT_DB)


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def ensure_db(path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with connect(path) as conn:
        init_schema(conn)


def insert_chapter(conn: sqlite3.Connection, title: str, articles: list[list[str]]) -> int:
    """保存一章现稿，返回章 id。"""
    with conn:
        cur = conn.execute("INSERT INTO chapter (title) VALUES (?)", (title,))
        cid = cur.lastrowid
        _insert_articles(conn, cid, articles)
    return cid


def _insert_articles(conn: sqlite3.Connection, cid: int, articles: list[list[str]]) -> None:
    for ai, paras in enumerate(articles, 1):
        cur = conn.execute(
            "INSERT INTO article (chapter_id, seq) VALUES (?, ?)", (cid, ai)
        )
        aid = cur.lastrowid
        for pi, text in enumerate(paras, 1):
            conn.execute(
                "INSERT INTO paragraph (article_id, seq, text) VALUES (?, ?, ?)",
                (aid, pi, text),
            )


def replace_articles(conn: sqlite3.Connection, cid: int, articles: list[list[str]]) -> None:
    """整体重写一章的条文（改稿落库）。调用方须先完成全部校验。"""
    with conn:
        conn.execute("DELETE FROM article WHERE chapter_id = ?", (cid,))
        _insert_articles(conn, cid, articles)


def fetch_chapter(conn: sqlite3.Connection, cid: int) -> dict | None:
    row = conn.execute(
        "SELECT id, title, created_at FROM chapter WHERE id = ?", (cid,)
    ).fetchone()
    if row is None:
        return None
    arts = conn.execute(
        "SELECT id, seq FROM article WHERE chapter_id = ? ORDER BY seq", (cid,)
    ).fetchall()
    articles = []
    for a in arts:
        paras = conn.execute(
            "SELECT seq, text FROM paragraph WHERE article_id = ? ORDER BY seq",
            (a["id"],),
        ).fetchall()
        articles.append(
            {
                "seq": a["seq"],
                "paras": [{"seq": p["seq"], "text": p["text"]} for p in paras],
            }
        )
    return {
        "id": row["id"],
        "title": row["title"],
        "created_at": row["created_at"],
        "articles": articles,
    }


def list_chapters(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT c.id, c.title, c.created_at, COUNT(a.id) AS n_articles "
        "FROM chapter c LEFT JOIN article a ON a.chapter_id = c.id "
        "GROUP BY c.id ORDER BY c.id DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def chapter_as_lists(chapter: dict) -> list[list[str]]:
    """把 fetch_chapter 的结果转成 条 -> 段正文 的二维列表。"""
    return [[p["text"] for p in a["paras"]] for a in chapter["articles"]]
