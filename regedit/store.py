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

-- 签发稿：常规版 / 临时版均为签发时刻对现稿条段与引用的不可变快照
CREATE TABLE IF NOT EXISTS signed_version (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter_id INTEGER NOT NULL REFERENCES chapter(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('regular', 'temporary')),
    signed_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    -- 临时版排期：[start_at, end_at)，含起点、不含终点；常规版为 NULL
    start_at TEXT,
    end_at TEXT,
    -- 临时版撤回后置 1，快照与已领用记录保留；常规版恒为 0
    withdrawn INTEGER NOT NULL DEFAULT 0
);
-- 每章至多一份在排（未撤回）的临时版
CREATE UNIQUE INDEX IF NOT EXISTS one_active_temporary_per_chapter
    ON signed_version (chapter_id)
    WHERE kind = 'temporary' AND withdrawn = 0;
CREATE INDEX IF NOT EXISTS signed_version_chapter_idx
    ON signed_version (chapter_id, kind);

CREATE TABLE IF NOT EXISTS version_article (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL REFERENCES signed_version(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    UNIQUE (version_id, seq)
);
CREATE TABLE IF NOT EXISTS version_paragraph (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_article_id INTEGER NOT NULL REFERENCES version_article(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    text TEXT NOT NULL,
    UNIQUE (version_article_id, seq)
);

-- 班组领用：同章同一开工时间只记一份，入账后版本号不再随排期变化
CREATE TABLE IF NOT EXISTS checkout (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter_id INTEGER NOT NULL REFERENCES chapter(id) ON DELETE CASCADE,
    start_at TEXT NOT NULL,
    version_id INTEGER NOT NULL REFERENCES signed_version(id),
    checked_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (chapter_id, start_at)
);
CREATE INDEX IF NOT EXISTS checkout_chapter_idx ON checkout (chapter_id);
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


# ---------- 签发稿（不可变快照） ----------

def insert_snapshot(
    conn: sqlite3.Connection,
    cid: int,
    kind: str,
    articles: list[list[str]],
    start_at: str | None = None,
    end_at: str | None = None,
) -> int:
    """把一份 条 -> 段 结构存为签发快照，返回版本 id。"""
    with conn:
        cur = conn.execute(
            "INSERT INTO signed_version (chapter_id, kind, start_at, end_at) "
            "VALUES (?, ?, ?, ?)",
            (cid, kind, start_at, end_at),
        )
        vid = cur.lastrowid
        for ai, paras in enumerate(articles, 1):
            acur = conn.execute(
                "INSERT INTO version_article (version_id, seq) VALUES (?, ?)",
                (vid, ai),
            )
            va_id = acur.lastrowid
            for pi, text in enumerate(paras, 1):
                conn.execute(
                    "INSERT INTO version_paragraph (version_article_id, seq, text) "
                    "VALUES (?, ?, ?)",
                    (va_id, pi, text),
                )
    return vid


def fetch_version(conn: sqlite3.Connection, vid: int) -> dict | None:
    """读取一个签发版本的元数据与快照全文。"""
    row = conn.execute(
        "SELECT id, chapter_id, kind, signed_at, start_at, end_at, withdrawn "
        "FROM signed_version WHERE id = ?",
        (vid,),
    ).fetchone()
    if row is None:
        return None
    arts = conn.execute(
        "SELECT id, seq FROM version_article WHERE version_id = ? ORDER BY seq",
        (vid,),
    ).fetchall()
    articles = []
    for a in arts:
        paras = conn.execute(
            "SELECT seq, text FROM version_paragraph WHERE version_article_id = ? "
            "ORDER BY seq",
            (a["id"],),
        ).fetchall()
        articles.append(
            {"seq": a["seq"], "paras": [{"seq": p["seq"], "text": p["text"]} for p in paras]}
        )
    return {
        "id": row["id"],
        "chapter_id": row["chapter_id"],
        "kind": row["kind"],
        "signed_at": row["signed_at"],
        "start_at": row["start_at"],
        "end_at": row["end_at"],
        "withdrawn": bool(row["withdrawn"]),
        "articles": articles,
    }


def version_as_lists(version: dict) -> list[list[str]]:
    """把 fetch_version 的结果转成 条 -> 段正文 的二维列表。"""
    return [[p["text"] for p in a["paras"]] for a in version["articles"]]


def latest_regular_version(conn: sqlite3.Connection, cid: int) -> dict | None:
    """章内最新一份常规版（按签发顺序取 id 最大者）。"""
    row = conn.execute(
        "SELECT id FROM signed_version WHERE chapter_id = ? AND kind = 'regular' "
        "ORDER BY id DESC LIMIT 1",
        (cid,),
    ).fetchone()
    return fetch_version(conn, row["id"]) if row else None


def active_temporary_version(conn: sqlite3.Connection, cid: int) -> dict | None:
    """章内唯一一份在排（未撤回）的临时版；没有则 None。"""
    row = conn.execute(
        "SELECT id FROM signed_version WHERE chapter_id = ? AND kind = 'temporary' "
        "AND withdrawn = 0 ORDER BY id DESC LIMIT 1",
        (cid,),
    ).fetchone()
    return fetch_version(conn, row["id"]) if row else None


def list_versions(conn: sqlite3.Connection, cid: int) -> list[dict]:
    """列出一章的全部签发版本（不含快照全文），新的在前。"""
    rows = conn.execute(
        "SELECT id, chapter_id, kind, signed_at, start_at, end_at, withdrawn "
        "FROM signed_version WHERE chapter_id = ? ORDER BY id DESC",
        (cid,),
    ).fetchall()
    return [dict(r) | {"withdrawn": bool(r["withdrawn"])} for r in rows]


def reschedule_temporary(
    conn: sqlite3.Connection, vid: int, start_at: str, end_at: str
) -> None:
    """临时版改期：只改排期，不动快照；立即生效，无需班组确认。"""
    with conn:
        conn.execute(
            "UPDATE signed_version SET start_at = ?, end_at = ? "
            "WHERE id = ? AND kind = 'temporary' AND withdrawn = 0",
            (start_at, end_at, vid),
        )


def withdraw_temporary(conn: sqlite3.Connection, vid: int) -> None:
    """撤回临时版：快照与已领用记录保留，之后不再适用。"""
    with conn:
        conn.execute(
            "UPDATE signed_version SET withdrawn = 1 "
            "WHERE id = ? AND kind = 'temporary' AND withdrawn = 0",
            (vid,),
        )


# ---------- 班组领用 ----------

def insert_checkout(
    conn: sqlite3.Connection, cid: int, start_at: str, vid: int
) -> tuple[int, bool]:
    """登记领用。同章同一开工时间已存在则返回 (既有领用 id, False)，不重复入账。

    由数据库 UNIQUE(chapter_id, start_at) 兜底并发：两边同时提交时，
    只有一笔能插入，另一笔取回首次入账的记录。
    """
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO checkout (chapter_id, start_at, version_id) VALUES (?, ?, ?)",
                (cid, start_at, vid),
            )
            return cur.lastrowid, True
    except sqlite3.IntegrityError:
        row = conn.execute(
            "SELECT id FROM checkout WHERE chapter_id = ? AND start_at = ?",
            (cid, start_at),
        ).fetchone()
        return row["id"], False


def fetch_checkout_by_start(conn: sqlite3.Connection, cid: int, start_at: str) -> dict | None:
    """按章 + 开工时间取回领用记录（含当时入账的版本 id）。"""
    row = conn.execute(
        "SELECT id, chapter_id, start_at, version_id, checked_at FROM checkout "
        "WHERE chapter_id = ? AND start_at = ?",
        (cid, start_at),
    ).fetchone()
    return dict(row) if row else None


def list_checkouts(conn: sqlite3.Connection, cid: int) -> list[dict]:
    rows = conn.execute(
        "SELECT co.id, co.start_at, co.checked_at, co.version_id, sv.kind "
        "FROM checkout co JOIN signed_version sv ON sv.id = co.version_id "
        "WHERE co.chapter_id = ? ORDER BY co.id DESC",
        (cid,),
    ).fetchall()
    return [dict(r) for r in rows]
