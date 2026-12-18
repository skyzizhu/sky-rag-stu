"""Employee MCP settings, scoped to the signed-in employee and all their PATs."""
from dataclasses import replace
import logging
import sqlite3

from src import i18n, mcp_capabilities as caps
from src.branding import MCP_SERVER_NAME


def label(key):
    return _LABELS[key][{"zh-CN": 0, "zh-TW": 1, "en": 2, "ja": 3}.get(i18n.current_language(), 0)]


_LABELS = {
    "title": ("MCP 能力", "MCP 能力", "MCP tools", "MCP ツール管理"),
    "who": ("设置适用于你名下的所有 MCP 访问令牌，不影响网页问答和其他员工。", "設定適用於你名下的所有 MCP 存取權杖，不影響網頁問答和其他員工。", "Applies to all your MCP tokens. Web chat and other users are unaffected.", "自分の全 MCP トークンに適用します。Web チャットと他の社員には影響しません。"),
    "owner": ("当前账号", "目前帳號", "Account", "アカウント"),
    "changed": ("设置已在其他页面或后台更新。已重新加载，请核对后再保存。", "設定已在其他頁面或後台更新。已重新載入，請確認後再儲存。", "Settings changed elsewhere. Review the reloaded settings before saving.", "別の画面で設定が更新されました。再読み込みした内容を確認して保存してください。"),
    "preset": ("能力预设", "能力預設", "Tool preset", "プリセット"),
    "inherit": ("跟随管理员", "跟隨管理員", "Use admin default", "管理者の既定値"),
    "knowledge": ("仅知识检索", "僅知識檢索", "Knowledge only", "ナレッジ検索のみ"),
    "full": ("完整检索", "完整檢索", "Full retrieval", "すべての検索"),
    "custom": ("自定义", "自訂", "Custom", "カスタム"),
    "guide_inherit": ("默认跟随管理员。管理员调整默认预设后，你的工具会随之更新。", "預設跟隨管理員。管理員調整預設後，你的工具會隨之更新。", "Your tools follow changes to the admin default.", "管理者が既定値を変更すると、利用できるツールも変わります。"),
    "guide_knowledge": ("保留知识检索和引用来源，不启用文档清单和按编号读取。适合搭配 FTP 使用。", "保留知識檢索和引用來源，不啟用文件清單和依編號讀取。適合搭配 FTP。", "Keep knowledge tools and citations without document listing or reading by ID. Recommended with FTP.", "出典付きの検索を利用し、文書一覧と ID 読み取りを無効にします。FTP 併用時に適しています。"),
    "guide_full": ("启用当前模式下管理员允许的全部工具，文档访问权限保持不变。", "啟用目前模式中管理員允許的所有工具，文件存取權限不變。", "Use every tool allowed in this mode. Document access stays unchanged.", "このモードで許可された全ツールを利用します。文書の閲覧権限は変わりません。"),
    "guide_custom": ("可逐项开关工具。管理员关闭的工具无法自行开启。", "可逐項切換工具。管理員關閉的工具無法自行開啟。", "Choose individual tools. Tools disabled by an admin stay off.", "ツールを個別に選択できます。管理者が無効にしたツールは利用できません。"),
    "empty": ("此设置下没有可用工具。", "此設定下沒有可用工具。", "No tools are available with these settings.", "この設定では利用できるツールがありません。"),
    "cc_knowledge_search": ("检索原文片段", "檢索原文片段", "Search passages", "原文の検索"),
    "cc_knowledge_qa": ("知识问答", "知識問答", "Answer questions", "ナレッジ回答"),
    "cc_knowledge_digest": ("跨文档总结", "跨文件摘要", "Summarize sources", "複数文書の要約"),
    "cc_knowledge_status": ("查看服务状态", "查看服務狀態", "Check service status", "サービス状態"),
    "cc_list_documents": ("列举文档和查询文件清单", "列出文件和查詢清單", "List documents and inventories", "文書一覧と目録"),
    "cc_get_document": ("按编号读取文档全文或片段", "依編號讀取文件全文或片段", "Read documents by ID", "ID で全文や抜粋を取得"),
    "docs": ("文档工具", "文件工具", "Document tools", "文書ツール"),
    "group": ("知识与服务", "知識與服務", "Knowledge and status", "ナレッジと状態"),
    "locked": ("管理员已关闭", "管理員已關閉", "Disabled by admin", "管理者が無効化"),
    "count": ("当前模式 {mode}，保存后可用 {n} 项工具", "目前模式 {mode}，儲存後可用 {n} 項工具", "Mode {mode} · {n} tools after saving", "モード {mode}　保存後に使えるツール数 {n}"),
    "save": ("保存设置", "儲存設定", "Save settings", "設定を保存"),
    "done": ("已保存。下一次调用生效。若工具列表没有更新，请刷新或重新连接 Agent。", "已儲存。下次呼叫生效。若工具清單沒有更新，請重新連線。", "Saved. Applies on the next call. Refresh or reconnect if your agent caches the list.", "保存しました。次の呼び出しで反映します。一覧が古い場合は再接続してください。"),
    "error": ("无法读取或保存设置，请刷新页面或联系管理员。", "無法讀取或儲存設定，請重新整理或聯絡管理員。", "Cannot load or save settings. Refresh or contact an admin.", "設定を読み込みまたは保存できません。再読み込みするか管理者に連絡してください。"),
}


def render(st, username):
    st.markdown(f'<div class="section-title">{label("title")}</div>', unsafe_allow_html=True)
    st.caption(f'`{MCP_SERVER_NAME}`  ·  {label("who")}')
    try:
        if not username:
            raise PermissionError
        policy = caps.read(username)
        st.caption(f'{label("owner")}　{username}')
        previous = st.session_state.get("mcp_pref:snapshot")
        if previous is not None and previous != policy:
            # Discard pending widget actions as well as stale draft values.
            if previous.owner_id == policy.owner_id:
                st.warning(label("changed"))
            for key in list(st.session_state):
                if key.startswith("mcp_pref:"):
                    st.session_state.pop(key, None)
        st.session_state["mcp_pref:snapshot"] = policy
        _controls(st, username, policy)
    except caps.StaleSettings:
        st.rerun()
    except (OSError, sqlite3.Error, ValueError):
        logging.getLogger(__name__).exception("Cannot read or save MCP preferences")
        st.error(label("error"))


def _controls(st, username, policy):
    mode = caps.configured_mode()
    tools = caps.MODE_TOOLS[mode]
    prefix = f"mcp_pref:{policy.owner_id}:{mode}:"
    choices = ("inherit", *caps.PRESETS, "custom")
    def title(name):
        return label(name) if name != "inherit" else f'{label(name)} ({label(policy.default)})'

    preset = st.radio(label("preset"), choices, index=choices.index(policy.preset),
                      format_func=title, horizontal=True, key=prefix+"preset")
    st.caption(label("guide_" + preset))
    if preset == "inherit":
        st.caption(label("guide_" + policy.default))
    custom = preset == "custom"
    selected = policy.selection() if custom else policy.selection(preset)
    # Keep personal choices for tools in the other server mode.
    enabled = set(selected.difference(tools))
    for group, docs in (("group", False), ("docs", True)):
        with st.container(border=True):
            st.markdown(f"**{label(group)}**")
            for name in tools:
                if (name in caps.DOCUMENTS) != docs:
                    continue
                locked = name not in policy.allowed
                text = f"{label(name)}  ·  {name}"
                if locked:
                    text += f' ({label("locked")})'
                on = st.toggle(text, value=name in selected, disabled=locked or not custom,
                               key=prefix+f"{preset}:{name}:{int(locked)}:{int(name in selected)}")
                if not locked and on:
                    enabled.add(name)
    effective = enabled.intersection(tools)
    st.caption(label("count").format(mode=mode, n=len(effective)))
    if not effective:
        st.warning(label("empty"))
    if st.button(label("save"), type="primary", key=prefix+"save"):
        caps.save(username, preset, sorted(enabled) if custom else (), expected=policy)
        st.session_state["mcp_pref:snapshot"] = replace(
            policy, preset=preset, custom=frozenset(enabled) if custom else frozenset())
        st.success(label("done"))
