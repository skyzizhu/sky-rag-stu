"""术语映射 API 路由测试（直调路由函数，绕开 Windows TestClient 基线问题）：
全员可读 / 授权可写 / 乐观锁 409 / 导入摘要 / 登录态边界。"""
import json
import unittest

from src import admin_app, auth_db, term_map_store
from src.term_map_store import TermMapConflict
from tests._helpers import TempAuthDB


def _body(resp):
    return json.loads(resp.body) if hasattr(resp, "body") else resp


def _status(resp):
    """直调路由函数：成功路径返回裸 dict（框架层才序列化），失败路径返回 JSONResponse。"""
    return resp.status_code if hasattr(resp, "status_code") else 200


class TermMapApiTests(TempAuthDB):

    def setUp(self) -> None:
        super().setUp()
        self.alice = auth_db.create_user("alice", "secret1", permissions=["term_map"])
        self.bob = auth_db.create_user("bob", "secret1")
        self.alice_cookie = auth_db.make_session_cookie("alice")
        self.bob_cookie = auth_db.make_session_cookie("bob")
        self.entry, _ = term_map_store.create_entry("A项目", "凤凰项目", aliases=["凤凰"],
                                                    category="项目", actor="tester")

    # ---- 读取：所有登录员工可读 ----
    def test_list_requires_login(self):
        resp = admin_app.api_term_map_list(request=None, front_auth="")
        self.assertEqual(_status(resp), 401)

    def test_list_open_to_any_active_user(self):
        resp = admin_app.api_term_map_list(request=None, front_auth=self.bob_cookie)
        self.assertEqual(_status(resp), 200)
        payload = _body(resp)
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["entries"]), 1)
        self.assertEqual(payload["entries"][0]["code"], "A项目")

    def test_logs_open_to_any_active_user(self):
        resp = admin_app.api_term_map_logs(request=None, front_auth=self.bob_cookie)
        self.assertEqual(_status(resp), 200)
        self.assertTrue(_body(resp)["logs"])

    # ---- 写入：需要 term_map 权限 ----
    def test_create_denied_without_permission(self):
        resp = admin_app.api_term_map_create(request=None, body=admin_app.TermMapEntryBody(
                                                 front_auth=self.bob_cookie,
                                                 code="B项目", term="昆仑项目"))
        self.assertEqual(_status(resp), 403)
        self.assertEqual(term_map_store.count_entries(), 1)

    def test_create_ok_with_permission(self):
        resp = admin_app.api_term_map_create(request=None, body=admin_app.TermMapEntryBody(
                                                 front_auth=self.alice_cookie,
                                                 code="B项目", term="昆仑项目"))
        self.assertEqual(_status(resp), 200)
        payload = _body(resp)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["entry"]["term"], "昆仑项目")
        self.assertEqual(term_map_store.count_entries(), 2)

    def test_create_duplicate_rejected(self):
        resp = admin_app.api_term_map_create(request=None, body=admin_app.TermMapEntryBody(
                                                 front_auth=self.alice_cookie,
                                                 code="A项目", term="另一个项目"))
        self.assertEqual(_status(resp), 400)
        self.assertIn("不能同时指向两个代号", _body(resp)["detail"])

    def test_update_conflict_returns_409(self):
        resp = admin_app.api_term_map_update(request=None, body=admin_app.TermMapEntryBody(
                                                 front_auth=self.alice_cookie,
                                                 entry_id=self.entry["id"],
                                                 code="A项目", term="凤凰项目二期",
                                                 expected_revision=self.entry["revision"] + 3))
        self.assertEqual(_status(resp), 409)
        self.assertIn("已被其他人修改", _body(resp)["detail"])

    def test_update_ok_bumps_revision(self):
        resp = admin_app.api_term_map_update(request=None, body=admin_app.TermMapEntryBody(
                                                 front_auth=self.alice_cookie,
                                                 entry_id=self.entry["id"],
                                                 code="A项目", term="凤凰项目二期",
                                                 expected_revision=self.entry["revision"]))
        self.assertEqual(_status(resp), 200)
        self.assertEqual(_body(resp)["entry"]["revision"],
                         self.entry["revision"] + 1)

    def test_toggle_and_delete(self):
        resp = admin_app.api_term_map_toggle(request=None, body=admin_app.TermMapEntryBody(
                                                 front_auth=self.alice_cookie,
                                                 entry_id=self.entry["id"], enabled=False))
        self.assertEqual(_status(resp), 200)
        self.assertFalse(_body(resp)["entry"]["enabled"])
        resp = admin_app.api_term_map_delete(request=None, body=admin_app.TermMapEntryBody(
                                                 front_auth=self.alice_cookie,
                                                 entry_id=self.entry["id"]))
        self.assertEqual(_status(resp), 200)
        self.assertEqual(term_map_store.count_entries(), 0)
        resp = admin_app.api_term_map_toggle(request=None, body=admin_app.TermMapEntryBody(
                                                 front_auth=self.alice_cookie,
                                                 entry_id=99999, enabled=True))
        self.assertEqual(_status(resp), 404)

    def test_import_summary_and_permission(self):
        rows = [{"code": "B项目", "term": "昆仑项目"},
                {"code": "A项目", "term": "凤凰项目新版"},
                {"code": "", "term": "缺代号"}]
        resp = admin_app.api_term_map_import(request=None, body=admin_app.TermMapImportBody(
                                                 front_auth=self.bob_cookie, rows=rows))
        self.assertEqual(_status(resp), 403)
        resp = admin_app.api_term_map_import(request=None, body=admin_app.TermMapImportBody(
                                                 front_auth=self.alice_cookie, rows=rows,
                                                 mode="skip"))
        self.assertEqual(_status(resp), 200)
        summary = _body(resp)
        self.assertEqual(summary["added"], 1)
        self.assertEqual(len(summary["skipped"]), 2)

    def test_import_empty_rows_rejected(self):
        resp = admin_app.api_term_map_import(request=None, body=admin_app.TermMapImportBody(
                                                 front_auth=self.alice_cookie, rows=[]))
        self.assertEqual(_status(resp), 400)

    # ---- 敏感词字段与总开关 ----
    def test_create_with_sensitive_flag(self):
        resp = admin_app.api_term_map_create(request=None, body=admin_app.TermMapEntryBody(
            front_auth=self.alice_cookie, code="J委", term="军委", sensitive=True))
        self.assertEqual(_status(resp), 200)
        self.assertTrue(_body(resp)["entry"]["sensitive"])

    def test_master_switch_requires_permission(self):
        resp = admin_app.api_term_map_settings(request=None, body=admin_app.TermMapSettingsBody(
            front_auth=self.bob_cookie, sensitive_outbound=True))
        self.assertEqual(_status(resp), 403)
        self.assertFalse(term_map_store.get_sensitive_outbound())

    def test_master_switch_roundtrip(self):
        resp = admin_app.api_term_map_settings(request=None, body=admin_app.TermMapSettingsBody(
            front_auth=self.alice_cookie, sensitive_outbound=True))
        self.assertEqual(_status(resp), 200)
        self.assertTrue(term_map_store.get_sensitive_outbound())
        listed = admin_app.api_term_map_list(request=None, front_auth=self.bob_cookie)
        self.assertTrue(_body(listed)["settings"]["sensitive_outbound"])
        admin_app.api_term_map_settings(request=None, body=admin_app.TermMapSettingsBody(
            front_auth=self.alice_cookie, sensitive_outbound=False))
        self.assertFalse(term_map_store.get_sensitive_outbound())

    def test_quoted_browser_cookie_accepted(self):
        """回归（2026-12-14 用户实测 401）：登录端写入浏览器的是 quote 后的值
        （值含「|」→ %7C），接口校验必须 unquote 还原后再验签。"""
        from urllib.parse import quote

        quoted = quote(self.alice_cookie, safe="")
        resp = admin_app.api_term_map_list(request=None, front_auth=quoted)
        self.assertEqual(_status(resp), 200)
        resp = admin_app.api_term_map_create(request=None, body=admin_app.TermMapEntryBody(
            front_auth=quoted, code="E项目", term="引用形态Cookie项目"))
        self.assertEqual(_status(resp), 200)


if __name__ == "__main__":
    unittest.main()
