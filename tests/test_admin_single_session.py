"""管理后台单设备会话测试：每次登录轮换服务端令牌，新登录挤掉旧设备。

前台（员工）Cookie 为每设备独立签发的无状态令牌，天然支持多设备，不在本套件范围。
"""
import time
import unittest
from types import SimpleNamespace

from src import admin_app, auth_db
from tests._helpers import TempAuthDB


def _req(cookie_value):
    return SimpleNamespace(cookies={"admin_sess": cookie_value})


class AdminSingleSessionTests(TempAuthDB):

    def setUp(self) -> None:
        super().setUp()
        auth_db.create_admin("boss", "pw123456", is_super=True)

    def test_cookie_roundtrip(self):
        token = "a" * 32
        auth_db.set_admin_session_token("boss", token)
        admin = admin_app.current_admin(_req(admin_app._make_cookie("boss", token)))
        self.assertIsNotNone(admin)
        self.assertEqual(admin["username"], "boss")

    def test_new_login_kicks_old_device(self):
        # 设备 A 登录
        token_a = "a" * 32
        auth_db.set_admin_session_token("boss", token_a)
        cookie_a = admin_app._make_cookie("boss", token_a)
        self.assertIsNotNone(admin_app.current_admin(_req(cookie_a)))
        # 设备 B 登录：令牌轮换
        token_b = "b" * 32
        auth_db.set_admin_session_token("boss", token_b)
        cookie_b = admin_app._make_cookie("boss", token_b)
        self.assertIsNotNone(admin_app.current_admin(_req(cookie_b)))
        # 设备 A 被挤下线
        self.assertIsNone(admin_app.current_admin(_req(cookie_a)))

    def test_legacy_cookie_invalid(self):
        """存量旧版 Cookie（签名不含令牌）：部署后一律失效，要求重新登录。"""
        expires = str(int(time.time()) + 3600)
        legacy = f"{expires}|boss|{admin_app._sign(f'admin|{expires}|boss')}"
        self.assertIsNone(admin_app.current_admin(_req(legacy)))

    def test_disabled_admin_rejected_even_with_valid_token(self):
        token = "c" * 32
        auth_db.set_admin_session_token("boss", token)
        cookie = admin_app._make_cookie("boss", token)
        admin = auth_db.get_admin("boss")
        auth_db.update_admin(admin["id"], status="disabled")
        self.assertIsNone(admin_app.current_admin(_req(cookie)))

    def test_tampered_cookie_rejected(self):
        token = "d" * 32
        auth_db.set_admin_session_token("boss", token)
        cookie = admin_app._make_cookie("boss", token)
        tampered = cookie.replace("boss", "boss ", 1) if " " not in cookie else cookie + "x"
        self.assertIsNone(admin_app.current_admin(_req(tampered)))


if __name__ == "__main__":
    unittest.main()
