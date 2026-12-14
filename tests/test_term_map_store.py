"""术语映射存储层测试：CRUD / 冲突校验 / 乐观锁 / 导入 / 缓存失效联动。"""
import unittest

from src import auth_db, term_map_store
from src.term_map_store import TermMapConflict
from tests._helpers import TempAuthDB


class TermMapStoreTests(TempAuthDB):

    def setUp(self) -> None:
        super().setUp()
        entry, warnings = term_map_store.create_entry("A项目", "凤凰项目", aliases=["凤凰"],
                                                      category="项目", actor="tester")
        self.entry = entry
        self.warnings = warnings

    def test_create_and_list(self):
        self.assertEqual(self.entry["code"], "A项目")
        self.assertEqual(self.entry["term"], "凤凰项目")
        self.assertEqual(self.entry["aliases"], ["凤凰"])
        self.assertTrue(self.entry["enabled"])
        rows = term_map_store.list_entries()
        self.assertEqual(len(rows), 1)
        enabled = term_map_store.list_entries(enabled_only=True)
        self.assertEqual(len(enabled), 1)

    def test_duplicate_rejected(self):
        with self.assertRaises(ValueError):
            term_map_store.create_entry("A项目", "另一个项目")
        with self.assertRaises(ValueError):
            term_map_store.create_entry("B项目", "凤凰项目")
        with self.assertRaises(ValueError):
            term_map_store.create_entry("C项目", "第三个项目", aliases=["凤凰"])
        with self.assertRaises(ValueError):
            term_map_store.create_entry("凤凰", "第四个项目")  # 代号撞已有全称
        with self.assertRaises(ValueError):
            term_map_store.create_entry("A项目别名", "第五个项目", aliases=["A项目"])

    def test_code_equals_term_rejected(self):
        with self.assertRaises(ValueError):
            term_map_store.create_entry("相同", "相同")

    def test_short_code_warning(self):
        _, warnings = term_map_store.create_entry("A", "短代号项目")
        self.assertTrue(any("过短" in w for w in warnings))

    def test_update_optimistic_lock_and_revision_bump(self):
        with self.assertRaises(TermMapConflict):
            term_map_store.update_entry(self.entry["id"], code="A项目", term="凤凰项目2",
                                        expected_revision=self.entry["revision"] + 5,
                                        actor="tester")
        updated, _ = term_map_store.update_entry(
            self.entry["id"], code="A项目", term="凤凰项目二期",
            aliases=["凤凰", "PH"], expected_revision=self.entry["revision"], actor="tester")
        self.assertEqual(updated["term"], "凤凰项目二期")
        self.assertEqual(updated["revision"], self.entry["revision"] + 1)
        self.assertEqual(updated["aliases"], ["凤凰", "PH"])

    def test_toggle_and_enabled_only(self):
        term_map_store.set_enabled(self.entry["id"], False, actor="tester")
        self.assertEqual(term_map_store.list_entries(enabled_only=True), [])
        self.assertEqual(len(term_map_store.list_entries()), 1)

    def test_delete_logs(self):
        term_map_store.delete_entry(self.entry["id"], actor="tester")
        self.assertEqual(term_map_store.list_entries(), [])
        actions = [log["action"] for log in term_map_store.list_change_logs()]
        self.assertIn("delete", actions)
        self.assertIn("create", actions)

    def test_write_touches_retrieval_scope(self):
        before = auth_db.retrieval_acl_revision()
        term_map_store.set_enabled(self.entry["id"], False, actor="tester")
        after = auth_db.retrieval_acl_revision()
        self.assertNotEqual(before, after)

    def test_import_skip_and_overwrite_and_bad_rows(self):
        summary = term_map_store.import_entries([
            {"code": "B项目", "term": "昆仑项目"},
            {"code": "A项目", "term": "凤凰项目新版"},          # skip 模式：跳过
            {"code": "", "term": "缺代号"},                     # 非法：跳过
            {"code": "C项目", "term": "C项目"},                 # 代号=全称：跳过
        ], mode="skip", actor="tester")
        self.assertEqual(summary["added"], 1)
        self.assertEqual(summary["updated"], 0)
        self.assertEqual(len(summary["skipped"]), 3)
        summary = term_map_store.import_entries([
            {"code": "A项目", "term": "凤凰项目新版", "aliases": "凤凰|PH"},
        ], mode="overwrite", actor="tester")
        self.assertEqual(summary["updated"], 1)
        entry = term_map_store.get_entry(self.entry["id"])
        self.assertEqual(entry["term"], "凤凰项目新版")
        self.assertEqual(entry["aliases"], ["凤凰", "PH"])

    def test_import_collision_skipped(self):
        summary = term_map_store.import_entries([
            {"code": "D项目", "term": "凤凰"},  # 全称撞已有别名
        ], mode="skip", actor="tester")
        self.assertEqual(summary["added"], 0)
        self.assertEqual(len(summary["skipped"]), 1)

    # ---- 敏感词标记与总开关 ----
    def test_sensitive_flag_roundtrip(self):
        entry, _ = term_map_store.create_entry("J委", "军委", sensitive=True, actor="tester")
        self.assertTrue(entry["sensitive"])
        self.assertFalse(self.entry["sensitive"])
        updated, _ = term_map_store.update_entry(self.entry["id"], code="A项目",
                                                 term="凤凰项目", sensitive=True,
                                                 expected_revision=self.entry["revision"],
                                                 actor="tester")
        self.assertTrue(updated["sensitive"])

    def test_sensitive_import_column(self):
        summary = term_map_store.import_entries([
            {"code": "QB", "term": "情报", "sensitive": "是"},
            {"code": "DK", "term": "低空", "sensitive": "否"},
        ], mode="skip", actor="tester")
        self.assertEqual(summary["added"], 2)
        by_code = {e["code"]: e for e in term_map_store.list_entries()}
        self.assertTrue(by_code["QB"]["sensitive"])
        self.assertFalse(by_code["DK"]["sensitive"])

    def test_master_switch_default_off_and_revision_bump(self):
        self.assertFalse(term_map_store.get_sensitive_outbound())
        before = auth_db.retrieval_acl_revision()
        term_map_store.set_sensitive_outbound(True, actor="tester")
        self.assertTrue(term_map_store.get_sensitive_outbound())
        self.assertNotEqual(before, auth_db.retrieval_acl_revision())
        actions = [log["action"] for log in term_map_store.list_change_logs()]
        self.assertIn("setting", actions)
        term_map_store.set_sensitive_outbound(False, actor="tester")
        self.assertFalse(term_map_store.get_sensitive_outbound())


if __name__ == "__main__":
    unittest.main()
