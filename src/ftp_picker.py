"""Session-local FTP explorer. Browser messages carry virtual paths, never credentials."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
import secrets
import time

from src import ftp_accounts as accounts, ftp_import as ftp, i18n
from src.ftp_i18n import explorer_labels, ft, problem_text


@lru_cache(maxsize=1)
def _component():
    import streamlit as st

    module = Path(__file__)
    return st.components.v2.component(
        "sky_ftp_explorer", html='<div class="explorer"></div>',
        css=module.with_name("ftp_explorer.css").read_text(encoding="utf-8"),
        js=module.with_name("ftp_explorer.js").read_text(encoding="utf-8"),
    )


def _render(data, key):
    result = _component()(data=data, key=key, on_action_change=lambda: None, height="content")
    return result.action if result else None


@dataclass
class Browser:
    revision: str
    uid: str = field(default_factory=lambda: secrets.token_hex(10))
    token: str = field(default_factory=lambda: secrets.token_hex(12))
    path: str = "/"
    loaded: bool = False
    rows: dict = field(default_factory=dict)
    branches: dict = field(default_factory=dict)
    selected: dict = field(default_factory=dict)
    history: list = field(default_factory=list)
    cursor: int = -1
    error: str = ""
    nav: accounts.Navigation = field(default_factory=accounts.Navigation)
    lookup_key: tuple | None = None
    lookup_until: float = 0
    records: dict | None = None

    def data(self, alias, ready=False, badges=None):
        language = i18n.current_language()
        return dict(token=self.token, alias=alias, path=self.path, loaded=self.loaded,
                    back=self.cursor > 0, forward=self.cursor + 1 < len(self.history),
                    language=language, labels=explorer_labels(language), ready=ready,
                    favorites=self.nav.favorites, recent=self.nav.recent,
                    restore=self.nav.recent[0] if self.nav.recent else "/",
                    badges=badges or {}, branches=self.branches, error=problem_text(self.error), maxFiles=ftp.MAX_FILES, maxBytes=ftp.MAX_BYTES,
                    entries=[dict(row, allowed=ftp.supported(row)) for row in self.rows.values()],
                    selected=[dict(path=path, size=row["size"]) for path, row in self.selected.items()])

    def choose(self, paths):
        # The only valid choices come from this listing or a previously checked file.
        if not isinstance(paths, list) or len(paths) > ftp.MAX_FILES:
            raise ftp.ImportProblem("每批最多选择 20 个文件。")
        picked = {}
        for path in paths:
            if not isinstance(path, str) or path in picked:
                raise ftp.ImportProblem("文件选择无效，请重新选择。")
            parent, _, name = path.rpartition("/")
            row = self.rows.get(name) if (parent or "/") == self.path else self.selected.get(path)
            if not row or not ftp.supported(row) or not path.startswith("/") or "//" in path:
                raise ftp.ImportProblem("文件不在当前可选范围内，请刷新后重选。")
            picked[path] = row
        if sum(max(0, row["size"] or 0) for row in picked.values()) > ftp.MAX_BYTES:
            raise ftp.ImportProblem("选择的文件超过 200 MB，请分批导入。")
        self.selected = picked

    def open(self, client, site, target, step=0):
        if step:
            if type(step) is not int or abs(step) != 1 or not 0 <= self.cursor + step < len(self.history):
                raise ftp.ImportProblem("浏览历史已变化，请重新选择目录。")
            target = self.history[self.cursor + step]
        target = "/" + "/".join(ftp.parts(target))
        branches = {}
        rows = ftp.browse(client, site, target, branches=branches)
        # Keep only bounded, visited parts of the tree. There is no recursive FTP scan.
        for path in branches:
            self.branches.pop(path, None)
        self.branches.update(branches)
        while len(self.branches) > len(branches) and (
                len(self.branches) > 80 or sum(map(len, self.branches.values())) > 25000):
            self.branches.pop(next(iter(self.branches)))
        if step:
            self.cursor += step
        elif not self.loaded or target != self.path:
            self.history = (self.history[:self.cursor + 1] + [target])[-50:]
            self.cursor = len(self.history) - 1
        self.lookup_key = None
        self.path, self.rows, self.loaded = target, rows, True
        for path, row in list(self.selected.items()):
            parent, _, name = path.rpartition("/")
            if (parent or "/") == target and rows.get(name) != row:
                del self.selected[path]
                self.error = "部分文件已移动或发生变化，已取消相应勾选，请核对。"


def file_status(row, records, site_id, digest=None):
    """Published metadata gives a hint. Only a downloaded SHA-256 verifies the bytes."""
    if records is None:
        return "unknown"
    if not records:
        return "missing"
    if digest and any(r.get("sha256") == digest and (not site_id or r.get("site_id") in (None, site_id))
                      for r in records):
        return "verified"
    same_site = [r for r in records if site_id and r.get("site_id") == site_id]
    if not same_site:
        return "legacy" if any(not site_id or not r.get("site_id") for r in records) else "missing"
    newest = max(same_site, key=lambda r: r.get("imported_at") or "")
    if digest and newest.get("sha256"):
        return "changed"
    size, stamp = row.get("size"), row.get("modified")
    if (size is not None and newest.get("bytes") not in (None, size)
            or stamp and newest.get("modified") and stamp != newest["modified"]):
        return "changed"
    if size is None or newest.get("bytes") is None or not stamp or not newest.get("modified"):
        return "legacy"
    return "indexed"


def visible_records(store, filters, alias, paths, site_id):
    from qdrant_client.http.exceptions import ApiException
    from src.vector_store import VectorStoreError

    if not paths:
        return {}
    if not filters or not filters.get("__viewer__", {}).get("username"):
        return None
    result = {}
    try:
        # One projected query for this folder, never one per file. Ignore unpublished cards.
        # Different employees may use different aliases for the same server and root.
        query = {**filters, "status": "active", "ftp_origin.path": paths}
        for payload in store.iter_payloads(query, ["ftp_origin"]):
            origin = payload.get("ftp_origin")
            if (isinstance(origin, dict) and origin.get("path") in paths
                    and (origin.get("server") == alias or (site_id and origin.get("site_id") == site_id))):
                path = origin["path"]
                records = result.setdefault(path, [])
                if origin not in records:
                    records.append(origin)
    except (ApiException, VectorStoreError, OSError, ValueError):
        return None
    return result


def statuses(browser, profile, store, viewer, batch, running):
    from src import index_epoch

    paths = {browser.path.rstrip("/") + "/" + name: row
             for name, row in browser.rows.items() if ftp.supported(row)}
    if not paths or store is None or viewer is None:
        return {}
    filters = viewer()
    site_id = profile.site_id or (batch[3][0].get("site_id", "") if batch and batch[3] else "")
    key = (browser.path, profile.revision, site_id, filters, index_epoch.current())
    if browser.lookup_key != key or time.monotonic() >= browser.lookup_until:
        browser.records = visible_records(store, filters, profile.site.alias, set(paths), site_id)
        browser.lookup_key = key
        browser.lookup_until = time.monotonic() + 15
    digests = {item["path"]: item["sha256"] for item in batch[3]} if batch else {}
    return {row["name"]: "running" if path in running else file_status(
        row, None if browser.records is None else browser.records.get(path, []),
        site_id, digests.get(path)) for path, row in paths.items()}


def remember(browser, username, profile, action, path):
    if profile.navigation is None:
        browser.nav = browser.nav.update(action, path)
    else:
        browser.nav = accounts.remember(username, profile, action, path)


def open_folder(st, username, profile, trial, browser, event):
    target = event.get("path")
    restoring = not browser.loaded and browser.nav.recent and target == browser.nav.recent[0] != "/"
    connected = False
    try:
        with st.spinner(ft("opening")), accounts.connect(username, profile, trial) as client:
            connected = True
            browser.open(client, profile.site, target, event.get("step", 0))
    except ftp.ImportProblem:
        if not restoring or not connected:
            raise
        # Use a fresh connection after a failed FTP listing.
        with accounts.connect(username, profile, trial) as client:
            browser.open(client, profile.site, "/")
        browser.error = "上次访问的目录不可用，已返回根目录。"
    try:
        remember(browser, username, profile, "open", browser.path)
    except ftp.ImportProblem as exc:
        # An optional shortcut write must not bypass the subsequent snapshot check.
        browser.error = str(exc)


def clear(st):
    for key in list(st.session_state):
        if key.startswith("ftp_pick_"):
            st.session_state.pop(key, None)


def discard_batch(st, *, submitted=False, paths=()):
    """Keep the same component and directory. The job owns submitted bytes."""
    state = st.session_state
    state.pop("ftp_pick_batch", None)
    state.pop("ftp_pick_deadline", None)
    if browser := state.get("ftp_pick_browser"):
        if submitted:
            browser.selected.clear()
            browser.lookup_key = None
            if paths and state.get("my_ingest_job_id"):
                state["ftp_pick_job"] = (state["my_ingest_job_id"], browser.uid, set(paths))
        browser.token = secrets.token_hex(12)
        browser.error = ""


def pick(st, username, store=None, viewer=None):
    try:
        return _picker(st, username, store, viewer)
    except ftp.ImportProblem as exc:
        clear(st)
        st.error(problem_text(exc))
        return None


def _picker(st, username, store, viewer):
    state = st.session_state
    # Remove any login widgets left over from a pre-upgrade session.
    state.pop("ftp_pick_user", None)
    state.pop("ftp_pick_password", None)
    if state.get("ftp_pick_owner") != username:
        clear(st)
    if not username:
        return None
    state["ftp_pick_owner"] = username
    sites = accounts.saved(username)
    trial = accounts.current_trial(state, accounts.owner_id(username), sites)
    if trial:
        sites[trial.profile.site.alias] = trial.profile
    if not sites:
        clear(st)
        st.info(ft("no_sites"))
        return None
    batch = state.get("ftp_pick_batch")
    if batch and (batch[0] not in sites or sites[batch[0]].revision != batch[1]):
        clear(st)
        state["ftp_pick_owner"] = username
        st.warning(ft("invalidated"))
        batch = None
    if batch and time.monotonic() >= state.get("ftp_pick_deadline", 0):
        discard_batch(st)
        st.warning(ft("expired"))
        batch = None

    aliases = list(sites)
    if trial:
        aliases.remove(trial.profile.site.alias)
        aliases.insert(0, trial.profile.site.alias)
    default = aliases[0] if trial else max(aliases, key=lambda a: getattr(sites[a].navigation, "visited", 0))
    if state.get("ftp_pick_alias") not in aliases:
        state["ftp_pick_alias"] = default
    alias = st.selectbox(ft("sites"), aliases, key="ftp_pick_alias")
    profile = sites[alias]
    site = profile.site
    temporary = trial and trial.profile == profile
    caption = ft("temporary" if temporary else "personal")
    st.caption(f"{caption}　·　{site.protocol.upper()}　·　{site.host}　·　{ft('readonly')}")
    if site.protocol == "ftp":
        st.warning(ft("insecure"))

    browser = state.get("ftp_pick_browser")
    if not browser or browser.revision != profile.revision or (batch and batch[0] != alias):
        discard_batch(st)
        batch = None
        browser = state["ftp_pick_browser"] = Browser(profile.revision)
    if profile.navigation is not None:
        browser.nav = profile.navigation
    running = set()
    if pending := state.get("ftp_pick_job"):
        from src import ingest_jobs
        job = ingest_jobs.get(pending[0])
        if not job or job.status != "running" or job.username != username:
            state.pop("ftp_pick_job", None)
            browser.lookup_key = None
        elif pending[1] == browser.uid:
            running = pending[2]
    badges = statuses(browser, profile, store, viewer, batch, running)
    event = _render(browser.data(alias, ready=bool(batch), badges=badges), "ftp_pick_view_" + browser.uid)
    if not isinstance(event, dict) or event.get("token") != browser.token:
        if not batch:
            return None
        _, _, files, origins = batch
        st.caption(ft("snapshot"))
        if st.button(ft("cancel_preview"), key="ftp_pick_cancel"):
            discard_batch(st)
            st.rerun()
        return files, origins

    browser.token = secrets.token_hex(12)
    browser.error = ""
    try:
        # Never show a confirmation for an earlier selection, even if a new fetch fails.
        if batch and (event.get("action") not in ("open", "pin", "unpin") or event.get("selected") != list(browser.selected)):
            discard_batch(st)
        browser.choose(event.get("selected"))
        if event.get("action") in ("pin", "unpin"):
            path = event.get("path")
            if (event["action"] == "pin" and browser.loaded and path == browser.path
                    or event["action"] == "unpin" and path in browser.nav.favorites):
                remember(browser, username, profile, event["action"], path)
        elif event.get("action") == "open":
            open_folder(st, username, profile, trial, browser, event)
            if batch and list(browser.selected) != [item["path"] for item in batch[3]]:
                state.pop("ftp_pick_batch", None)
                state.pop("ftp_pick_deadline", None)
        elif event.get("action") == "fetch" and browser.selected:
            selection = [(path.rpartition("/")[0] or "/", row)
                         for path, row in browser.selected.items()]
            progress = st.progress(0, text=ft("checking_files"))
            try:
                with accounts.connect(username, profile, trial) as client:
                    files, origins = ftp.download_batch(client, site, selection,
                        progress=lambda done, count: progress.progress(
                            done / count, text=ft("progress", done=done, count=count)))
            finally:
                progress.empty()
            site_id = accounts.origin_site_id(profile)
            for origin in origins:
                origin["site_id"] = site_id
            browser.lookup_key = None
            state["ftp_pick_batch"] = alias, profile.revision, files, origins
            state["ftp_pick_deadline"] = time.monotonic() + 600
    except ftp.ImportProblem as exc:
        browser.error = str(exc)
    st.rerun()
