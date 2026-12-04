"""术语映射组件（V3.9.2）：代号 ↔ 全称/别名 的查询侧能力，Web 与 MCP 共用。

设计约定（与用户 2026-12-04 的决策一一对应）：
- 提问原话保存与显示，不在入口替换；真实名称只允许出网前在 LLM 出口统一换成
  代号（见 llm.LLMClient._create 调 outbound_messages）；
- 检索在本机做：问题里出现映射词时，把该词条的「另一种写法」追加到检索文本
  （向量 / BM25 关键词 / 子查询 / 新旧版本分侧），只加不删；
- 显示还原在 Web 边界（app.py 渲染/落盘前）做，逐条目跟随用户用词：问题里用
  代号问的条目回答保持代号，用全称/别名问的还原成用户写法，两者都没提的条目
  ——问题里出现过任何代号就保持代号，否则还原成全称。还原绝不放进 pipeline，
  否则 MCP 的 knowledge_qa 会拿到全称；
- 总开关 TERM_MAP_ENABLED=false 或表为空/库不可用时，本模块全部方法原样返回
  输入（零行为变化）。

匹配规则：NFKC 归一 + casefold + 去空白/零宽字符后做包含匹配；词条首尾是
ASCII 字母数字时要求词边界（防止代号「A」命中「API」）；最长优先、命中区间
互不重叠。归一采用逐字符映射，替换能精确切回原文位置。
"""
from __future__ import annotations

import threading
import unicodedata
from dataclasses import dataclass

from src import auth_db
from src import term_map_store
from src.config import get_config

# 匹配时直接忽略的字符：零宽空格族 + 软连字符（复制粘贴文档常见的隐形噪声）
_IGNORED_CHARS = "\u200b\u200c\u200d\u2060\ufeff\xad"

_AUGMENT_BUDGET = 120  # 追加对照写法的总字符预算，防止极端表把检索词撑爆


# ---------------------------------------------------------------- 归一
def _normalize_mapped(text: str) -> tuple[str, list[int]]:
    """NFKC + casefold + 去空白/零宽字符；返回 (归一文本, 归一位→原文下标映射)。"""
    chars: list[str] = []
    index_map: list[int] = []
    for i, ch in enumerate(text):
        if ch.isspace() or ch in _IGNORED_CHARS:
            continue
        for out_ch in unicodedata.normalize("NFKC", ch).casefold():
            chars.append(out_ch)
            index_map.append(i)
    return "".join(chars), index_map


def _normalize_text(text: str) -> str:
    return _normalize_mapped(text)[0]


def _is_ascii_alnum(ch: str) -> bool:
    return ch.isascii() and ch.isalnum()


# ---------------------------------------------------------------- 数据结构
@dataclass(frozen=True)
class Entry:
    id: int
    code: str
    term: str
    aliases: tuple[str, ...]
    category: str


@dataclass(frozen=True)
class Variant:
    entry: Entry
    kind: str          # 'code' | 'term' | 'alias'
    original: str      # 原文写法（替换/还原时用）
    norm: str


class _Hit:
    __slots__ = ("variant", "start", "end")

    def __init__(self, variant: Variant, start: int, end: int):
        self.variant = variant
        self.start = start  # 原文区间 [start, end)
        self.end = end


class Usage:
    """问题里出现了哪些词条、各以什么写法出现（显示还原与检索加法的共同输入）。"""

    def __init__(self):
        self.forms: dict[int, str] = {}
        self.kinds: dict[int, str] = {}
        self.has_code = False

    def __bool__(self) -> bool:
        return bool(self.forms)


# ---------------------------------------------------------------- 快照
class Snapshot:
    """一次编译好的只读映射（按检索版本号缓存，改表自动重载）。"""

    def __init__(self, entries: list[Entry]):
        self.entries = {entry.id: entry for entry in entries}
        variants: list[Variant] = []
        seen: dict[str, Variant] = {}
        for entry in entries:
            forms = (("code", entry.code), ("term", entry.term),
                     *(("alias", alias) for alias in entry.aliases))
            for kind, value in forms:
                norm = _normalize_text(value)
                if not norm or norm in seen:
                    continue  # 空写法/跨词条重复写法：首见词条优先，防同一文本命中两个代号
                variant = Variant(entry=entry, kind=kind, original=value, norm=norm)
                seen[norm] = variant
                variants.append(variant)
        variants.sort(key=lambda v: len(v.norm), reverse=True)  # 最长优先
        self.variants = variants
        # 流式还原需要知道「半个词条」最多可能有多长
        self._max_norm_len = max((len(v.norm) for v in variants), default=1)
        # 索引：NFKC+casefold(全称) → [代号+别名原文]（多轮指代里「其他写法」
        # 与登记项目名等价）；norm(代号或别名) → [全称]（项目参数别名解析，空白不敏感）
        self.codes_by_term: dict[str, list[str]] = {}
        self._alias_targets: dict[str, set[str]] = {}
        for entry in entries:
            term_key = unicodedata.normalize("NFKC", entry.term).casefold()
            forms = self.codes_by_term.setdefault(term_key, [])
            for value in (entry.code, *entry.aliases):
                forms.append(value)
                norm = _normalize_text(value)
                if norm:
                    self._alias_targets.setdefault(norm, set()).add(entry.term)

    # —— 匹配 ——
    def find(self, text: str) -> list[_Hit]:
        if not self.variants or not text:
            return []
        norm, index_map = _normalize_mapped(text)
        if not norm:
            return []
        hits: list[_Hit] = []
        consumed: list[tuple[int, int]] = []
        for variant in self.variants:  # 最长优先：短词条让位长词条
            start = norm.find(variant.norm)
            while start != -1:
                end = start + len(variant.norm)
                if not any(s < end and start < e for s, e in consumed) \
                        and self._boundary_ok(norm, variant, start, end):
                    consumed.append((start, end))
                    hits.append(_Hit(variant, index_map[start], index_map[end - 1] + 1))
                    start = norm.find(variant.norm, end)
                else:
                    start = norm.find(variant.norm, start + 1)
        hits.sort(key=lambda hit: hit.start)
        return hits

    @staticmethod
    def _boundary_ok(norm: str, variant: Variant, start: int, end: int) -> bool:
        first, last = variant.norm[0], variant.norm[-1]
        if _is_ascii_alnum(first) and start > 0 and _is_ascii_alnum(norm[start - 1]):
            return False
        if _is_ascii_alnum(last) and end < len(norm) and _is_ascii_alnum(norm[end]):
            return False
        return True

    # —— 出网：全称/别名/代号 → 代号（LLM 出口统一调用）——
    def to_outbound(self, text: str) -> str:
        if not self.variants or not text:
            return text
        hits = self.find(text)
        if not hits:
            return text
        pieces: list[str] = []
        last = 0
        for hit in hits:
            pieces.append(text[last:hit.start])
            pieces.append(hit.variant.entry.code)
            last = hit.end
        pieces.append(text[last:])
        return "".join(pieces)

    def outbound_messages(self, messages: list[dict]) -> list[dict]:
        """把消息数组里所有文本内容出网化；无命中时原样返回同一对象。"""
        changed = False
        out: list[dict] = []
        for message in messages:
            content = message.get("content")
            if isinstance(content, str):
                replaced = self.to_outbound(content)
                if replaced != content:
                    message = {**message, "content": replaced}
                    changed = True
            out.append(message)
        return out if changed else messages

    # —— 用法分析：问题里各词条的写法 ——
    def usage_for_question(self, question: str) -> Usage:
        usage = Usage()
        if self.variants and question:
            for hit in self.find(question):
                entry_id = hit.variant.entry.id
                if entry_id not in usage.forms:
                    usage.forms[entry_id] = hit.variant.original
                    usage.kinds[entry_id] = hit.variant.kind
                    usage.has_code = usage.has_code or hit.variant.kind == "code"
        return usage

    # —— 显示还原：回答里的代号 → 按用户用词的显示形式（只在 Web 边界调用）——
    def to_display(self, text: str, usage: Usage | None) -> str:
        if not self.variants or not text:
            return text
        usage = usage or Usage()
        hits = [hit for hit in self.find(text) if hit.variant.kind == "code"]
        if not hits:
            return text
        decided: dict[int, str | None] = {}
        for hit in hits:
            entry_id = hit.variant.entry.id
            if entry_id in decided:
                continue
            kind = usage.kinds.get(entry_id)
            if kind and kind != "code":
                decided[entry_id] = usage.forms[entry_id]  # 用户用全称/别名问 → 还原其写法
            elif not usage.has_code:
                decided[entry_id] = hit.variant.entry.term  # 全程没提代号 → 还原全称
            else:
                decided[entry_id] = None  # 用户用代号问 / 问题里有代号 → 保持代号
        pieces: list[str] = []
        last = 0
        for hit in hits:
            replacement = decided[hit.variant.entry.id]
            if not replacement:
                continue
            pieces.append(text[last:hit.start])
            pieces.append(replacement)
            last = hit.end
        if not pieces:
            return text
        pieces.append(text[last:])
        return "".join(pieces)

    def codes_to_terms(self, text: str) -> str:
        """无条件把代号还原成全称（用于自动打标签等本地产出的回转，无跟随逻辑）。"""
        if not self.variants or not text:
            return text
        hits = [hit for hit in self.find(text) if hit.variant.kind == "code"]
        if not hits:
            return text
        pieces: list[str] = []
        last = 0
        for hit in hits:
            pieces.append(text[last:hit.start])
            pieces.append(hit.variant.entry.term)
            last = hit.end
        pieces.append(text[last:])
        return "".join(pieces)

    def align_literal(self, value, usage: Usage | None):
        """把 Query 理解产出的字面值（范围/点名文件）对齐回用户问题里的写法。

        QU 看到的是出网代号形式，其回显的字面值可能是代号——先全部出网化，
        再按 usage 还原成问题里出现的写法；问题里没有的词条保持代号（随后的
        「字面值必须出现在原问题」校验会诚实落空，与未识别时的行为一致）。
        """
        if not isinstance(value, str) or not value:
            return value
        return self.to_display(self.to_outbound(value), usage)

    # —— 检索加法：给检索文本补上对照写法（本机，只加不删）——
    def augment_query_text(self, text: str, usage: Usage | None) -> str:
        if not self.variants or not usage or not text:
            return text
        norm_text = _normalize_text(text)
        present = {variant.norm for variant in self.variants if variant.norm in norm_text}
        extras: list[str] = []
        budget = _AUGMENT_BUDGET
        for entry_id in sorted(usage.forms):
            entry = self.entries.get(entry_id)
            if entry is None:
                continue
            if usage.kinds[entry_id] == "code":
                candidates = (entry.term, *entry.aliases)   # 用户写了代号 → 补全称/别名
            else:
                form_norm = _normalize_text(usage.forms[entry_id])
                candidates = (entry.code, entry.term,                   # 补代号与全称
                              *(alias for alias in entry.aliases
                                if _normalize_text(alias) != form_norm))  # 及其余别名
            for value in candidates:
                norm = _normalize_text(value)
                if not norm or norm in present or len(value) > budget:
                    continue
                extras.append(value)
                present.add(norm)
                budget -= len(value)
        return f"{text} {' '.join(extras)}" if extras else text

    def augment_keywords(self, keywords: list[str], usage: Usage | None) -> list[str]:
        if not self.variants or not usage or not keywords:
            return keywords
        augmented = list(keywords)
        known = {_normalize_text(keyword) for keyword in augmented if keyword}
        for entry_id in sorted(usage.forms):
            entry = self.entries.get(entry_id)
            if entry is None:
                continue
            for value in (entry.code, entry.term, *entry.aliases):
                norm = _normalize_text(value)
                if norm and norm not in known:
                    augmented.append(value)
                    known.add(norm)
        return augmented

    def augment_each_query(self, queries: list[str], usage: Usage | None) -> list[str]:
        return [self.augment_query_text(query, usage) for query in queries]

    # —— 项目别名 / 多轮指代索引 ——
    def alias_targets(self, token: str) -> list[str]:
        """输入恰好等于某词条的代号或别名 → 对应的全称列表（多命中=歧义，调用方拒绝）。"""
        if not self._alias_targets or not token:
            return []
        targets = self._alias_targets.get(_normalize_text(token))
        return sorted(targets) if targets else []

    # —— 流式显示还原（带缓冲，防止词条被增量边界劈开）——
    def make_restorer(self, usage: Usage | None) -> "DisplayRestorer":
        return DisplayRestorer(self, usage)


class DisplayRestorer:
    """流式增量上的显示还原器：feed 吃出网形式的增量，吐出可显示的增量。"""

    def __init__(self, snap: Snapshot, usage: Usage | None):
        self._snap = snap
        self._usage = usage
        self._buffer = ""
        # 任何词条都可能是「被劈开的半个」：最多扣住最长词条长度-1 个字符
        self._hold = max(1, snap._max_norm_len - 1)

    def feed(self, delta: str) -> str:
        if not delta:
            return ""
        self._buffer += delta
        buf = self._buffer
        norm, index_map = _normalize_mapped(buf)
        # 找「缓冲尾部可能是半个词条」的最早起点：词条被增量边界劈开时扣住不发，
        # 等拼完整再还原。完整命中不需要扣（to_display 一次就能替换）。
        earliest: int | None = None
        for variant in self._snap.variants:
            limit = min(len(variant.norm) - 1, len(norm))
            for k in range(limit, 0, -1):
                if norm.endswith(variant.norm[:k]):
                    start = index_map[len(norm) - k]
                    earliest = start if earliest is None else min(earliest, start)
                    break
        cut = earliest if earliest is not None else len(buf)
        if cut <= 0:
            return ""
        emitted = self._snap.to_display(buf[:cut], self._usage)
        self._buffer = buf[cut:]
        return emitted

    def finish(self) -> str:
        rest = self._snap.to_display(self._buffer, self._usage) if self._buffer else ""
        self._buffer = ""
        return rest


class _NoopRestorer:
    def feed(self, delta: str) -> str:
        return delta

    def finish(self) -> str:
        return ""


_NOOP_RESTORER = _NoopRestorer()


# ---------------------------------------------------------------- 快照缓存
_CACHE: dict[str, Snapshot | None] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 4


def snapshot() -> Snapshot | None:
    """当前生效的映射快照；开关关闭 / 表为空 / 认证库不可用时返回 None（全旁路）。

    缓存键是检索版本号（retrieval_acl_revision）——它同时参与问答缓存键，
    映射表任何写入都会 touch_retrieval_scope 换新版本号：三个进程的下一次
    提问自动拿到新映射，无需重启。
    """
    try:
        if not get_config().term_map_enabled:
            return None
    except Exception:
        return None
    try:
        revision = auth_db.retrieval_acl_revision()
    except Exception:
        return None
    if revision is None:  # 库不可用 / 迁移未完成：宁可不做映射也不猜
        return None
    with _CACHE_LOCK:
        if revision in _CACHE:
            return _CACHE[revision]
    try:
        entries = [Entry(id=int(row["id"]), code=row["code"], term=row["term"],
                         aliases=tuple(row.get("aliases") or []),
                         category=row.get("category") or "")
                   for row in term_map_store.list_entries(enabled_only=True)]
    except Exception:
        entries = []
    snap = Snapshot(entries) if entries else None
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:  # 简单修剪：淘汰最早写入的一个版本号
            del _CACHE[next(iter(_CACHE))]
        _CACHE[revision] = snap
    return snap


def clear_cache() -> None:
    """测试用：清空进程内快照缓存。"""
    with _CACHE_LOCK:
        _CACHE.clear()


# ---------------------------------------------------------------- 模块级入口（全部带旁路）
def to_outbound(text: str) -> str:
    snap = snapshot()
    return snap.to_outbound(text) if snap else text


def outbound_messages(messages: list[dict]) -> list[dict]:
    snap = snapshot()
    return snap.outbound_messages(messages) if snap else messages


def outbound_obj(obj):
    """递归出网化任意 JSON 载荷（MCP 返回内容用）：dict/list 深遍历，字符串替换。

    键名（字段名）不参与转换；数字/布尔/None 原样。无映射时原对象返回。
    """
    snap = snapshot()
    if snap is None:
        return obj
    return _outbound_walk(obj, snap)


def _outbound_walk(obj, snap: Snapshot):
    if isinstance(obj, str):
        return snap.to_outbound(obj)
    if isinstance(obj, dict):
        return {key: _outbound_walk(value, snap) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_outbound_walk(value, snap) for value in obj]
    return obj


def usage_for_question(question: str) -> Usage:
    snap = snapshot()
    return snap.usage_for_question(question) if snap else Usage()


def to_display(text: str, question: str) -> str:
    """Web 边界的显示还原：question 用于判定各词条「用户是怎么写的」。"""
    snap = snapshot()
    if not snap:
        return text
    return snap.to_display(text, snap.usage_for_question(question))


def codes_to_terms(text: str) -> str:
    snap = snapshot()
    return snap.codes_to_terms(text) if snap else text


def align_literal(value, question: str):
    snap = snapshot()
    if not snap:
        return value
    return snap.align_literal(value, snap.usage_for_question(question))


def display_restorer(question: str):
    snap = snapshot()
    if not snap:
        return _NOOP_RESTORER
    return snap.make_restorer(snap.usage_for_question(question))


def augment_query_text(text: str, question: str) -> str:
    snap = snapshot()
    if not snap:
        return text
    return snap.augment_query_text(text, snap.usage_for_question(question))


def augment_keywords(keywords: list[str], question: str) -> list[str]:
    snap = snapshot()
    if not snap:
        return keywords
    return snap.augment_keywords(keywords, snap.usage_for_question(question))


def augment_each_query(queries: list[str], question: str) -> list[str]:
    snap = snapshot()
    if not snap:
        return queries
    return snap.augment_each_query(queries, snap.usage_for_question(question))


def augment_query_understanding(qu, question: str):
    """Query 理解结果就地补全：检索字段加对照写法，字面字段对齐回用户写法。

    在 understand_query 返回后、search_query 取 vector_query 之前调用；
    关闭/无命中时原样返回（不产生任何字段变化）。
    """
    snap = snapshot()
    if snap is None or qu is None:
        return qu
    usage = snap.usage_for_question(question)
    if not usage:
        return qu
    qu.vector_query = snap.augment_query_text(qu.vector_query, usage)
    if qu.keyword_query:
        qu.keyword_query = snap.augment_keywords(qu.keyword_query, usage)
    if qu.sub_queries:
        qu.sub_queries = snap.augment_each_query(qu.sub_queries, usage)
    if isinstance(qu.filters, dict) and qu.filters.get("source"):
        qu.filters["source"] = snap.align_literal(qu.filters["source"], usage)
    scope = getattr(qu, "metadata_scope", None)
    if isinstance(scope, dict):
        qu.metadata_scope = {key: (snap.align_literal(value, usage)
                                   if isinstance(value, str) else value)
                             for key, value in scope.items()}
    return qu


def alias_targets(token: str) -> list[str]:
    snap = snapshot()
    return snap.alias_targets(token) if snap else []


def codes_by_term_index() -> dict[str, list[str]]:
    """NFKC+casefold(全称) → [代号, 别名…]：多轮对话里把「其他写法」等价视作其项目名。"""
    snap = snapshot()
    return snap.codes_by_term if snap else {}
