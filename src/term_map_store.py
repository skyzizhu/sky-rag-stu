"""术语映射存储（V3.9.2）：代号 ↔ 全称/别名 的增改启停删、导入校验与改动留痕。

数据在 auth.db 的 term_map 表（DDL 见 auth_db.TERM_MAP_SCHEMA）。约定：
- code（代号）给人看，term（全称）是知识库里的真实写法，aliases 是指向同一
  代号的其他叫法（曾用名/简称/英文名）；
- sensitive=1 标记敏感词：仅在总开关「敏感词出网替换」打开时，发往云端大模型
  的内容里它的全称才换成代号；总开关存 term_map_settings 表，默认关；
- 代号与全称各自全局唯一（库层 COLLATE NOCASE 唯一索引），别名在应用层做
  跨词条唯一校验（避免同一写法指向多个代号导致匹配歧义）；
- 任何写入（含拨动总开关）都 touch_retrieval_scope——问答缓存键里有该版本号，
  改表后旧答案自动失效，前台/MCP/后台三个进程的查询侧映射也在下一次提问时
  自动重载；
- 校验分两级：ValueError = 拒绝写入（重复/冲突/非法字符）；warnings 返回值
  = 允许写入但要在界面提示的风险（代号过短、代号互为子串等）。
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata

from src import auth_db

_MAX_ALIASES = 20
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SENSITIVE_OUTBOUND_KEY = "sensitive_outbound"
_SENSITIVE_TRUTHY = {"1", "true", "y", "yes", "是", "敏感", "真", "开"}


def _clean(value: str, *, limit: int, label: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).strip()
    if not value:
        raise ValueError(f"{label}不能为空")
    if len(value) > limit:
        raise ValueError(f"{label}最多 {limit} 个字符")
    if _CONTROL_RE.search(value):
        raise ValueError(f"{label}不能包含控制字符")
    return value


def _clean_aliases(aliases, own_code: str, own_term: str) -> list[str]:
    if aliases is None:
        return []
    if isinstance(aliases, str):
        aliases = re.split(r"[|；;\n，,]", aliases)
    cleaned: list[str] = []
    seen: set[str] = set()
    for alias in aliases[: _MAX_ALIASES + 5]:
        alias = _clean(alias, limit=120, label="别名")
        folded = alias.casefold()
        if folded in {own_code.casefold(), own_term.casefold()}:
            continue  # 与本条目的代号/全称相同：冗余，直接丢弃
        if folded in seen:
            continue
        seen.add(folded)
        cleaned.append(alias)
    if len(cleaned) > _MAX_ALIASES:
        raise ValueError(f"别名最多 {_MAX_ALIASES} 个")
    return cleaned


class TermMapConflict(ValueError):
    """别名/代号/全称与其他词条冲突，且冲突对象指向不同映射。"""


def _check_collisions(conn, *, entry_id: int | None, code: str, term: str,
                      aliases: list[str]) -> None:
    """跨词条唯一性：任一写法（代号/全称/别名）只能指向一个代号。

    本条目内部重复已由调用方清理；这里拒绝与其他条目冲突的写入。
    """
    mine = {code.casefold(), term.casefold(), *(a.casefold() for a in aliases)}
    rows = conn.execute("SELECT id, code, term, aliases FROM term_map").fetchall()
    for row in rows:
        if entry_id is not None and row["id"] == entry_id:
            continue
        theirs = [row["code"], row["term"], *(json.loads(row["aliases"] or "[]"))]
        for value in theirs:
            if value.casefold() in mine:
                raise TermMapConflict(
                    f"「{value}」已被词条「{row['code']}」占用（全称：{row['term']}），"
                    "同一写法不能同时指向两个代号")


def _substring_warnings(conn, *, entry_id: int | None, code: str) -> list[str]:
    """非阻断风险提示：代号过短、与其他代号互为子串、是某全称/别名的子串。"""
    warnings: list[str] = []
    folded = code.casefold()
    if len(folded) < 2:
        warnings.append(f"代号「{code}」过短，容易在正文里误命中，建议至少两个字符")
    rows = conn.execute("SELECT id, code, term, aliases FROM term_map").fetchall()
    for row in rows:
        if entry_id is not None and row["id"] == entry_id:
            continue
        other = row["code"].casefold()
        if folded != other and (folded in other or other in folded):
            warnings.append(f"代号「{code}」与已有代号「{row['code']}」互为子串，"
                            "长词优先匹配可基本避免误替换，建议区分度更高")
        for value in (row["term"], *json.loads(row["aliases"] or "[]")):
            if folded in value.casefold():
                warnings.append(f"代号「{code}」出现在词条「{row['code']}」的"
                                f"名称「{value}」里，出网替换按最长优先已可避开")
    return warnings


def _log(conn, actor: str, action: str, target: str, detail: str) -> None:
    conn.execute(
        "INSERT INTO term_map_change_logs(actor, action, target, detail, created_at)"
        " VALUES(?,?,?,?,?)",
        (str(actor or "?"), action, target, detail[:2000], auth_db._now()),
    )


def _parse_sensitive(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().casefold() in _SENSITIVE_TRUTHY


def _row_to_entry(row) -> dict:
    entry = dict(row)
    try:
        entry["aliases"] = json.loads(entry.get("aliases") or "[]")
    except (TypeError, ValueError):
        entry["aliases"] = []
    entry["enabled"] = bool(entry.get("enabled"))
    entry["sensitive"] = bool(entry.get("sensitive"))
    return entry


def list_entries(*, enabled_only: bool = False) -> list[dict]:
    query = "SELECT * FROM term_map"
    if enabled_only:
        query += " WHERE enabled=1"
    query += " ORDER BY id"
    with auth_db._connect() as conn:
        return [_row_to_entry(row) for row in conn.execute(query)]


def get_entry(entry_id: int) -> dict | None:
    with auth_db._connect() as conn:
        row = conn.execute("SELECT * FROM term_map WHERE id=?", (entry_id,)).fetchone()
    return _row_to_entry(row) if row else None


def count_entries() -> int:
    with auth_db._connect() as conn:
        return int(conn.execute("SELECT COUNT(*) AS n FROM term_map").fetchone()["n"])


def create_entry(code: str, term: str, aliases=None, category: str = "",
                 note: str = "", *, sensitive: bool = False,
                 actor: str = "?") -> tuple[dict, list[str]]:
    """新增词条。返回 (词条, 风险提示列表)；重复/冲突抛 ValueError。"""
    code = _clean(code, limit=60, label="代号")
    term = _clean(term, limit=120, label="全称")
    if code.casefold() == term.casefold():
        raise ValueError("代号与全称不能相同")
    category = _clean(category, limit=40, label="类别") if category else ""
    note = _clean(note, limit=500, label="备注") if note else ""
    aliases = _clean_aliases(aliases, code, term)
    now = auth_db._now()
    try:
        with auth_db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _check_collisions(conn, entry_id=None, code=code, term=term, aliases=aliases)
            cursor = conn.execute(
                "INSERT INTO term_map(code, term, aliases, category, sensitive, note,"
                " created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (code, term, json.dumps(aliases, ensure_ascii=False), category,
                 1 if sensitive else 0, note, now, now))
            entry_id = cursor.lastrowid
            warnings = _substring_warnings(conn, entry_id=entry_id, code=code)
            _log(conn, actor, "create", code,
                 f"全称：{term}" + ("（敏感词）" if sensitive else ""))
            auth_db.touch_retrieval_scope(conn)
            row = conn.execute("SELECT * FROM term_map WHERE id=?", (entry_id,)).fetchone()
    except sqlite3.IntegrityError as exc:
        raise ValueError("代号或全称已存在，请使用其他取值") from exc
    return _row_to_entry(row), warnings


def update_entry(entry_id: int, *, code: str, term: str, aliases=None,
                 category: str = "", note: str = "", sensitive: bool = False,
                 expected_revision: int | None = None,
                 actor: str = "?") -> tuple[dict, list[str]]:
    """编辑词条（乐观锁：expected_revision 不一致时抛 TermMapConflict 的姊妹错误）。"""
    code = _clean(code, limit=60, label="代号")
    term = _clean(term, limit=120, label="全称")
    if code.casefold() == term.casefold():
        raise ValueError("代号与全称不能相同")
    category = _clean(category, limit=40, label="类别") if category else ""
    note = _clean(note, limit=500, label="备注") if note else ""
    aliases = _clean_aliases(aliases, code, term)
    try:
        with auth_db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM term_map WHERE id=?", (entry_id,)).fetchone()
            if row is None:
                raise LookupError("词条不存在，可能已被删除")
            if expected_revision is not None and int(row["revision"]) != int(expected_revision):
                raise TermMapConflict("词条已被其他人修改，请刷新后重试")
            _check_collisions(conn, entry_id=entry_id, code=code, term=term, aliases=aliases)
            conn.execute(
                "UPDATE term_map SET code=?, term=?, aliases=?, category=?, sensitive=?,"
                " note=?, revision=revision+1, updated_at=? WHERE id=?",
                (code, term, json.dumps(aliases, ensure_ascii=False), category,
                 1 if sensitive else 0, note, auth_db._now(), entry_id))
            warnings = _substring_warnings(conn, entry_id=entry_id, code=code)
            _log(conn, actor, "update", code,
                 f"原代号：{row['code']}，全称：{row['term']} → {term}"
                 + ("，标记敏感词" if sensitive and not row["sensitive"] else "")
                 + ("，取消敏感词" if not sensitive and row["sensitive"] else ""))
            auth_db.touch_retrieval_scope(conn)
            fresh = conn.execute("SELECT * FROM term_map WHERE id=?", (entry_id,)).fetchone()
    except sqlite3.IntegrityError as exc:
        raise ValueError("代号或全称已存在，请使用其他取值") from exc
    return _row_to_entry(fresh), warnings


def set_enabled(entry_id: int, enabled: bool, *, actor: str = "?") -> dict:
    with auth_db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM term_map WHERE id=?", (entry_id,)).fetchone()
        if row is None:
            raise LookupError("词条不存在，可能已被删除")
        conn.execute("UPDATE term_map SET enabled=?, updated_at=? WHERE id=?",
                     (1 if enabled else 0, auth_db._now(), entry_id))
        _log(conn, actor, "enable" if enabled else "disable", row["code"], "")
        auth_db.touch_retrieval_scope(conn)
        fresh = conn.execute("SELECT * FROM term_map WHERE id=?", (entry_id,)).fetchone()
    return _row_to_entry(fresh)


def delete_entry(entry_id: int, *, actor: str = "?") -> None:
    with auth_db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM term_map WHERE id=?", (entry_id,)).fetchone()
        if row is None:
            raise LookupError("词条不存在，可能已被删除")
        conn.execute("DELETE FROM term_map WHERE id=?", (entry_id,))
        _log(conn, actor, "delete", row["code"], f"全称：{row['term']}")
        auth_db.touch_retrieval_scope(conn)


def import_entries(rows: list[dict], *, mode: str = "skip", actor: str = "?") -> dict:
    """批量导入。mode="skip"（默认）遇到已有代号跳过；"overwrite" 按代号更新。

    rows: [{"code","term","aliases"(list|str),"category","note","sensitive"}, ...]
    逐行校验；单行非法只跳过并记录原因，不中断整批。整批一个事务，
    成功后 touch_retrieval_scope + 一条 import 留痕。返回摘要供界面展示。
    """
    added = updated = 0
    skipped: list[dict] = []
    warnings: list[str] = []
    with auth_db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = {row["code"].casefold(): dict(row)
                    for row in conn.execute("SELECT * FROM term_map")}
        for index, row in enumerate(rows, start=1):
            try:
                code = _clean(row.get("code"), limit=60, label="代号")
                term = _clean(row.get("term"), limit=120, label="全称")
                if code.casefold() == term.casefold():
                    raise ValueError("代号与全称不能相同")
                category = _clean(row.get("category"), limit=40, label="类别") if row.get("category") else ""
                note = _clean(row.get("note"), limit=500, label="备注") if row.get("note") else ""
                aliases = _clean_aliases(row.get("aliases"), code, term)
                sensitive = _parse_sensitive(row.get("sensitive"))
            except ValueError as exc:
                skipped.append({"row": index, "code": str(row.get("code") or ""),
                                "reason": str(exc)})
                continue
            folded = code.casefold()
            old = existing.get(folded)
            now = auth_db._now()
            try:
                if old is None:
                    _check_collisions(conn, entry_id=None, code=code, term=term,
                                      aliases=aliases)
                    cursor = conn.execute(
                        "INSERT INTO term_map(code, term, aliases, category, sensitive,"
                        " note, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                        (code, term, json.dumps(aliases, ensure_ascii=False),
                         category, 1 if sensitive else 0, note, now, now))
                    existing[folded] = dict(conn.execute(
                        "SELECT * FROM term_map WHERE id=?", (cursor.lastrowid,)).fetchone())
                    warnings.extend(_substring_warnings(conn, entry_id=existing[folded]["id"], code=code))
                    added += 1
                elif mode == "overwrite":
                    _check_collisions(conn, entry_id=old["id"], code=code, term=term,
                                      aliases=aliases)
                    conn.execute(
                        "UPDATE term_map SET term=?, aliases=?, category=?, sensitive=?,"
                        " note=?, revision=revision+1, updated_at=? WHERE id=?",
                        (term, json.dumps(aliases, ensure_ascii=False), category,
                         1 if sensitive else 0, note, now, old["id"]))
                    updated += 1
                else:
                    skipped.append({"row": index, "code": code,
                                    "reason": "代号已存在（跳过模式）"})
            except (TermMapConflict, ValueError) as exc:
                skipped.append({"row": index, "code": code, "reason": str(exc)})
        _log(conn, actor, "import", f"{added}+{updated}",
             f"新增 {added}、更新 {updated}、跳过 {len(skipped)}（模式：{mode}）")
        auth_db.touch_retrieval_scope(conn)
    return {"added": added, "updated": updated,
            "skipped": skipped, "warnings": warnings[:20]}


def list_change_logs(limit: int = 100) -> list[dict]:
    with auth_db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM term_map_change_logs ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 500)),)).fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------- 总开关（敏感词出网替换）
def get_setting(key: str, default: str = "") -> str:
    with auth_db._connect() as conn:
        row = conn.execute("SELECT value FROM term_map_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str, *, actor: str = "?") -> None:
    """写设置并 touch_retrieval_scope：总开关拨动后三个进程与问答缓存即时刷新。"""
    with auth_db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        old = get_setting(key)
        conn.execute("INSERT INTO term_map_settings(key, value) VALUES(?,?)"
                     " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        if old != value:
            _log(conn, actor, "setting", key, f"{old or '（未设置）'} → {value}")
        auth_db.touch_retrieval_scope(conn)


def get_sensitive_outbound() -> bool:
    """「敏感词出网替换」总开关；默认关——关闭时任何词都不替换。"""
    return get_setting(SENSITIVE_OUTBOUND_KEY, "0") == "1"


def set_sensitive_outbound(enabled: bool, *, actor: str = "?") -> None:
    set_setting(SENSITIVE_OUTBOUND_KEY, "1" if enabled else "0", actor=actor)
