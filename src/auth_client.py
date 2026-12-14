"""V3.7：Streamlit 前台 → FastAPI 认证 API 的 HTTP 客户端。

管理后台（8700）是用户与令牌数据的唯一写入方；前台只通过这些调用读写。
服务未启动时返回友好错误，不抛异常（登录门会显示提示）。
V3.7.1：login/register/bootstrap/logout 附带浏览器上下文（UA/语言），
由认证服务写入登录日志并计算设备指纹——Streamlit 发起请求的是服务进程，
真实浏览器 UA 必须从 st.context.headers 显式转发。
"""

from __future__ import annotations

import json
import os

import requests

BASE = os.environ.get("AUTH_API_BASE", "http://127.0.0.1:8700")
_TIMEOUT = 5


def browser_context() -> dict:
    """当前浏览器会话的 UA/语言/客户端 IP（登录日志用）。

    - UA/语言：st.context.headers（真实浏览器请求头）
    - IP：登录门渲染的隐藏组件会直连认证服务 /auth/ping（CORS 已放行），
      认证服务看到的是浏览器真实局域网 IP，并写入 rip cookie（localhost 域
      不分端口共享），这里从 cookie 读回。没 ping 过（首次进入）则为空。
    """
    try:
        import streamlit as st
        headers = st.context.headers
        ip = st.context.cookies.get("rip", "")
        return {"user_agent": headers.get("user-agent", ""),
                "accept_language": headers.get("accept-language", ""),
                "client_ip": ip}
    except Exception:
        return {"user_agent": "", "accept_language": "", "client_ip": ""}


def ping_html(hostname_part: str, front_host: str) -> str:
    """登录门用的隐藏 iframe：浏览器直连 /auth/ping 写 rip cookie。

    三个跨域要点（都是实测踩过的）：
    1. ping 必须与访问前台的**同一主机名**（cookie 不跨主机名），但 iframe
       （srcdoc，跨域）**读不到** parent.location.href——主机名由服务端从
       请求 Host 头取好后传进来（hostname_part，不含端口）；
    2. iframe 对父页面只能"写"location（href 赋值/reload），"读"会抛
       SecurityError——整个脚本不得读 parent.location；导航目标要带前台
       **完整 host（含端口）**（front_host），否则协议相对 URL 会落到 80 端口；
    3. 防刷新循环的标记放 URL（?rip=1，跨刷新持久），不能放 session_state
       （整页刷新即清零，会无限循环）。
    """
    admin_port = os.environ.get("AUTH_ADMIN_PORT", "8700")
    return (f'<script>'
            f'const go = () => {{ parent.location.href = "//{front_host}/?rip=1"; }};'
            f'fetch("//{hostname_part}:{admin_port}/auth/ping",'
            f' {{credentials: "include"}}).then(go).catch(go);'
            f'</script>')


def persist_login_html(username: str, proof: str, front_host: str) -> str:
    """登录成功后渲染的隐藏 iframe：浏览器直连认证服务，凭一次性 proof
    换取 30 天 front_auth Cookie（Cookie 不区分端口，同域跨端口共享），
    实现"重启/刷新后仍保持登录，直到主动退出或清理浏览器"。

    认证服务地址用主机名（不含前台端口，否则拼出双端口畸形 URL）；
    back 回跳地址保留前台完整 host（含前台端口）。
    """
    admin_port = os.environ.get("AUTH_ADMIN_PORT", "8700")
    from urllib.parse import quote
    hostname = front_host.split(":")[0]
    back = quote(f"//{front_host}/?login=1")
    return (f'<script>'
            f'parent.location.href = "//{hostname}:{admin_port}'
            f'/auth/persist-login?username={quote(username)}'
            f'&proof={quote(proof)}&back={back}";'
            f'</script>')


def clear_cookie_html(front_host: str) -> str:
    """退出登录时渲染的隐藏 iframe：删除 front_auth Cookie 后回跳前台。"""
    admin_port = os.environ.get("AUTH_ADMIN_PORT", "8700")
    hostname = front_host.split(":")[0]
    from urllib.parse import quote
    back = quote(f"//{front_host}/?logout=1")
    return (f'<script>'
            f'parent.location.href = "//{hostname}:{admin_port}'
            f'/auth/clear-front-cookie?back={back}";</script>')


def _post_json(path: str, body: dict) -> tuple[dict | None, str]:
    """返回 (响应数据, 错误信息)。失败时 data 可能为部分响应（含 detail）。"""
    try:
        resp = requests.post(f"{BASE}{path}", json=body, timeout=_TIMEOUT)
    except requests.RequestException:
        return None, "认证服务未响应（8700 端口），请先运行 bash start.sh 启动管理后台"
    try:
        data = resp.json()
    except ValueError:
        return None, "认证服务返回异常"
    if resp.status_code >= 400 or not data.get("ok", False):
        return data, str(data.get("detail", "操作失败"))
    return data, ""


def _get_json(path: str) -> tuple[dict | None, str]:
    try:
        resp = requests.get(f"{BASE}{path}", timeout=_TIMEOUT)
    except requests.RequestException:
        return None, "认证服务未响应（8700 端口），请先运行 bash start.sh 启动管理后台"
    try:
        data = resp.json()
    except ValueError:
        return None, "认证服务返回异常"
    if resp.status_code >= 400:
        return data, str(data.get("detail", "请求失败"))
    return data, ""


def bootstrap() -> dict | None:
    data, _ = _get_json("/auth/bootstrap")
    return data


def bootstrap_admin(username: str, password: str, password_confirm: str) -> tuple[dict | None, str]:
    return _post_json("/auth/bootstrap-admin", {
        "username": username, "password": password,
        "password_confirm": password_confirm, **browser_context(),
    })


def register(username: str, password: str, password_confirm: str,
             department_id: int, real_name: str = "", note: str = "") -> tuple[dict | None, str]:
    return _post_json("/auth/register", {
        "username": username, "password": password,
        "password_confirm": password_confirm, "department_id": department_id,
        "real_name": real_name, "note": note,
        **browser_context(),
    })


def login(username: str, password: str) -> tuple[dict | None, str]:
    return _post_json("/auth/login", {"username": username, "password": password,
                                      **browser_context()})


def change_password(username: str, old_password: str, new_password: str,
                    new_password_confirm: str) -> tuple[dict | None, str]:
    return _post_json("/auth/change-password", {
        "username": username, "old_password": old_password,
        "new_password": new_password, "new_password_confirm": new_password_confirm,
        **browser_context()})


def update_self_profile(username: str, real_name: str, note: str,
                        session_cookie: str = "") -> tuple[dict | None, str]:
    return _post_json("/auth/profile", {
        "username": username, "real_name": real_name, "note": note,
        "front_auth": session_cookie,
        **browser_context()})


def logout(username: str) -> None:
    try:
        requests.post(f"{BASE}/auth/logout", json={"username": username,
                                                   **browser_context()},
                      timeout=_TIMEOUT)
    except requests.RequestException:
        pass


def get_prefs(username: str) -> dict | None:
    data, _ = _get_json(f"/auth/prefs?username={requests.utils.quote(username)}")
    return (data or {}).get("prefs") or {}


def save_prefs(username: str, settings: dict) -> None:
    # 偏好保存失败不影响主流程（下次登录会再写）
    try:
        requests.post(f"{BASE}/auth/prefs",
                      json={"username": username, "settings": settings},
                      timeout=_TIMEOUT)
    except requests.RequestException:
        pass


# ---------------------------------------------------------------- 术语映射（V3.9.2：全员可查、授权可编）
def term_map_list(session_cookie: str = "") -> tuple[dict, str]:
    """拉取映射表（所有登录员工可读）。返回 ({entries, settings}, 错误)。"""
    data, err = _get_json(f"/api/term-map?front_auth={requests.utils.quote(session_cookie or '')}")
    if err:
        return {}, err
    return data, ""


def term_map_logs(session_cookie: str = "", limit: int = 100) -> tuple[list[dict], str]:
    data, err = _get_json(f"/api/term-map/logs?front_auth="
                          f"{requests.utils.quote(session_cookie or '')}&limit={limit}")
    if err:
        return [], err
    return data.get("logs") or [], ""


def _term_map_post(path: str, session_cookie: str, extra: dict | None = None,
                   browser: bool = False) -> tuple[dict | None, str]:
    body = {"front_auth": session_cookie or "", **(extra or {})}
    if browser:
        body.update(browser_context())
    return _post_json(path, body)


def term_map_create(session_cookie: str, code: str, term: str, aliases=None,
                    category: str = "", note: str = "", sensitive: bool = False) -> tuple[dict | None, str]:
    data, err = _term_map_post("/api/term-map", session_cookie, {
        "code": code, "term": term, "aliases": list(aliases or []),
        "category": category, "note": note, "sensitive": bool(sensitive),
    }, browser=True)
    return data, err


def term_map_update(session_cookie: str, entry_id: int, code: str, term: str,
                    aliases=None, category: str = "", note: str = "",
                    sensitive: bool = False,
                    expected_revision: int | None = None) -> tuple[dict | None, str]:
    data, err = _term_map_post("/api/term-map/update", session_cookie, {
        "entry_id": entry_id, "code": code, "term": term,
        "aliases": list(aliases or []), "category": category, "note": note,
        "sensitive": bool(sensitive), "expected_revision": expected_revision,
    }, browser=True)
    return data, err


def term_map_toggle(session_cookie: str, entry_id: int, enabled: bool) -> tuple[dict | None, str]:
    return _term_map_post("/api/term-map/toggle", session_cookie,
                          {"entry_id": entry_id, "enabled": enabled}, browser=True)


def term_map_delete(session_cookie: str, entry_id: int) -> tuple[dict | None, str]:
    return _term_map_post("/api/term-map/delete", session_cookie,
                          {"entry_id": entry_id}, browser=True)


def term_map_import(session_cookie: str, rows: list[dict], mode: str = "skip") -> tuple[dict | None, str]:
    return _term_map_post("/api/term-map/import", session_cookie,
                          {"rows": rows, "mode": mode}, browser=True)


def term_map_set_settings(session_cookie: str, sensitive_outbound: bool) -> tuple[dict | None, str]:
    """拨动「敏感词出网替换」总开关。"""
    return _term_map_post("/api/term-map/settings", session_cookie,
                          {"sensitive_outbound": bool(sensitive_outbound)}, browser=True)
