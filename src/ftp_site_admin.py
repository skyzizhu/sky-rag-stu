"""个人 FTP 站点编辑器。插件安装权限与个人站点权限相互独立。"""
from __future__ import annotations

from datetime import datetime
import ftplib
import hashlib
import ssl

from src import ftp_accounts as accounts, ftp_import as ftp
from src.ftp_i18n import ft, problem_text

_PROTOCOLS = ("ftps", "ftps-implicit", "ftp")
_PREFIX = "ftp_admin_"


def inspect_certificate(username, site):
    """Read the public leaf certificate without ever logging in or opening a data channel."""
    accounts.check_endpoint(username, site)
    if site.protocol not in ("ftps", "ftps-implicit"):
        raise ftp.ImportProblem("只有 FTPS 站点可以读取证书。")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    cls = ftp.SecureFTP if site.protocol == "ftps" else ftp.ImplicitFTP
    client = cls(context=ctx, timeout=ftp.TIMEOUT, encoding=site.encoding)
    try:
        client.connect(site.host, site.port)
        if site.protocol == "ftps":
            client.auth()
        return ftp.certificate_info(client.sock.getpeercert(binary_form=True))
    except (ftplib.Error, EOFError, OSError, ValueError, ImportError):
        raise ftp.ImportProblem("无法读取有效证书。请检查主机、端口、TLS 模式、证书有效期及证书校验依赖。") from None
    finally:
        client.close()


def clear(st):
    for key in list(st.session_state):
        if key.startswith(_PREFIX):
            st.session_state.pop(key, None)


def _reset(st, owner, selection, message=None):
    st.session_state["ftp_admin_next"] = (owner, selection, message)
    st.rerun()


def render(st, column, username):
    state = st.session_state
    if state.get("ftp_admin_owner") != username:
        clear(st)
    if "ftp_admin_next" in state:
        owner, selection, message = state["ftp_admin_next"]
        clear(st)
        state.update(ftp_admin_owner=owner, ftp_admin_selection=selection, ftp_admin_notice=message)
    opened = bool(state.get("ftp_admin_owner"))
    if column.button(ft("hide") if opened else ft("sites"), key="site_settings_ftp",
                     width="stretch", type="secondary" if opened else "primary"):
        if opened:
            clear(st)
        else:
            state["ftp_admin_owner"] = username
        st.rerun()
    if not opened:
        return
    try:
        profiles = accounts.saved(username)
        trial = accounts.current_trial(state, accounts.owner_id(username), profiles)
        with st.container(border=True):
            _editor(st, username, profiles, trial)
    except ftp.ImportProblem as exc:
        st.error(problem_text(exc))


def _editor(st, username, sites, trial):
    state = st.session_state
    st.markdown("#### " + ft("sites"))
    st.caption(ft("private"))
    if notice := state.pop("ftp_admin_notice", None):
        st.success(notice)
    options = [*sites, ""]
    if state.get("ftp_admin_selection") not in options:
        selection = options[0]
        if trial:
            selection = trial.profile.site.alias if trial.base_revision else ""
        state["ftp_admin_selection"] = selection
    left, add, right = st.columns([3, 1, 1], vertical_alignment="bottom")
    new_label = "＋ " + ft("new")
    selection = left.selectbox(ft("saved"), options, format_func=lambda a: a or new_label,
                               key="ftp_admin_selection")
    if add.button(ft("new"), key="ftp_admin_add", disabled=not selection, width="stretch"):
        _reset(st, username, "")
    if right.button(ft("reload"), key="ftp_admin_reload", width="stretch"):
        _reset(st, username, selection)
    if state.get("ftp_admin_editing") != selection:
        for key in list(state):
            if key.startswith(_PREFIX) and key not in ("ftp_admin_owner", "ftp_admin_selection"):
                state.pop(key, None)
        state["ftp_admin_editing"] = selection
        state["ftp_admin_original"] = sites.get(selection)
    previous = state["ftp_admin_original"]
    if previous != sites.get(selection):
        st.warning(ft("changed"))
        return
    temporary = trial.profile if trial and (trial.profile.site.alias == selection or
                                            (not selection and trial.base_revision is None)) else None
    initial = temporary or previous
    original = initial.site if initial else ftp.Site("", "")
    left, right = st.columns(2)
    alias = left.text_input(ft("alias"), value=original.alias, placeholder="cc-ftp", max_chars=64,
                            key="ftp_admin_alias", disabled=bool(previous),
                            help=ft("alias_hint"))
    labels = {protocol: ft(protocol) for protocol in _PROTOCOLS}
    protocol = right.selectbox(ft("protocol"), _PROTOCOLS, index=_PROTOCOLS.index(original.protocol),
                               format_func=labels.get, key="ftp_admin_protocol")
    old_protocol = state.get("ftp_admin_last_protocol", original.protocol)
    if old_protocol != protocol:
        if state.get("ftp_admin_port", original.port) in (21, 990):
            state["ftp_admin_port"] = 990 if protocol == "ftps-implicit" else 21
        state.pop("ftp_admin_pin", None)
        state.pop("ftp_admin_cert", None)
    state["ftp_admin_last_protocol"] = protocol
    host = left.text_input(ft("host"), value=original.host, placeholder=ft("host_hint"),
                           key="ftp_admin_host").strip()
    state.setdefault("ftp_admin_port", original.port)
    port = right.number_input(ft("port"), min_value=1, max_value=65535, step=1, key="ftp_admin_port")
    root = left.text_input(ft("root"), value=original.root, key="ftp_admin_root")
    encodings = ["utf-8", "gb18030", "gbk"]
    encoding = right.selectbox(ft("encoding"), encodings, index=encodings.index(original.encoding),
                               key="ftp_admin_encoding")
    endpoint = (protocol, host, port)
    if state.get("ftp_admin_endpoint", endpoint) != endpoint:
        state["ftp_admin_pin"] = ""
        state.pop("ftp_admin_cert", None)
    state["ftp_admin_endpoint"] = endpoint
    item = dict(host=host, protocol=protocol, port=port, root=root.strip(), encoding=encoding)
    if protocol == "ftp":
        st.warning(ft("insecure"))
    else:
        item["tls_sha256"] = _certificate_fields(st, username, alias.strip(), item, original)
    draft = None
    try:
        draft = ftp.parse_site(alias.strip(), item)
    except ftp.ImportProblem as exc:
        if host or alias:
            st.info(problem_text(exc))

    _credentials(st, username, draft, previous, initial, trial)
    if previous:
        if st.button(ft("delete"), key="ftp_admin_delete", width="stretch"):
            state["ftp_admin_deleting"] = True
        if state.get("ftp_admin_deleting"):
            st.warning(ft("remove_question", alias=previous.site.alias))
            yes, no = st.columns(2)
            if yes.button(ft("remove_yes"), key="ftp_admin_confirm_delete", type="primary"):
                accounts.remove(username, previous)
                if temporary:
                    state.pop(accounts.TRIAL_KEY, None)
                _reset(st, username, "", ft("removed", alias=previous.site.alias))
            if no.button(ft("cancel"), key="ftp_admin_cancel_delete"):
                state.pop("ftp_admin_deleting", None)
                st.rerun()


def _certificate_fields(st, username, alias, item, original):
    state = st.session_state
    state.setdefault("ftp_admin_pin", original.tls_sha256)
    if "ftp_admin_adopt" in state:
        state["ftp_admin_pin"] = state.pop("ftp_admin_adopt")
    pin = st.text_input(ft("fingerprint"), key="ftp_admin_pin",
                        placeholder=ft("pin_hint"))
    st.caption(ft("pin_help"))
    if st.button(ft("inspect"), key="ftp_admin_inspect", disabled=not item["host"]):
        state.pop("ftp_admin_cert", None)
        site = ftp.parse_site(alias or "preview", item)
        with st.spinner(ft("reading")):
            state["ftp_admin_cert"] = inspect_certificate(username, site)
    if state.get("ftp_admin_cert"):
        fingerprint, expiry = state["ftp_admin_cert"]
        st.text(ft("expires", expiry=expiry))
        st.code("\n".join(fingerprint[i:i+16] for i in range(0, 64, 16)), language=None)
        if fingerprint == original.tls_sha256:
            st.caption(ft("match"))
        elif original.tls_sha256:
            st.warning(ft("different"))
        verified = st.checkbox(ft("verified"),
                               key=f"ftp_admin_verified_{fingerprint}")
        if st.button(ft("adopt"), disabled=not verified, key="ftp_admin_adopt_button") and verified:
            state["ftp_admin_adopt"] = fingerprint
            state.pop("ftp_admin_cert", None)
            st.rerun()
    return pin



def _credentials(st, username, draft, previous, initial, trial):
    state = st.session_state
    token = hashlib.sha256(repr(draft).encode()).hexdigest()[:16]
    if state.get("ftp_admin_result", (None,))[0] != token:
        state.pop("ftp_admin_result", None)
    form_id = f"{token}_{state.get('ftp_admin_attempt', 0)}"
    with st.form(f"ftp_admin_auth_{form_id}", clear_on_submit=True):
        st.markdown("**" + ft("account") + "**")
        st.caption(ft("save_hint"))
        user_default = state.get("ftp_admin_login", initial.login if initial else "")
        can_reuse = initial and draft and initial.site.host == draft.host
        left, right = st.columns(2)
        login = left.text_input(ft("user"), value=user_default, key="ftp_admin_user_" + form_id)
        password = right.text_input(ft("password"), type="password", key="ftp_admin_password_" + form_id,
            placeholder=ft("reuse") if can_reuse else ft("enter_password"))
        test, save = st.columns(2)
        check = test.form_submit_button(ft("test"), width="stretch", disabled=not draft)
        persist = save.form_submit_button(ft("save"), type="primary", width="stretch", disabled=not draft)
    if (check or persist) and draft:
        state["ftp_admin_login"] = login.strip()
        state["ftp_admin_attempt"] = state.get("ftp_admin_attempt", 0) + 1
        try:
            with st.spinner(ft("checking")):
                result = accounts.verify(username, previous, draft, login, password,
                                         persist=persist, trial=trial)
        except ftp.ImportProblem as exc:
            if trial and trial.profile.site.alias == draft.alias:
                state.pop(accounts.TRIAL_KEY, None)
            state["ftp_admin_result"] = token, False, str(exc)
        else:
            if persist:
                if trial and trial.profile.site.alias == draft.alias:
                    state.pop(accounts.TRIAL_KEY, None)
                _reset(st, username, draft.alias, ft("success", alias=draft.alias))
            else:
                state[accounts.TRIAL_KEY] = result
                state["ftp_admin_result"] = token, True, datetime.now().strftime("%H:%M:%S")
        st.rerun()
    if result := state.get("ftp_admin_result"):
        if result[1]:
            st.success(result[2] + " " + ft("trial_ok"))
        else:
            st.error(problem_text(result[2]) + " " + ft("unsaved"))
    if trial and st.button(ft("discard"), key="ftp_admin_discard"):
        state.pop(accounts.TRIAL_KEY, None)
        _reset(st, username, previous.site.alias if previous else "")
