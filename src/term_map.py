"""术语映射组件（V3.9.2）：代号 ↔ 全称/别名 的查询侧能力，Web 与 MCP 共用。

设计约定（2026-12-14 用户定稿：质量优先、默认不替换）：
- 本机检索展开（始终生效）：问题/改写文本里出现映射词时，把该词条的另一种
  写法（代号↔全称/别名）追加进检索文本（向量 / BM25 关键词 / 子查询 / 新旧
  版本分侧），两种写法的文档都召回。只加不删，检索器本身不碰。
- 术语对照提示（始终生效）：对问题（含最近几轮）里出现的条目，在 Query 理解
  与回答两处提示词里注入「代号 即 全称」对照，并要求沿用用户的叫法——回答
  用词跟随提问靠提示词，不做事后替换。无映射词时提示词逐字节不变。
- 出网替换（默认关）：只有「敏感词」标记的条目，且映射表页的「敏感词出网替换」
  总开关打开时，才在发往云端大模型的唯一出口（llm.LLMClient._create）与 MCP
  返回内容里把它的全称/别名换成代号；这类条目不进术语对照提示（写了=真实
  名称出网）。总开关关闭或条目未标记 → 任何词都不替换。
- 显示还原（只作用于被替换条目）：总开关打开时被替换成代号的词，在 Web 边界
  按用户问题里的叫法还原显示（用户用代号问就保持代号）；未被替换的条目一律
  不动。还原绝不放进 pipeline（否则 MCP 会拿到全称）。
- 总闸 TERM_MAP_ENABLED=false 或表为空/库不可用时，本模块全部方法原样返回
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
_GLOSSARY_MAX_ENTRIES = 10

# 出网扫描结果（供拒答提示列出「未标记敏感」的映射词）——按线程隔离
_SCAN = threading.local()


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
    sensitive: bool = False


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
    """文本里出现了哪些词条、各以什么写法出现（显示还原与检索加法的共同输入）。"""

    forms: dict[int, str]
    kinds: dict[int, str]
    has_code: bool

    def __init__(self):
        self.forms = {}
        self.kinds = {}
        self.has_code = False

    def __bool__(self) -> bool:
        return bool(self.forms)


# ---------------------------------------------------------------- 快照
class Snapshot:
    """一次编译好的只读映射（按检索版本号缓存，改表/拨开关自动重载）。"""

    def __init__(self, entries: list[Entry], *, outbound_active: bool = False):
        self.entries = {entry.id: entry for entry in entries}
        self.outbound_active = outbound_active  # 「敏感词出网替换」总开关
        self.sensitive_ids = frozenset(e.id for e in entries if e.sensitive)
        # 实际被替换的条目 = 敏感标记 ∧ 总开关；关闭时没有任何词被替换
        self.replaced_ids: frozenset[int] = (self.sensitive_ids
                                             if outbound_active else frozenset())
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

    @staticmethod
    def _splice(text: str, replacements: list[tuple[_Hit, str]]) -> str:
        """按原文区间做无重叠替换（hits 需已按 start 排序且互不重叠）。"""
        if not replacements:
            return text
        pieces: list[str] = []
        last = 0
        for hit, replacement in replacements:
            pieces.append(text[last:hit.start])
            pieces.append(replacement)
            last = hit.end
        pieces.append(text[last:])
        return "".join(pieces)

    # —— 出网替换：仅「敏感词 ∧ 总开关」条目，全称/别名 → 代号（LLM 出口调用）——
    def to_outbound(self, text: str) -> str:
        if not self.replaced_ids or not text:
            return text
        replacements = [(hit, hit.variant.entry.code) for hit in self.find(text)
                        if hit.variant.kind in ("term", "alias")
                        and hit.variant.entry.id in self.replaced_ids]
        return self._splice(text, replacements)

    def outbound_messages(self, messages: list[dict]) -> list[dict]:
        """把消息数组里所有文本内容出网化；无替换发生时原样返回同一对象。

        同时记录本次扫描到的「未替换」映射词，供云端拒答时给出可操作的提示。
        """
        scan_unflagged: list[str] = []
        changed = False
        out: list[dict] = []
        if messages:
            usage = self.usage_for_texts(*(str(m.get("content") or "") for m in messages
                                           if isinstance(m.get("content"), str)))
            scan_unflagged = [self.entries[eid].code for eid in sorted(usage.forms)
                              if eid not in self.replaced_ids][:_GLOSSARY_MAX_ENTRIES]
            for message in messages:
                content = message.get("content")
                if isinstance(content, str):
                    replaced = self.to_outbound(content)
                    if replaced != content:
                        message = {**message, "content": replaced}
                        changed = True
                out.append(message)
        _SCAN.unflagged = scan_unflagged
        return out if changed else messages

    # —— 用法分析：文本里各词条的写法（多段文本取并集，支持追问自包含）——
    def usage_for_texts(self, *texts: str) -> Usage:
        usage = Usage()
        if self.variants:
            for text in texts:
                if not text:
                    continue
                for hit in self.find(text):
                    entry_id = hit.variant.entry.id
                    if entry_id not in usage.forms:
                        usage.forms[entry_id] = hit.variant.original
                        usage.kinds[entry_id] = hit.variant.kind
                        usage.has_code = usage.has_code or hit.variant.kind == "code"
        return usage

    def usage_for_question(self, question: str) -> Usage:
        return self.usage_for_texts(question)

    # —— 显示还原：仅被替换条目，按用户问题里的叫法（只在 Web 边界调用）——
    def to_display(self, text: str, usage: Usage | None) -> str:
        if not self.replaced_ids or not text:
            return text
        usage = usage or Usage()
        hits = [hit for hit in self.find(text)
                if hit.variant.kind == "code" and hit.variant.entry.id in self.replaced_ids]
        if not hits:
            return text
        replacements: list[tuple[_Hit, str]] = []
        for hit in hits:
            entry_id = hit.variant.entry.id
            kind = usage.kinds.get(entry_id)
            if kind and kind != "code":
                replacements.append((hit, usage.forms[entry_id]))  # 用户用全称/别名问 → 还原其写法
            # 用户用代号问 / 本轮没提到 → 保持代号（跟随提问，不落盘多余的真实名称）
        return self._splice(text, replacements)

    def codes_to_terms(self, text: str) -> str:
        """把被替换条目的代号还原成全称（MCP cc_get_document 章节参数回转用）。"""
        if not self.replaced_ids or not text:
            return text
        replacements = [(hit, hit.variant.entry.term) for hit in self.find(text)
                        if hit.variant.kind == "code"
                        and hit.variant.entry.id in self.replaced_ids]
        return self._splice(text, replacements)

    def align_literal(self, value, usage: Usage | None):
        """把 Query 理解产出的字面值（范围/点名文件）确定性对齐回用户问题里的写法。

        对所有条目生效（安全网，与替换无关）：字面值里的任何写法（代号/全称/
        别名），只要该条目在问题里以另一种写法出现，就统一换成问题里的写法——
        确保随后的「字面值必须出现在原问题」校验按用户实际输入判定。
        问题里没有的词条保持原样（校验诚实落空，与未识别时的行为一致）。
        """
        if not isinstance(value, str) or not value:
            return value
        usage = usage or Usage()
        replacements = [(hit, usage.forms[hit.variant.entry.id])
                        for hit in self.find(value)
                        if usage.forms.get(hit.variant.entry.id)
                        and usage.forms[hit.variant.entry.id] != hit.variant.original]
        return self._splice(value, replacements)

    # —— 术语对照：给 QU / 回答提示词的「代号 即 全称」块 ——
    def glossary_line(self, *texts: str) -> str:
        """仅含未替换条目（敏感∧开关打开的条目不能写，写了=真实名称出网）。

        返回带【术语对照】标签的完整块（含结尾换行），可直接拼进提示词；
        无映射词时返回空串——提示词逐字节不变。
        """
        usage = self.usage_for_texts(*texts)
        pairs = []
        for entry_id in sorted(usage.forms):
            entry = self.entries.get(entry_id)
            if entry is None or entry_id in self.replaced_ids:
                continue
            pairs.append(f"{entry.code} 即 {entry.term}")
        if not pairs:
            return ""
        return (f"【术语对照】{'；'.join(pairs[:_GLOSSARY_MAX_ENTRIES])}。"
                "这些代号与名称指同一事物；检索改写与回答时沿用用户问题中的叫法。\n")

    # —— 检索加法：给检索文本补上对照写法（本机，只加不删，始终生效）——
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
    """流式增量上的显示还原器：feed 吃生成增量，吐出可显示的增量。

    只还原被替换条目（敏感词∧总开关）；总开关关闭时产出与输入逐字节一致。
    """

    def __init__(self, snap: Snapshot, usage: Usage | None):
        self._snap = snap
        self._usage = usage
        self._buffer = ""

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

    缓存键是检索版本号（retrieval_acl_revision）——它同时参与问答缓存键，词条
    编辑与总开关拨动都会 touch_retrieval_scope 换新版本号：三个进程的下一次
    提问自动拿到新状态，无需重启。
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
                         category=row.get("category") or "",
                         sensitive=bool(row.get("sensitive")))
                   for row in term_map_store.list_entries(enabled_only=True)]
        outbound_active = term_map_store.get_sensitive_outbound()
    except Exception:
        entries, outbound_active = [], False
    snap = Snapshot(entries, outbound_active=outbound_active) if entries else None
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
def sensitive_outbound_active() -> bool:
    """「敏感词出网替换」总开关是否生效（组件启用 ∧ 表非空 ∧ 开关打开）。"""
    snap = snapshot()
    return bool(snap and snap.outbound_active)


def to_outbound(text: str) -> str:
    snap = snapshot()
    return snap.to_outbound(text) if snap else text


def outbound_messages(messages: list[dict]) -> list[dict]:
    snap = snapshot()
    return snap.outbound_messages(messages) if snap else messages


def outbound_obj(obj):
    """递归出网化任意 JSON 载荷（MCP 返回内容用）：dict/list 深遍历，字符串替换。

    键名（字段名）不参与转换；数字/布尔/None 原样。无替换发生时原对象返回。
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


def usage_for_texts(*texts: str) -> Usage:
    snap = snapshot()
    return snap.usage_for_texts(*texts) if snap else Usage()


def usage_for_question(question: str) -> Usage:
    snap = snapshot()
    return snap.usage_for_question(question) if snap else Usage()


def to_display(text: str, question: str) -> str:
    """Web 边界的显示还原（仅被替换条目）：question 用于判定「用户是怎么写的」。"""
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


def glossary_line(*texts: str) -> str:
    """术语对照行（给 QU / 回答提示词）；无相关映射词时为空串，提示词不变。"""
    snap = snapshot()
    if not snap:
        return ""
    return snap.glossary_line(*texts)


def display_restorer(question: str):
    snap = snapshot()
    if not snap:
        return _NOOP_RESTORER
    return snap.make_restorer(snap.usage_for_question(question))


def augment_query_text(text: str, *bases: str) -> str:
    snap = snapshot()
    if not snap:
        return text
    return snap.augment_query_text(text, snap.usage_for_texts(*bases))


def augment_keywords(keywords: list[str], *bases: str) -> list[str]:
    snap = snapshot()
    if not snap:
        return keywords
    return snap.augment_keywords(keywords, snap.usage_for_texts(*bases))


def augment_each_query(queries: list[str], *bases: str) -> list[str]:
    snap = snapshot()
    if not snap:
        return queries
    return snap.augment_each_query(queries, snap.usage_for_texts(*bases))


def augment_query_understanding(qu, *bases: str):
    """Query 理解结果就地补全：检索字段加对照写法，字面字段对齐回用户写法。

    在 understand_query 返回后、search_query 取 vector_query 之前调用；
    关闭/无命中时原样返回（不产生任何字段变化）。
    """
    snap = snapshot()
    if snap is None or qu is None:
        return qu
    usage = snap.usage_for_texts(*bases)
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


def last_outbound_unflagged() -> list[str]:
    """最近一次出网扫描中「未替换」的映射词代号（云端拒答提示用）。"""
    return list(getattr(_SCAN, "unflagged", None) or [])
