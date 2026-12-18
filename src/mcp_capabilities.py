"""Shared policy for the employee UI, admin API and MCP request boundary."""
from __future__ import annotations

from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json
import os

from src import auth_db

MODE_TOOLS = {
    "query": ("cc_knowledge_search", "cc_status", "cc_get_document", "cc_list_documents"),
    "answer": ("cc_knowledge_qa", "cc_knowledge_digest", "cc_status", "cc_get_document", "cc_list_documents"),
}
DOCUMENTS = frozenset({"cc_list_documents", "cc_get_document"})
TOOLS = tuple(dict.fromkeys(name for tools in MODE_TOOLS.values() for name in tools))
ALL = frozenset(TOOLS)
DEFAULT_PRESET = "knowledge"
PRESETS = (DEFAULT_PRESET, "full")
# None is reserved for non-MCP paths such as Streamlit web QA.
active_tools: ContextVar[frozenset[str] | None] = ContextVar("active_mcp_tools", default=None)


def configured_mode():
    """Mode for UI previews, matching the server's fallback for invalid settings."""
    mode = os.getenv("MCP_MODE", "query").strip().lower()
    return mode if mode in MODE_TOOLS else "query"


def catalog_allowed():
    tools = active_tools.get()
    return tools is None or "cc_list_documents" in tools


def checked(names):
    if not isinstance(names, (list, tuple)) or not all(isinstance(n, str) and n in ALL for n in names):
        raise ValueError("Invalid MCP tool selection")
    return frozenset(names)


# 2026-12-18 工具更名（cc_ 前缀，根治与客户端内置工具的同名冲突）：
# 存量策略/偏好里存的还是旧名，读取时映射为新名（幂等；新名原样通过）。
_RENAMED_TOOLS = {"knowledge_search": "cc_knowledge_search", "knowledge_qa": "cc_knowledge_qa",
                  "knowledge_digest": "cc_knowledge_digest", "knowledge_status": "cc_status",
                  "get_document": "cc_get_document", "list_documents": "cc_list_documents"}


def _migrated(names):
    if not isinstance(names, list):
        return names
    return list(dict.fromkeys(_RENAMED_TOOLS.get(n, n) for n in names))


@dataclass(frozen=True)
class Policy:
    allowed: frozenset[str] = ALL
    default: str = DEFAULT_PRESET
    preset: str = "inherit"
    custom: frozenset[str] = frozenset()
    owner_id: int | None = None

    def selection(self, preset=None):
        preset = preset or self.preset
        if preset == "inherit":
            preset = self.default
        if preset == "knowledge":
            return self.allowed - DOCUMENTS
        if preset == "full":
            return self.allowed
        if preset == "custom":
            return self.allowed & self.custom
        raise ValueError("Invalid MCP preset")

    def effective(self, mode):
        return self.selection().intersection(MODE_TOOLS[mode])


def _policy(conn, username):
    # Read both layers in a single SQLite snapshot. An anonymous stdio session
    # inherits the site default, never a user selected from client arguments.
    row = conn.execute("""
        SELECT p.allowed,p.default_preset,u.id,f.preset,f.enabled
        FROM (SELECT 1) AS seed LEFT JOIN mcp_policy p ON p.id=1
        LEFT JOIN users u ON u.username=? AND u.status='active'
        LEFT JOIN mcp_preferences f ON f.user_id=u.id
    """, (username,)).fetchone()
    if username is not None and row["id"] is None:
        raise PermissionError("Invalid MCP account")
    return Policy(checked(_migrated(json.loads(row["allowed"]))) if row["allowed"] is not None else ALL,
                  row["default_preset"] or DEFAULT_PRESET, row["preset"] or "inherit",
                  checked(_migrated(json.loads(row["enabled"]))) if row["enabled"] is not None else frozenset(),
                  owner_id=row["id"])


@contextmanager
def _connection():
    with closing(auth_db._connect()) as conn:
        auth_db.ensure_mcp_schema(conn)
        with conn:
            yield conn


def read(username=None):
    with _connection() as conn:
        return _policy(conn, username)


class StaleSettings(ValueError):
    """The page no longer corresponds to the active account or saved settings."""


def set_limits(allowed, default, *, expected: Policy | None = None):
    allowed = checked(allowed)
    if default not in PRESETS:
        raise ValueError("Invalid default preset")
    with _connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if expected is not None and expected != _policy(conn, None):
            raise StaleSettings("Reload MCP policy")
        conn.execute("""INSERT INTO mcp_policy VALUES(1,?,?)
            ON CONFLICT(id) DO UPDATE SET allowed=excluded.allowed, default_preset=excluded.default_preset""",
            (json.dumps(sorted(allowed)), default))


def save(username, preset, names=(), *, expected: Policy | None = None):
    if not isinstance(username, str) or not username or preset not in (*PRESETS, "inherit", "custom"):
        raise ValueError("Invalid preference")
    names = checked(names)
    with _connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        policy = _policy(conn, username)
        if expected is not None and expected != policy:
            raise StaleSettings("Reload MCP preferences")
        if not names <= policy.allowed or (names and preset != "custom"):
            raise ValueError("MCP capabilities changed")
        if preset == "inherit":
            conn.execute("DELETE FROM mcp_preferences WHERE user_id=?", (policy.owner_id,))
        else:
            conn.execute("""INSERT INTO mcp_preferences(user_id, preset, enabled) VALUES(?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET preset=excluded.preset, enabled=excluded.enabled""",
                (policy.owner_id, preset, json.dumps(sorted(names))))
