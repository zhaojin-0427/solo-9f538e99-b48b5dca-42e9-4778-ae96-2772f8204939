"""规程改稿核心逻辑：条文结构、引用解析与重编号。

约定：
- 一章 = 若干条，条号 1..N（按顺序）。
- 一条 = 若干段，段号 1..M（条内按顺序）。
- 段正文中的 [n] 表示引用第 n 条，[n-m] 表示引用第 n 至 m 条（含端点）。
- 引用始终以“整条”为单位；拆条/并条只整体移动段，不改段内文字（引用编号除外）。

本模块不依赖 Flask 与数据库，便于自测。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

REF_RE = re.compile(r"\[(\d+)(?:-(\d+))?\]")
ARTICLE_HEAD_RE = re.compile(r"^第\s*(\d+)\s*条\s*[：:]?\s*(.*)$")


@dataclass(frozen=True)
class Ref:
    """一处引用：第 a 至 b 条（单条引用时 a == b）。"""

    a: int
    b: int

    def __str__(self) -> str:
        return format_ref(self.a, self.b)


def format_ref(a: int, b: int) -> str:
    return f"[{a}]" if a == b else f"[{a}-{b}]"


def find_refs(text: str) -> list[Ref]:
    """提取一段正文中的全部引用。"""
    refs: list[Ref] = []
    for m in REF_RE.finditer(text):
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) is not None else a
        refs.append(Ref(a, b))
    return refs


def collect_refs(articles: list[list[str]]) -> list[tuple[str, Ref]]:
    """汇总全章引用及其出处，出处形如“第3条第2段”。"""
    out: list[tuple[str, Ref]] = []
    for ai, paras in enumerate(articles, 1):
        for pi, text in enumerate(paras, 1):
            for ref in find_refs(text):
                out.append((f"第{ai}条第{pi}段", ref))
    return out


# ---------- 录入解析 ----------

def parse_chapter(raw: str) -> list[list[str]]:
    """把录入文本解析成 条 -> 段 的二维结构，并校验引用范围。

    格式：以“第N条”开头的行开始新的一条（条号须从 1 连续编号；
    冒号/空白后的文字作为首段），其余每个非空行是当前条的一段。
    解析失败抛 ValueError。
    """
    articles: list[list[str]] = []
    for lineno, rawline in enumerate(raw.splitlines(), 1):
        line = rawline.strip()
        if not line:
            continue
        m = ARTICLE_HEAD_RE.match(line)
        if m:
            no = int(m.group(1))
            if no != len(articles) + 1:
                raise ValueError(
                    f"第 {lineno} 行：条号不连续，应为第 {len(articles) + 1} 条，实为第 {no} 条"
                )
            articles.append([])
            rest = m.group(2).strip()
            if rest:
                articles[-1].append(rest)
        else:
            if not articles:
                raise ValueError(f"第 {lineno} 行：段正文须出现在“第N条”行之后")
            articles[-1].append(line)
    if not articles:
        raise ValueError("未录入任何条文")
    for i, paras in enumerate(articles, 1):
        if not paras:
            raise ValueError(f"第 {i} 条没有正文段")
    validate_refs(articles)
    return articles


def validate_refs(articles: list[list[str]]) -> None:
    """每处引用须满足 1 <= a <= b <= 条数，否则抛 ValueError。"""
    n = len(articles)
    for loc, ref in collect_refs(articles):
        if not (1 <= ref.a <= ref.b <= n):
            raise ValueError(f"{loc}的引用 {ref} 超出范围（本章共 {n} 条）")


# ---------- 拆条 ----------

def map_ref_split(a: int, b: int, k: int) -> tuple[int, int]:
    """第 k 条拆为第 k、k+1 两条后，引用 [a,b] 的新编号。

    - 引用在被拆条之前：不变；
    - 引用在被拆条之后：整体后移一条；
    - 引用覆盖被拆的第 k 条（含 [k] 本身）：下界不变、上界 +1，
      即引用整条的地方改引拆出的两条，保证仍指向原来那几段。
    """
    if b < k:
        return a, b
    if a > k:
        return a + 1, b + 1
    return a, b + 1


def split_articles(articles: list[list[str]], k: int, after: int) -> list[list[str]]:
    """把第 k 条在第 after 段之后拆成两条，并重写全章引用编号。

    k、after 均从 1 起；要求 1 <= k <= 条数 且 1 <= after < 第 k 条段数。
    返回新的 条 -> 段 结构。
    """
    n = len(articles)
    if not 1 <= k <= n:
        raise ValueError(f"没有第 {k} 条（本章共 {n} 条）")
    m = len(articles[k - 1])
    if not 1 <= after < m:
        raise ValueError(f"第 {k} 条共 {m} 段，只能在第 1 至第 {m - 1} 段之后拆分")
    new: list[list[str]] = []
    for i, paras in enumerate(articles, 1):
        if i == k:
            new.append(list(paras[:after]))
            new.append(list(paras[after:]))
        else:
            new.append(list(paras))
    return rewrite_all(new, lambda a, b: map_ref_split(a, b, k))


# ---------- 并条 ----------

def map_ref_merge(a: int, b: int, k: int) -> tuple[int, int]:
    """第 k、k+1 条并为第 k 条后，引用 [a,b] 的新编号。

    仅当引用同时覆盖这两条或都不覆盖时才是保范围的；
    调用前必须先用 merge_conflicts 排除会扩大范围的引用。
    """
    def f(i: int) -> int:
        return i if i <= k else i - 1

    return f(a), f(b)


def merge_conflicts(articles: list[list[str]], k: int) -> list[tuple[str, Ref]]:
    """并第 k、k+1 条时范围会被扩大的引用（只覆盖其中一条的引用）。

    并条后第 k 条包含原第 k、k+1 两条的全部段；若某处引用只覆盖其中一条，
    重新编号后该引用将不得不指向合并后的整条，范围被扩大——这种并条须退回。
    """
    bad: list[tuple[str, Ref]] = []
    for loc, ref in collect_refs(articles):
        in_k = ref.a <= k <= ref.b
        in_next = ref.a <= k + 1 <= ref.b
        if in_k != in_next:
            bad.append((loc, ref))
    return bad


def merge_articles(articles: list[list[str]], k: int) -> list[list[str]]:
    """把第 k、k+1 条并为第 k 条，并重写全章引用编号。

    若存在会被扩大范围的引用，抛 ValueError（调用方应退回改稿）。
    """
    n = len(articles)
    if not 1 <= k < n:
        raise ValueError(f"第 {k} 条没有下一条可并（本章共 {n} 条）")
    if merge_conflicts(articles, k):
        raise ValueError("存在会被扩大范围的引用，应退回改稿")
    new: list[list[str]] = []
    for i, paras in enumerate(articles, 1):
        if i == k:
            new.append(list(paras) + list(articles[k]))  # articles[k] 即第 k+1 条
        elif i == k + 1:
            continue
        else:
            new.append(list(paras))
    return rewrite_all(new, lambda a, b: map_ref_merge(a, b, k))


# ---------- 引用重写 ----------

def rewrite_text(text: str, mapper) -> str:
    """按 mapper(a, b) -> (na, nb) 重写一段正文中的全部引用编号。"""

    def sub(m: re.Match) -> str:
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) is not None else a
        na, nb = mapper(a, b)
        return format_ref(na, nb)

    return REF_RE.sub(sub, text)


def rewrite_all(articles: list[list[str]], mapper) -> list[list[str]]:
    return [[rewrite_text(p, mapper) for p in paras] for paras in articles]
