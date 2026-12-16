"""Plugin page and persistence tests. All accounts, sites and settings are temporary."""
import asyncio
from contextlib import ExitStack, nullcontext
from dataclasses import replace
import json
from pathlib import Path
import platform
import sys
from unittest import mock

from src import auth_db, ftp_accounts as accounts, ftp_import as ftp, ftp_site_admin as admin, plugin
from tests._helpers import IngestHarness, TempAuthDB, isolate_app_settings



class AccessTests(TempAuthDB):
    def test_upload_permission_and_installation_required(self):
        self.addCleanup(isolate_app_settings())
        user = self.make_employee(permissions=["plugins"])
        plugin.install_plugin("ftp_import")
        site = ftp.Site("demo", "demo.invalid")
        with mock.patch.object(ftp, "SecureFTP") as dial:
            for operation in (lambda: accounts.saved("alice"),
                              lambda: accounts.verify("alice", None, site, "user", "password", persist=True),
                              lambda: admin.inspect_certificate("alice", site)):
                with self.assertRaises(ftp.ImportProblem):
                    operation()
            dial.assert_not_called()
            auth_db.update_user(user["id"], permissions=["upload"])
            self.assertEqual(accounts.saved("alice"), {})
            auth_db.update_user(user["id"], permissions=[])
            with self.assertRaises(ftp.ImportProblem):
                accounts.saved("alice")
            auth_db.update_user(user["id"], permissions=["upload"])
            plugin.uninstall_plugin("ftp_import")
            with self.assertRaises(ftp.ImportProblem):
                accounts.saved("alice")


class SiteTests(IngestHarness):
    def setUp(self):
        super().setUp()
        self.use_fakes()
        self.addCleanup(self.store.client.close)
        self.addCleanup(isolate_app_settings("zh-CN"))
        self.path = Path(self._tmp.name) / "legacy.json"
        self.path.write_text(json.dumps({"shared": {"host": "files.invalid"}}), encoding="utf-8")
        for patch in (mock.patch.object(ftp, "SITES_FILE", self.path),
                      mock.patch.dict("os.environ", RAG_FTP_ALLOWED_ENDPOINTS="")):
            patch.start()
            self.addCleanup(patch.stop)
        self.manager = auth_db.create_user("li", "fixture", permissions=["upload"])
        self.other = auth_db.create_user("wu", "fixture", permissions=["upload"])
        plugin.install_plugin("ftp_import")
        self.site = ftp.Site("cc-ftp", "files.invalid")

    def test_personal_crud_and_bound_encrypted_credentials(self):
        original = self.path.read_bytes()
        with mock.patch.object(ftp, "connection", side_effect=lambda *a: nullcontext("client")) as dial, \
                mock.patch.object(ftp, "browse", return_value={}):
            self.assertEqual(accounts.saved("li"), {})
            one = accounts.verify("li", None, self.site, "first-login", "first-private", persist=True)
            self.assertNotIn("first-private", repr(one))
            self.assertEqual(accounts.saved("wu"), {})
            two = accounts.verify("wu", None, self.site, "second-login", "second-private", persist=True)
            self.assertEqual(accounts.saved("li"), {"cc-ftp": one})
            self.assertEqual(accounts.saved("wu"), {"cc-ftp": two})
            with accounts.connect("wu", two):
                dial.assert_called_with(self.site, "second-login", "second-private")
            with self.assertRaises(ftp.ImportProblem):
                accounts.remove("wu", one)
            with self.assertRaises(ftp.ImportProblem):
                with accounts.connect("wu", one):
                    self.fail()
            with self.assertRaises(ftp.ImportProblem):
                with accounts.connect("li", replace(one, site=replace(self.site, root="/unexpected"))):
                    self.fail()
            with self.assertRaises(ftp.ImportProblem):
                accounts.verify("li", None, self.site, "first-login", "new", persist=True)
            with auth_db._connect() as conn:
                for row in conn.execute("SELECT * FROM personal_ftp_sites"):
                    self.assertNotIn("private", repr(tuple(row)))
                    self.assertNotIn("login", repr(tuple(row)))
            updated = accounts.verify("li", one, replace(self.site, root="/资料"), "first-login", "", persist=True)
            with self.assertRaises(ftp.ImportProblem):
                accounts.remove("li", one)
            accounts.remove("li", updated)
            self.assertEqual(accounts.saved("li"), {})
            self.assertEqual(accounts.saved("wu"), {"cc-ftp": two})
            self.assertEqual(self.path.read_bytes(), original)

    def test_private_navigation_history_and_saved_site_lifecycle(self):
        with mock.patch.object(ftp, "connection", side_effect=lambda *a: nullcontext("client")), \
             mock.patch.object(ftp, "browse", return_value={}):
            one = accounts.verify("li", None, self.site, "user", "private", persist=True)
            accounts.verify("wu", None, self.site, "wu", "secret", persist=True)
            for i in range(12):
                accounts.remember("li", one, "open", f"/personal-{i}")
            accounts.remember("li", one, "pin", "/personal-7")
            accounts.remember("li", one, "open", "/personal-7")
            saved = accounts.saved("li")["cc-ftp"]
            self.assertEqual(saved.navigation.favorites, ("/personal-7",))
            self.assertEqual(saved.navigation.recent[0], "/personal-7")
            self.assertEqual(len(set(saved.navigation.recent)), 10)
            self.assertEqual(accounts.saved("wu")["cc-ftp"].navigation, accounts.Navigation())
            with self.assertRaises(ftp.ImportProblem):
                accounts.remember("wu", saved, "open", "/")
            with auth_db._connect() as conn:
                encrypted = conn.execute("SELECT encrypted FROM personal_ftp_navigation").fetchone()[0]
                self.assertNotIn(b"personal-", encrypted)
            fresh = accounts.verify("li", saved, self.site, "user", "private2", persist=True)
            self.assertEqual(accounts.saved("li")["cc-ftp"].navigation, saved.navigation)
            with self.assertRaises(ftp.ImportProblem):
                accounts.remember("li", saved, "open", "/")
            self.assertFalse(accounts.remember("li", fresh, "unpin", "/personal-7").favorites)
            changed = accounts.verify("li", fresh, replace(self.site, root="/new"), "user", "", persist=True)
            new_site = accounts.saved("li")["cc-ftp"]
            self.assertNotEqual(saved.site_id, new_site.site_id)
            self.assertFalse(new_site.navigation.recent)
            accounts.remember("li", changed, "open", "/newer")
            accounts.remove("li", changed)
            with auth_db._connect() as conn:
                self.assertIsNone(conn.execute("SELECT * FROM personal_ftp_navigation").fetchone())

    def test_trial_rechecked_and_failure_keeps_original(self):
        with mock.patch.object(ftp, "connection", side_effect=lambda *a: nullcontext("client")) as dial, \
                mock.patch.object(ftp, "browse", return_value={}) as browse:
            original = accounts.verify("li", None, self.site, "li", "old", persist=True)
            trial = accounts.verify("li", original, self.site, "li", "new", persist=False)
            self.assertEqual(accounts.saved("li")["cc-ftp"], original)
            with accounts.connect("li", trial.profile, trial):
                dial.assert_called_with(self.site, "li", "new")
            browse.side_effect = ftp.ImportProblem("无法访问根目录")
            with self.assertRaisesRegex(ftp.ImportProblem, "连接失败"):
                accounts.verify("li", original, self.site, "li", "", trial=trial, persist=True)
            dial.assert_called_with(self.site, "li", "new")
            self.assertEqual(browse.call_count, 3)
            with accounts.connect("li", original):
                dial.assert_called_with(self.site, "li", "old")
            with self.assertRaisesRegex(ftp.ImportProblem, "连接失败"):
                accounts.verify("wu", None, self.site, "wu", "wrong", persist=True)
            self.assertEqual(accounts.saved("wu"), {})
            with self.assertRaises(ftp.ImportProblem):
                accounts.verify("li", original, self.site, "changed", "", persist=True)
            with self.assertRaises(ftp.ImportProblem):
                accounts.verify("li", original, replace(self.site, tls_sha256="AA"*32), "li", "", persist=True)

    def test_trial_download_and_saved_site_use_same_opaque_id(self):
        with mock.patch.object(ftp, "connection", return_value=nullcontext("client")), \
                mock.patch.object(ftp, "browse", return_value={}):
            trial = accounts.verify("li", None, self.site, "staff", "one-use", persist=False)
            identity = accounts.origin_site_id(trial.profile)
            self.assertEqual(len(identity), 64)
            self.assertFalse(accounts.saved("li"))
            accounts.verify("wu", None, replace(self.site, alias="other"), "wu", "pw", persist=True)
            self.assertEqual(identity, accounts.saved("wu")["other"].site_id)

    def test_trial_only_cannot_escape_its_owner_or_expiry(self):
        with mock.patch.object(ftp, "connection", side_effect=lambda *a: nullcontext("client")), \
                mock.patch.object(ftp, "browse", return_value={}):
            trial = accounts.verify("li", None, self.site, "li", "secret", persist=False)
            state = {accounts.TRIAL_KEY: trial}
            self.assertEqual(accounts.saved("li"), {})
            self.assertIsNone(accounts.current_trial(state, self.other["id"], {}))
            self.assertFalse(state)
            self.assertFalse((auth_db.AUTH_DIR / "ftp_credentials.key").exists())
            with mock.patch.object(accounts.time, "monotonic", return_value=trial.expires + 1):
                with self.assertRaises(ftp.ImportProblem):
                    with accounts.connect("li", trial.profile, trial):
                        self.fail()

    def test_wrong_key_or_tampered_row_is_rejected(self):
        with mock.patch.object(ftp, "connection", side_effect=lambda *a: nullcontext("client")), \
                mock.patch.object(ftp, "browse", return_value={}):
            accounts.verify("li", None, self.site, "li", "secret", persist=True)
        with auth_db._connect() as conn:
            conn.execute("UPDATE personal_ftp_sites SET owner=?", (self.other["id"],))
        with self.assertRaises(ftp.ImportProblem):
            accounts.saved("wu")

    def test_disallowed_endpoint_blocked_before_connection(self):
        site = replace(self.site, host="127.0.0.1")
        with mock.patch.object(ftp, "connection") as dial, mock.patch.object(ftp, "SecureFTP") as probe:
            with self.assertRaises(ftp.ImportProblem):
                accounts.verify("li", None, site, "user", "secret", persist=True)
            with self.assertRaises(ftp.ImportProblem):
                admin.inspect_certificate("li", site)
            dial.assert_not_called()
            probe.assert_not_called()

    def test_private_site_needs_no_shared_record_and_policy_can_restrict_it(self):
        site = replace(self.site, host="192.168.10.22")
        self.assertEqual(accounts.check_endpoint("li", site), self.manager["id"])
        with mock.patch.dict("os.environ", RAG_FTP_ALLOWED_ENDPOINTS="ftps://192.168.10.23:21"):
            with self.assertRaises(ftp.ImportProblem):
                accounts.check_endpoint("li", site)

    def test_unsaved_trial_opens_picker_and_uses_only_its_own_credentials(self):
        from src import ftp_picker
        st = mock.MagicMock()
        st.session_state = {}
        st.selectbox.return_value = "cc-ftp"
        def handle(data, key):
            return dict(token=data["token"], action="open", selected=[], path="/")
        with mock.patch.object(ftp_picker, "_render", side_effect=handle), \
                mock.patch.object(ftp, "connection", side_effect=lambda *a: nullcontext("client")) as dial, \
                mock.patch.object(ftp, "browse", return_value={}):
            trial = accounts.verify("li", None, self.site, "staff", "one-use", persist=False)
            st.session_state[accounts.TRIAL_KEY] = trial
            ftp_picker.pick(st, "li")
            self.assertEqual(dial.call_count, 2)
            dial.assert_called_with(self.site, "staff", "one-use")
            ftp_picker.pick(st, "wu")
            self.assertEqual(dial.call_count, 2)
            self.assertNotIn(accounts.TRIAL_KEY, st.session_state)
            self.assertNotIn("ftp_pick_browser", st.session_state)

    def test_certificate_probe_is_anonymous_and_always_closes(self):
        policy = mock.patch.dict("os.environ", RAG_FTP_ALLOWED_ENDPOINTS="ftps://files.invalid:21,ftps-implicit://files.invalid:21")
        policy.start()
        self.addCleanup(policy.stop)
        for protocol, cls in [("ftps", "SecureFTP"), ("ftps-implicit", "ImplicitFTP")]:
            with mock.patch.object(ftp, cls) as factory, mock.patch.object(ftp, "certificate_info") as cert:
                client = factory.return_value
                cert.return_value = ("A1" * 32, "2030-01-01")
                site = replace(self.site, protocol=protocol)
                self.assertEqual(admin.inspect_certificate("li", site), cert.return_value)
                client.login.assert_not_called()
                self.assertEqual(client.auth.call_count, int(protocol == "ftps"))
                client.close.assert_called_once()
                cert.side_effect = ValueError("expired")
                with self.assertRaises(ftp.ImportProblem):
                    admin.inspect_certificate("li", site)
                self.assertEqual(client.close.call_count, 2)

    def test_settings_in_real_plugins_page(self):
        with ExitStack() as stack:
            if sys.platform == "win32":
                # Do not let platform detection or Streamlit's test loop spawn commands or sockets.
                stack.enter_context(mock.patch.object(platform, "system", return_value="Windows"))
                stack.enter_context(mock.patch.object(platform, "machine", return_value="AMD64"))
                def fake_loop():
                    loop = mock.MagicMock(spec=asyncio.AbstractEventLoop)
                    loop.is_closed.return_value = loop.is_running.return_value = False
                    return loop
                stack.enter_context(mock.patch.object(asyncio, "new_event_loop", side_effect=fake_loop))
            import streamlit as st
            from streamlit.testing.v1 import AppTest
            st.cache_resource.clear()
            st.cache_data.clear()
            stack.callback(st.cache_resource.clear)
            stack.callback(st.cache_data.clear)
            page = st.Page
            def default_plugins(fn, *args, **kwargs):
                kwargs["default"] = kwargs.get("url_path") == "plugins"
                return page(fn, *args, **kwargs)
            stack.enter_context(mock.patch("streamlit.Page", side_effect=default_plugins))
            stack.enter_context(mock.patch("src.auth_client.bootstrap", return_value={
                "has_users": True, "has_admins": True, "departments": []}))
            stack.enter_context(mock.patch("src.auth_client.get_prefs", return_value={}))
            stack.enter_context(mock.patch("src.directory_uploader.directory_drop_uploader", return_value=None))
            stack.enter_context(mock.patch.dict("os.environ", RAG_FTP_ALLOWED_ENDPOINTS="ftps://files.invalid:21,ftps-implicit://other.invalid:990"))
            pin = "1A" * 32
            stack.enter_context(mock.patch.object(admin, "inspect_certificate", return_value=(pin, "2030-01-01")))
            connect = stack.enter_context(mock.patch.object(ftp, "connection", side_effect=lambda *a: nullcontext("client")))
            browse = stack.enter_context(mock.patch.object(ftp, "browse", return_value={}))
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60)
            app.query_params["rip"] = "1"
            app.session_state["auth_user"] = {"username": "li", "permissions": ["upload"],
                "real_name": "", "note": "", "department": "", "department_id": None}
            app.run()
            def click(key):
                app.button(key=key).click().run()
                self.assertFalse(app.exception, [e.value for e in app.exception])
            click("site_settings_ftp")
            def submit(label):
                next(b for b in app.button if b.label == label).click().run()
                self.assertFalse(app.exception, [e.value for e in app.exception])
            def login(name, secret):
                next(e for e in app.text_input if e.label == "FTP 用户名").set_value(name)
                next(e for e in app.text_input if e.label == "FTP 密码").set_value(secret)
            for lang, label, title in (("en", "Save site", "FTP file import"),
                                       ("ja", "サイトを保存", "FTP ファイル取り込み"),
                                       ("zh-TW", "儲存站台", "FTP 檔案匯入"),
                                       ("zh-CN", "保存站点", "FTP 文件导入")):
                app.session_state["language"] = lang
                app.run()
                self.assertFalse(app.exception)
                self.assertTrue(any(title in e.label for e in app.expander))
                self.assertTrue(next(b for b in app.button if b.label == label).disabled)
            app.text_input(key="ftp_admin_alias").set_value("cc-ftp")
            app.text_input(key="ftp_admin_host").set_value("files.invalid").run()
            click("ftp_admin_inspect")
            self.assertTrue(app.button(key="ftp_admin_adopt_button").disabled)
            app.checkbox(key="ftp_admin_verified_" + pin).check().run()
            click("ftp_admin_adopt_button")
            self.assertEqual(app.text_input(key="ftp_admin_pin").value, pin)
            login("test-user", "private-pass")
            submit("测试连接")
            expected = replace(self.site, tls_sha256=pin)
            connect.assert_called_once_with(expected, "test-user", "private-pass")
            browse.assert_called_once_with("client", expected, "/")
            self.assertTrue(any("连接成功" in e.value for e in app.success))
            self.assertFalse(next(e for e in app.text_input if e.label == "FTP 密码").value)
            self.assertEqual(accounts.saved("li"), {})
            self.assertEqual(app.session_state["ftp_trial"].profile.site, expected)
            submit("保存站点")
            self.assertEqual(connect.call_count, 2)
            connect.assert_called_with(expected, "test-user", "private-pass")
            self.assertEqual(accounts.saved("li")["cc-ftp"].site, expected)
            app.text_input(key="ftp_admin_root").set_value("/docs").run()
            browse.side_effect = ftp.ImportProblem("根目录拒绝访问")
            submit("保存站点")
            self.assertTrue(any("连接失败" in e.value for e in app.error))
            self.assertEqual(accounts.saved("li")["cc-ftp"].site.root, "/")
            browse.side_effect = None
            submit("保存站点")
            self.assertEqual(accounts.saved("li")["cc-ftp"].site.root, "/docs")
            click("ftp_admin_add")
            self.assertEqual(app.text_input(key="ftp_admin_host").value, "")
            app.selectbox(key="ftp_admin_protocol").select("ftps-implicit").run()
            self.assertEqual(app.number_input(key="ftp_admin_port").value, 990)
            app.text_input(key="ftp_admin_alias").set_value("other")
            app.text_input(key="ftp_admin_host").set_value("other.invalid").run()
            login("test-two", "password-two")
            submit("保存站点")
            self.assertEqual(len(accounts.saved("li")), 2)
            click("ftp_admin_delete")
            click("ftp_admin_cancel_delete")
            self.assertEqual(len(accounts.saved("li")), 2)
            click("ftp_admin_delete")
            click("ftp_admin_confirm_delete")
            self.assertEqual(list(accounts.saved("li")), ["cc-ftp"])
            auth_db.update_user(self.manager["id"], permissions=["plugins"])
            app.run()
            self.assertFalse(app.exception)
            self.assertNotIn("site_settings_ftp", [b.key for b in app.button])
            self.assertFalse(any(str(e.key).startswith("ftp_admin_") for e in app.text_input))
