"""No FTP sockets. Exercise the same listing, download and publication paths as the plugin."""
from __future__ import annotations

import ftplib
import hashlib
import json
from pathlib import Path
import ssl
import unittest
from unittest import mock

from src import ftp_accounts as accounts, ftp_import as ftp, ftp_picker, plugin
from tests._helpers import IngestHarness, isolate_app_settings


class Server:
    content = ("# 验收方案\n\n新园区交付要求提供现场验收证明和签字记录。" * 8).encode()
    modified = "20261215120000"

    def __init__(self):
        self.calls = []

    def retrlines(self, command, receive):
        self.calls.append(command)
        if command == "MLSD /docs":
            for line in ("type=cdir; .", "type=dir; 项目", "type=OS.unix=slink; 链接",
                         "type=dir; ..", "type=file; evil/secret.md", "type=dir; ..\\secret"):
                receive(line)
        elif command == "MLSD /docs/项目":
            receive(f"Type=file;Size={len(self.content)};Modify={self.modified}; 方案.md")
            receive("type=file;size=30; _info.md")
            receive("type=file;size=28; demo.exe")
        else:
            raise AssertionError(command)

    def retrbinary(self, command, receive, blocksize):
        self.calls.append(command)
        assert command == "RETR /docs/项目/方案.md"
        receive(self.content[:6])
        receive(self.content[6:])


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.site = ftp.Site("cc-ftp", "server.invalid", root="/docs")
        self.client = Server()

    def selection(self):
        rows = ftp.browse(self.client, self.site, "/项目/")
        return [row for row in rows.values() if ftp.supported(row)]

    def test_origin_and_read_only(self):
        files, sources = ftp.download(self.client, self.site, "/项目", self.selection())
        self.assertEqual(files, [("方案.md", Server.content)])
        origin, = sources
        self.assertEqual(origin["server"], "cc-ftp")
        self.assertEqual(origin["path"], "/项目/方案.md")
        self.assertEqual(origin["sha256"], hashlib.sha256(Server.content).hexdigest())
        self.assertNotIn("server.invalid", str(origin))
        self.assertTrue(all(c.startswith(("MLSD ", "RETR ")) for c in self.client.calls))

    def test_traversal_unknown_and_links(self):
        self.assertEqual(list(ftp.browse(self.client, self.site, "/")), ["项目"])
        for path in ("/链接", "/../x", "x", "//x", "/a//b", "/a\\b", "/a\r\nDELE x", "/C:", "/NUL.txt"):
            with self.subTest(path=path), self.assertRaises(ftp.ImportProblem):
                ftp.browse(self.client, self.site, path)
        for name in ("../../x.md", "x.exe", "x.md\nNOOP", "_INFO.md", "NUL.md", "x.md:evil.md"):
            with self.assertRaises(ftp.ImportProblem):
                ftp.download(self.client, self.site, "/", [ftp.entry(name, "file")])

    def test_changed_and_partial_transfers(self):
        chosen = self.selection()
        self.client.modified = "20261215130000"
        with self.assertRaises(ftp.ImportProblem):
            ftp.download(self.client, self.site, "/项目", chosen)
        self.assertFalse(any(c.startswith("RETR") for c in self.client.calls))
        self.client.modified = Server.modified
        self.client.retrbinary = lambda cmd, receive, size: receive(b"short")
        with self.assertRaises(ftp.ImportProblem):
            ftp.download(self.client, self.site, "/项目", chosen)
        def changed(cmd, receive, size):
            receive(Server.content)
            self.client.modified = "20261216000000"
        self.client.retrbinary = changed
        with self.assertRaises(ftp.ImportProblem):
            ftp.download(self.client, self.site, "/项目", chosen)

    def test_bounds_and_list_fallback(self):
        client = mock.Mock()
        def legacy(cmd, receive):
            if cmd.startswith("MLSD"):
                raise ftplib.error_perm("502 unsupported")
            receive("-rw-r--r-- 1 ftp ftp 20 Dec 15 10:00 data.txt")
        client.retrlines.side_effect = legacy
        chosen = list(ftp.browse(client, self.site, "/").values())
        self.assertEqual(chosen, [ftp.entry("data.txt", "file", 20)])
        client.retrbinary.side_effect = lambda cmd, receive, size: receive(b"x" * 21)
        with mock.patch.object(ftp, "MAX_BYTES", 20), self.assertRaises(ftp.ImportProblem):
            ftp.download(client, self.site, "/", chosen)
        with self.assertRaises(ftp.ImportProblem):
            ftp.download(client, self.site, "/", chosen * 21)

    def test_tls_login_cleanup_and_redacted_errors(self):
        with mock.patch.object(ftp, "SecureFTP") as factory:
            client = factory.return_value
            with ftp.connection(self.site, "li", "fixture"):
                pass
            self.assertEqual(factory.call_args.kwargs["context"].verify_mode, ssl.CERT_REQUIRED)
            client.prot_p.assert_called_once()
            client.close.assert_called_once()
            client.login.side_effect = ftplib.error_perm("530 fixture")
            with self.assertRaises(ftp.ImportProblem) as error:
                with ftp.connection(self.site, "li", "fixture"):
                    self.fail()
            self.assertNotIn("fixture", str(error.exception))
            self.assertEqual(client.close.call_count, 2)
            client.connect.side_effect = ssl.SSLCertVerificationError("fixture")
            with self.assertRaisesRegex(ftp.ImportProblem, "证书"):
                with ftp.connection(self.site, "li", "fixture"):
                    self.fail()
            self.assertEqual(client.close.call_count, 3)

    def test_picker_rejects_stale_owner_and_changed_config(self):
        state = {"ftp_pick_owner": "li", "ftp_pick_password": "fixture",
                 "ftp_pick_batch": ("cc-ftp", "old", [], [])}
        st = mock.MagicMock()
        st.selectbox.return_value = "cc-ftp"
        with mock.patch.object(accounts, "saved") as sites, mock.patch.object(accounts, "owner_id", return_value=1), \
             mock.patch.object(ftp_picker, "_render", return_value=None):
            st.session_state = state
            sites.return_value = {"cc-ftp": accounts.Profile(1, self.site, "test", "new")}
            self.assertIsNone(ftp_picker.pick(st, "li"))
            self.assertNotIn("ftp_pick_batch", state)
            self.assertFalse(state["ftp_pick_browser"].loaded)
            state.update(ftp_pick_owner="li", ftp_pick_password="fixture")
            sites.return_value = {}
            self.assertIsNone(ftp_picker.pick(st, "other"))
            self.assertNotIn("ftp_pick_password", state)

    def test_browse_select_and_preview_drops_password(self):
        from contextlib import nullcontext
        class Rerun(Exception):
            pass

        st = mock.MagicMock()
        st.rerun.side_effect = Rerun
        state = st.session_state = {}
        st.selectbox.return_value = "cc-ftp"
        st.button.return_value = False
        events = iter([("open", "/", []), ("open", "/项目", []), ("fetch", "/项目", ["/项目/方案.md"])])
        def handle(data, key):
            action, path, selected = next(events)
            if action == "fetch":
                self.assertEqual(data["branches"], {"/": ["项目"], "/项目": []})
                self.assertEqual([r["name"] for r in data["entries"] if r["allowed"]], ["方案.md"])
            return dict(action=action, path=path, selected=selected, token=data["token"])
        profile = accounts.Profile(1, self.site, "test", "new", site_id="saved-test")
        with mock.patch.object(accounts, "saved", return_value={"cc-ftp": profile}), \
             mock.patch.object(accounts, "owner_id", return_value=1), \
             mock.patch.object(accounts, "connect", side_effect=lambda *a: nullcontext(self.client)):
            with mock.patch.object(ftp_picker, "_render", side_effect=handle):
                for _ in range(3):
                    with self.assertRaises(Rerun):
                        ftp_picker.pick(st, "li")
            state["ftp_pick_password"] = "fixture"
            browser = state["ftp_pick_browser"]
            rendered = mock.patch.object(ftp_picker, "_render", return_value=None)
            render = rendered.start()
            self.addCleanup(rendered.stop)
            self.client.calls.clear()
            files, origins = ftp_picker.pick(st, "li")
            self.assertEqual(self.client.calls, [])
            data, key = render.call_args.args
            self.assertEqual(key, "ftp_pick_view_" + browser.uid)
            self.assertTrue(data["ready"])
            self.assertEqual(data["path"], "/项目")
            self.assertEqual(files, [("方案.md", Server.content)])
            self.assertEqual(origins[0]["path"], "/项目/方案.md")
            self.assertNotIn("ftp_pick_password", state)
            self.assertEqual(list(state["ftp_pick_browser"].selected), ["/项目/方案.md"])
            st.button.return_value = True
            with self.assertRaises(Rerun):
                ftp_picker.pick(st, "li")
            self.assertNotIn("ftp_pick_batch", state)
            self.assertEqual(state["ftp_pick_browser"].path, "/项目")
            self.assertIs(state["ftp_pick_browser"], browser)
            self.assertEqual(self.client.calls, [])

    def test_preview_navigation_change_expiry_and_switch(self):
        from contextlib import nullcontext
        st = mock.MagicMock()
        st.button.return_value = False
        st.selectbox.return_value = "cc-ftp"
        b = ftp_picker.Browser("v1")
        b.open(self.client, self.site, "/项目")
        b.choose(["/项目/方案.md"])
        batch = ("cc-ftp", "v1", [("方案.md", Server.content)], [{"path": "/项目/方案.md"}])
        state = st.session_state = dict(ftp_pick_owner="li", ftp_pick_browser=b,
                                       ftp_pick_batch=batch, ftp_pick_deadline=float("inf"))
        sites = {name: accounts.Profile(1, ftp.Site(name, "server.invalid", root="/docs"), "li", revision)
                 for name, revision in (("cc-ftp", "v1"), ("other", "v2"))}
        with mock.patch.object(accounts, "saved", return_value=sites), \
             mock.patch.object(accounts, "owner_id", return_value=1), \
             mock.patch.object(accounts, "connect", side_effect=lambda *a: nullcontext(self.client)) as dial, \
             mock.patch.object(ftp_picker, "_render") as render:
            render.return_value = dict(action="open", path="/", selected=list(b.selected), token=b.token)
            ftp_picker.pick(st, "li")
            self.assertIs(state["ftp_pick_batch"], batch)
            self.assertEqual(b.path, "/")
            self.assertEqual(dial.call_count, 1)
            render.return_value = dict(action="change", selected=[], token=b.token)
            ftp_picker.pick(st, "li")
            self.assertNotIn("ftp_pick_batch", state)
            self.assertFalse(b.selected)
            render.return_value = None
            state.update(ftp_pick_batch=batch, ftp_pick_deadline=0)
            self.assertIsNone(ftp_picker.pick(st, "li"))
            self.assertNotIn("ftp_pick_batch", state)
            self.assertIs(state["ftp_pick_browser"], b)
            state.update(ftp_pick_batch=batch, ftp_pick_deadline=float("inf"))
            st.selectbox.return_value = "other"
            self.assertIsNone(ftp_picker.pick(st, "li"))
            self.assertNotIn("ftp_pick_batch", state)
            self.assertNotEqual(state["ftp_pick_browser"].uid, b.uid)
            self.assertEqual(dial.call_count, 1)

    def test_ftp_languages_and_explorer_labels(self):
        import re
        from src import ftp_i18n as lang, i18n
        self.assertEqual(set(lang.LANGS), set(i18n.LANGUAGES))
        js = Path(ftp_picker.__file__).with_name("ftp_explorer.js").read_text(encoding="utf-8")
        used = set(re.findall(r"\bL\.(\w+)", js))
        self.assertTrue(used)
        for key, row in lang.TEXT.items():
            self.assertEqual(len(row), len(i18n.LANGUAGES), key)
            for value in row:
                self.assertTrue(value.strip(), key)
                self.assertEqual(sorted(re.findall(r"{\w+}", value)), sorted(re.findall(r"{\w+}", row[0])), key)
        for value in lang.ERRORS.values():
            self.assertEqual(len(value), len(i18n.LANGUAGES)-1)
        for language, expected in zip(lang.LANGS, ("登录失败", "登入失敗", "sign-in failed", "ログインに失敗")):
            with mock.patch.object(i18n, "current_language", return_value=language):
                b = ftp_picker.Browser("id", error="连接失败，FTP 登录失败，请检查账号和密码。")
                data = b.data("cc-ftp")
                self.assertEqual(data["language"], language)
                self.assertEqual(used, set(data["labels"]))
                self.assertIn(expected, data["error"])
                self.assertEqual(lang.import_result("a.md" + lang.TEXT["changed_content"][0]),
                                 "a.md" + lang.ft("changed_content"))
                self.assertEqual(data["labels"]["search"], lang.ft("ui.search"))

    def test_restore_fallback_and_pinning_preserve_preview(self):
        from contextlib import nullcontext
        st = mock.MagicMock()
        st.selectbox.return_value = "cc-ftp"
        st.button.return_value = False
        profile = accounts.Profile(1, self.site, "li", "v1")
        b = ftp_picker.Browser("v1", nav=accounts.Navigation(recent=("/gone",)))
        st.session_state = dict(ftp_pick_owner="li", ftp_pick_browser=b)
        self.assertEqual(b.data("cc-ftp")["restore"], "/gone")
        with mock.patch.object(accounts, "saved", return_value={"cc-ftp": profile}), \
             mock.patch.object(accounts, "owner_id", return_value=1), \
             mock.patch.object(accounts, "connect", side_effect=lambda *a: nullcontext(self.client)) as dial, \
             mock.patch.object(ftp_picker, "_render") as render:
            def act(action, path):
                render.return_value = dict(action=action, path=path, selected=list(b.selected), token=b.token)
                ftp_picker.pick(st, "li")
            act("open", "/gone")
            self.assertTrue(b.loaded)
            self.assertEqual(b.path, "/")
            self.assertTrue(b.error)
            act("open", "/项目")
            b.choose(["/项目/方案.md"])
            batch = ("cc-ftp", "v1", [], [{"path": "/项目/方案.md"}])
            st.session_state.update(ftp_pick_batch=batch, ftp_pick_deadline=float("inf"))
            calls = dial.call_count
            act("pin", "/unlisted")
            self.assertFalse(b.nav.favorites)
            act("pin", "/项目")
            self.assertEqual(b.nav.favorites, ("/项目",))
            self.assertIs(st.session_state["ftp_pick_batch"], batch)
            act("unpin", "/项目")
            self.assertFalse(b.nav.favorites)
            self.assertEqual(dial.call_count, calls)
            self.client.modified = "20261216143000"
            act("open", "/项目")
            self.assertNotIn("ftp_pick_batch", st.session_state)
            self.assertFalse(b.selected)

    def test_history_refresh_and_invalid_choices(self):
        b = ftp_picker.Browser("v1")
        b.open(self.client, self.site, "/")
        self.assertEqual(self.client.calls, ["MLSD /docs"])
        b.open(self.client, self.site, "/项目")
        chosen = "/项目/方案.md"
        b.choose([chosen])
        b.open(self.client, self.site, "", -1)
        self.assertEqual(b.path, "/")
        self.assertTrue(b.data("site")["forward"])
        for invalid in (["/其他/方案.md"], [chosen, chosen], ["/项目"], ["/"], ["//方案.md"], [None]):
            with self.assertRaises(ftp.ImportProblem):
                b.choose(invalid)
        self.assertIn(chosen, b.selected)
        b.open(self.client, self.site, "", 1)
        self.assertEqual(b.path, "/项目")
        with self.assertRaises(ftp.ImportProblem):
            b.open(self.client, self.site, "/不存在")
        self.assertEqual(b.path, "/项目")
        self.client.modified = "20261216130000"
        b.open(self.client, self.site, b.path)
        self.assertFalse(b.selected)
        self.assertIn("取消", b.error)

    def test_multifolder_selection_and_combined_limit(self):
        class Multi(Server):
            def retrlines(self, command, receive):
                super().retrlines(command, receive)
                if command == "MLSD /docs":
                    receive("type=file;size=4; 方案.md")
            def retrbinary(self, command, receive, blocksize):
                if command == "RETR /docs/方案.md":
                    receive(b"root")
                else:
                    super().retrbinary(command, receive, blocksize)
        client = Multi()
        b = ftp_picker.Browser("v1")
        paths = ["/方案.md", "/项目/方案.md"]
        b.open(client, self.site, "/")
        b.choose(paths[:1])
        b.open(client, self.site, "/项目")
        with mock.patch.object(ftp, "MAX_BYTES", len(Server.content)), self.assertRaises(ftp.ImportProblem):
            b.choose(paths)
        b.choose(paths)
        selected = [("/", b.selected[paths[0]]), ("/项目", b.selected[paths[1]])]
        with mock.patch.object(ftp, "MAX_BYTES", len(Server.content)), self.assertRaises(ftp.ImportProblem):
            ftp.download_batch(client, self.site, selected)
        files, origins = ftp.download_batch(client, self.site, selected)
        self.assertEqual(files, [("方案.md", b"root"), ("方案.md", Server.content)])
        self.assertEqual([o["path"] for o in origins], paths)
        client.modified = "20261216130000"
        with self.assertRaises(ftp.ImportProblem):
            ftp.download_batch(client, self.site, selected)
        b.choose(paths[1:])
        self.assertEqual(list(b.selected), paths[1:])

    def test_pinned_certificate_rejects_a_mismatch_and_closes_channel(self):
        from dataclasses import replace
        ctx = ftp.tls_context(replace(self.site, tls_sha256="AB"*32))
        with mock.patch.object(ssl.SSLContext, "wrap_socket") as wrap, \
             mock.patch.object(ftp, "certificate_info", return_value=("CD"*32, "2030-01-01")):
            with self.assertRaisesRegex(ValueError, "指纹不符"):
                ctx.wrap_socket(mock.Mock())
            wrap.return_value.close.assert_called_once()


class PublicationTests(IngestHarness):
    def setUp(self):
        super().setUp()
        self.use_fakes()
        self.addCleanup(self.store.client.close)
        self.addCleanup(isolate_app_settings("zh-CN"))

    def test_plugin_lifecycle_and_site_allowlist(self):
        self.assertFalse(plugin.is_installed("ftp_import"))
        self.assertTrue(plugin.install_plugin("ftp_import"))
        self.assertTrue(plugin.is_installed("ftp_import"))
        path = Path(self._tmp.name) / "sites.json"
        with mock.patch.object(ftp, "SITES_FILE", path):
            self.assertEqual(ftp.load_sites(), {})
            for extra in ({"password": "x"}, {"root": "/../"}, {"tls_sha256": "bad"},
                          {"port": 0}, {"host": "ftp://li:fixture@example.org"}, {"protocol": "unknown"}):
                path.write_text(json.dumps({"demo": {"host": "server.invalid", **extra}}))
                with self.assertRaises(ftp.ImportProblem):
                    ftp.load_sites()
            path.write_text(json.dumps({"demo": {"host": "server.invalid", "tls_sha256": "ab:" * 32}}))
            self.assertEqual(ftp.load_sites()["demo"].tls_sha256, "AB" * 32)
        self.assertTrue(plugin.uninstall_plugin("ftp_import"))
        self.assertFalse(plugin.is_installed("ftp_import"))

    def test_ingestion_search_rebuild_and_local_replacement(self):
        from src import pipeline, mcp_server
        site = ftp.Site("cc-ftp", "server.invalid", root="/docs")
        server = Server()
        row = ftp.browse(server, site, "/项目")["方案.md"]
        files, origins = ftp.download(server, site, "/项目", [row])
        path = self.knowledge / "learning/general/方案.md"
        path.write_bytes(files[0][1])
        rel = path.relative_to(self.knowledge).as_posix()
        self.assertEqual(self.ingest([path], ftp_origins={str(path.resolve()): origins[0]},
                                     default_groups=["rd"], default_allowed_users=[]).ok_files, 1)
        self.assertEqual(self.ledger()[rel]["ftp_origin"], origins[0])
        self.assertFalse(self.retrieve_hits("验收方案", user_groups=["other"]))
        answer = pipeline.answer_question("验收方案", use_llm=False, use_query_understanding=False,
            use_hybrid=True, use_rerank=False, config=self.cfg, user_groups=["rd"])
        self.assertEqual(mcp_server._sources_payload(answer.sources)[0]["ftp_origin"], origins[0])
        self.assertEqual(self.ingest(rebuild=True).ok_files, 1)
        self.assertEqual(self.store.list_documents()[0]["ftp_origin"], origins[0])
        path.write_bytes(Server.content + b"\nnew version")
        self.assertEqual(self.ingest([path]).ok_files, 1)
        self.assertNotIn("ftp_origin", self.ledger()[rel])

    def test_scoped_status_lookup_hash_check_and_unavailable_store(self):
        from src.permissions import scope_filters
        site = ftp.Site("cc-ftp", "server.invalid", root="/docs")
        b = ftp_picker.Browser("v1")
        b.open(Server(), site, "/项目")
        files, origins = ftp.download(Server(), site, b.path, [b.rows["方案.md"]])
        origin = origins[0]
        origin["site_id"] = "one"
        path = self.knowledge / "learning/general/方案.md"
        path.write_bytes(files[0][1])
        profile = accounts.Profile(1, site, "li", "v1", site_id="one")
        self.assertEqual(self.ingest([path], ftp_origins={str(path.resolve()): origin},
                                     default_groups=["rd"], default_allowed_users=[]).ok_files, 1)
        viewer = lambda: scope_filters(None, ["rd"], "li")
        def lookup(who=viewer, batch=None, running=()):
            return ftp_picker.statuses(b, profile, self.store, who, batch, running)["方案.md"]
        self.assertEqual(lookup(), "indexed")
        records = ftp_picker.visible_records(self.store, viewer(), "different-alias", {origin["path"]}, "one")
        self.assertEqual(records[origin["path"]], [origin])
        self.assertFalse(ftp_picker.visible_records(self.store, viewer(), "different-alias", {origin["path"]}, "two"))
        self.assertEqual(lookup(lambda: scope_filters(None, ["other"], "wu")), "missing")
        self.assertEqual(lookup(lambda: {}), "unknown")
        self.assertEqual(lookup(running={origin["path"]}), "running")
        self.assertEqual(lookup(batch=("cc-ftp", "v1", files, origins)), "verified")
        b.rows["方案.md"]["size"] += 1
        self.assertEqual(lookup(), "changed")
        row = b.rows["方案.md"]
        self.assertEqual(ftp_picker.file_status(row, origins, "two"), "missing")
        self.assertEqual(ftp_picker.file_status(row, origins, ""), "legacy")
        with mock.patch.object(self.store, "iter_payloads", side_effect=OSError):
            b.lookup_key = None
            self.assertEqual(lookup(), "unknown")

    def test_changed_local_bytes_are_rejected(self):
        path = self.write_note("变动后的文件" * 15)
        result = self.ingest([path], ftp_origins={str(path.resolve()): {"sha256": "0"*64}})
        self.assertEqual(result.ok_files, 0)
        self.assertTrue(result.failed_files)
        self.assertEqual(self.ledger(), {})

    def test_upload_page_with_web_plugin_and_ftp(self):
        import asyncio
        from contextlib import ExitStack, nullcontext
        import platform
        import sys
        import time
        from src import auth_db, ingest_jobs

        with ExitStack() as stack:
            # Windows 平台探测会启动命令，默认事件循环会创建 TCP socketpair。
            # 此同步界面测试使用内存桩，tests._safety 全程保留。
            if sys.platform == "win32":
                stack.enter_context(mock.patch.object(platform, "system", return_value="Windows"))
                stack.enter_context(mock.patch.object(platform, "machine", return_value="AMD64"))
                def fake_loop():
                    loop = mock.MagicMock(spec=asyncio.AbstractEventLoop)
                    loop.is_closed.return_value = loop.is_running.return_value = False
                    return loop
                stack.enter_context(mock.patch.object(asyncio, "new_event_loop", side_effect=fake_loop))
            import streamlit as st
            from streamlit.testing.v1 import AppTest
            from tests.test_upload_ui import _upload_page_as_default
            st.cache_resource.clear()
            st.cache_data.clear()
            stack.callback(st.cache_resource.clear)
            stack.callback(st.cache_data.clear)
            dept = auth_db.create_department("研发")
            auth_db.create_user("li", "fixture", dept["id"], permissions=["upload"])
            plugin.install_plugin("web_fetcher")
            plugin.install_plugin("ftp_import")
            stack.enter_context(mock.patch("streamlit.Page", side_effect=_upload_page_as_default))
            stack.enter_context(mock.patch("src.auth_client.bootstrap", return_value={
                "has_users": True, "has_admins": True, "departments": []}))
            stack.enter_context(mock.patch("src.auth_client.get_prefs", return_value={}))
            stack.enter_context(mock.patch("src.directory_uploader.directory_drop_uploader", return_value=None))
            site = ftp.Site("cc-ftp", "site.invalid", root="/docs")
            stack.enter_context(mock.patch.object(ftp, "load_sites", return_value={"cc-ftp": site}))
            stack.enter_context(mock.patch.dict("os.environ", RAG_FTP_ALLOWED_ENDPOINTS=""))
            dial = stack.enter_context(mock.patch.object(ftp, "connection", side_effect=lambda *a: nullcontext(Server())))
            accounts.verify("li", None, site, "personal-login", "fixture", persist=True)
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60)
            app.query_params["rip"] = "1"
            app.session_state["auth_user"] = {"username": "li", "permissions": ["upload"],
                "real_name": "", "note": "", "department": "研发", "department_id": dept["id"]}
            app.run()
            self.assertFalse(app.exception)
            self.assertFalse(any(e.label in ("FTP 用户名", "FTP 密码") for e in app.text_input))
            events = iter([("open", "/", []), ("open", "/项目", []), ("fetch", "/项目", ["/项目/方案.md"])])
            def handle(data, key):
                event = next(events, None)
                if event:
                    action, path, selected = event
                    return dict(action=action, path=path, selected=selected, token=data["token"])
            stack.enter_context(mock.patch.object(ftp_picker, "_render", side_effect=handle))
            app.run()
            dial.assert_called_with(site, "personal-login", "fixture")
            self.assertFalse(app.exception)
            self.assertFalse(self.ledger())
            browser = app.session_state["ftp_pick_browser"]
            uid, calls = browser.uid, dial.call_count
            self.assertEqual(browser.path, "/项目")
            self.assertIn("ftp_pick_batch", app.session_state)
            self.assertEqual(app.selectbox(key="ftp_pick_alias").value, "cc-ftp")
            app.text_input(key="ftp_doc_type").set_value("方案").run()
            self.assertEqual(app.session_state["ftp_pick_browser"].uid, uid)
            self.assertEqual(dial.call_count, calls)
            next(b for b in app.button if b.label == "确认导入知识库").click().run()
            self.assertNotIn("ftp_pick_batch", app.session_state)
            self.assertEqual(app.session_state["ftp_pick_browser"].uid, uid)
            self.assertEqual(app.session_state["ftp_pick_browser"].path, "/项目")
            self.assertFalse(app.session_state["ftp_pick_browser"].selected)
            self.assertEqual(dial.call_count, calls)
            self.assertFalse(app.exception)
            deadline = time.monotonic() + 20
            while ingest_jobs.current() and time.monotonic() < deadline:
                time.sleep(0.05)
            doc, = self.store.list_documents()
            self.assertEqual(doc["ftp_origin"]["path"], "/项目/方案.md")
            self.assertEqual(doc["allowed_groups"], [dept["permission_key"]])
