"""侧边栏导航自动展开：Streamlit 1.67 把第 10 项之后的菜单折叠进「View N more」按钮。

本项目用 CSS 隐藏了该按钮以实现导航平铺（app.py 侧边栏样式区），被折叠的条目
因此永远不进入 DOM——2026-12-15 用户实测「插件管理菜单消失」（插件组恰好排最后，
模型配置/维护操作/系统状态/参数总览一同不可见）。本组件在主文档装一个
MutationObserver：凡出现「…more」按钮就程序化点击展开；展开后按钮文字变为
View less，不再命中，不会形成点击循环。Streamlit rerun 重建导航后按钮复现，
观察器会再次展开，平铺形态得以保持。
"""
from __future__ import annotations

import streamlit as st

_HTML = '<span class="sidebar-nav-expand-marker" aria-hidden="true"></span>'
_CSS = """
.sidebar-nav-expand-marker { display:block; width:1px; height:1px; pointer-events:none; }
"""

# 注意：JS 里的 \b 是正则词边界，必须用原始字符串，否则 Python 会把 \b 解释成退格符。
_JS = r"""
export default function(component) {
  // 单例守卫：Streamlit 每次 rerun 都会重新调用本函数，旧观察器不清理会随交互累积。
  if (globalThis.skyNavExpandObserver) globalThis.skyNavExpandObserver.disconnect();
  let scheduled = false;
  const expand = () => {
    scheduled = false;
    document.querySelectorAll('[data-testid="stSidebarNavViewButton"]').forEach((btn) => {
      if (/\bmore\b/i.test(btn.textContent || '')) btn.click();
    });
  };
  const observer = new MutationObserver(() => {
    if (!scheduled) { scheduled = true; setTimeout(expand, 80); }
  });
  observer.observe(document.body, { childList: true, subtree: true });
  globalThis.skyNavExpandObserver = observer;
  expand();
}
"""

_COMPONENT = st.components.v2.component(
    "sky_sidebar_nav_expand",
    html=_HTML,
    css=_CSS,
    js=_JS,
)


def render_sidebar_nav_expander() -> None:
    """每次侧边栏渲染调用一次；组件 JS 在主文档安装导航自动展开观察器。"""
    _COMPONENT(key="sidebar_nav_expand", height=1)
