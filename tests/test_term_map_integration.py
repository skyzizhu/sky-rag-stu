"""术语映射与现有链路的集成测试：LLM 出网闸口（仅敏感+总开关）/ 项目别名 / 多轮指代。"""
import unittest
from types import SimpleNamespace
from unittest import mock

from src import auth_db, projects, term_map, term_map_store
from src.llm import LLMClient
from src.query_scope import _project_turn
from tests._helpers import TempAuthDB
from tests.test_term_map import make_snapshot


PHOENIX = {"id": 1, "code": "A项目", "term": "凤凰项目", "aliases": ("凤凰",)}
JUNWEI = {"id": 5, "code": "J委", "term": "军委", "sensitive": True}


def patched_snapshot(entries=(PHOENIX,), outbound_active: bool = False):
    """让 term_map.snapshot() 返回直接构造的快照（绕过 DB 缓存）。"""
    ctx = mock.patch.object(term_map, "snapshot",
                            return_value=make_snapshot(*entries, outbound_active=outbound_active))
    return ctx


class OutboundGatewayTests(unittest.TestCase):
    """LLMClient._create 的出网闸口：只替换「敏感∧总开关」条目；关闭时逐字节不变。"""

    def _client_with_captured_messages(self, **kwargs):
        client = LLMClient(**kwargs)
        captured = {}

        def _create(**kw):
            captured["messages"] = kw["messages"]
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))])

        client.client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=_create)))
        return client, captured

    def test_sensitive_replaced_only_when_switch_on(self):
        with patched_snapshot((PHOENIX, JUNWEI), outbound_active=True):
            client, captured = self._client_with_captured_messages()
            messages = [{"role": "system", "content": "系统提示词不含映射词"},
                        {"role": "user", "content": "军委和凤凰项目预算多少"}]
            client.chat(messages)
        self.assertEqual(captured["messages"][0]["content"], "系统提示词不含映射词")
        self.assertEqual(captured["messages"][1]["content"], "J委和凤凰项目预算多少")

    def test_switch_off_keeps_everything(self):
        with patched_snapshot((PHOENIX, JUNWEI)):  # 敏感已标记，总开关关
            client, captured = self._client_with_captured_messages()
            messages = [{"role": "user", "content": "军委和凤凰项目预算多少"}]
            client.chat(messages)
            self.assertEqual(captured["messages"][0]["content"], "军委和凤凰项目预算多少")

    def test_no_hit_keeps_identity(self):
        with patched_snapshot():
            client, captured = self._client_with_captured_messages()
            messages = [{"role": "user", "content": "完全没有映射词的问题"}]
            client.chat(messages)
            self.assertIs(captured["messages"][0], messages[0])

    def test_disabled_passthrough(self):
        ctx = mock.patch.object(term_map, "snapshot", return_value=None)
        with ctx:
            client, captured = self._client_with_captured_messages()
            messages = [{"role": "user", "content": "军委预算多少"}]
            client.chat(messages)
            self.assertEqual(captured["messages"][0]["content"], "军委预算多少")


class ProjectAliasTests(TempAuthDB):
    """映射表全称=登记项目名时：代号与别名可当作项目名解析（Web 范围与 MCP 参数共用）。"""

    def setUp(self) -> None:
        super().setUp()
        term_map.clear_cache()
        with auth_db._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO projects(name, direction_id, lead_department_id, note,"
                " revision, created_at) VALUES(?,?,?,?,?,?)",
                ("凤凰项目", None, None, "", 1, auth_db._now()))
            self.project_id = cursor.lastrowid
        term_map_store.create_entry("A项目", "凤凰项目", aliases=["凤凰"], actor="tester")

    def tearDown(self) -> None:
        term_map.clear_cache()
        super().tearDown()

    def test_resolve_by_code_and_alias(self):
        self.assertEqual(projects.resolve_project_filter("A项目", None, allow_name_variants=True),
                         [self.project_id])
        self.assertEqual(projects.resolve_project_filter("凤凰", None, allow_name_variants=True),
                         [self.project_id])
        # 全称（登记名）路径在有映射表时不受影响
        self.assertEqual(projects.resolve_project_filter("凤凰项目", None, allow_name_variants=True),
                         [self.project_id])

    def test_strict_mode_still_rejects(self):
        with self.assertRaises(ValueError):
            projects.resolve_project_filter("A项目", None, allow_name_variants=False)

    def test_unregistered_term_honest_error(self):
        with self.assertRaises(ValueError):
            projects.resolve_project_filter("B项目", None, allow_name_variants=True)


class ProjectTurnCodeTests(unittest.TestCase):
    """多轮指代：问题里写项目代号 → 等价命中该项目。"""

    def test_code_recognized_as_project(self):
        catalog = [{"id": 7, "name": "凤凰项目"}, {"id": 8, "name": "昆仑项目"}]
        with patched_snapshot():
            self.assertEqual(_project_turn("A项目进展如何", catalog), {"project_id": 7})
            self.assertEqual(_project_turn("凤凰进展如何", catalog), {"project_id": 7})
            self.assertEqual(_project_turn("无关的对话内容", catalog), {})


class GlossaryInjectionTests(unittest.TestCase):
    """术语对照：QU 与回答提示词在含映射词时加对照，无映射词时逐字节不变。"""

    def test_qu_prompt_contains_glossary(self):
        from src.query_understanding import understand_query

        captured = {}

        class _FakeLLM:
            def chat(self, messages, usage_out=None, **kwargs):
                captured["user"] = messages[-1]["content"]
                return '{"intent":"i","vector_query":"预算"}', 0.01

        understand_query("A项目的预算", llm=_FakeLLM(),
                         term_glossary="【术语对照】A项目 即 凤凰项目。沿用用户叫法。\n")
        self.assertIn("【术语对照】A项目 即 凤凰项目", captured["user"])

    def test_qu_prompt_unchanged_without_glossary(self):
        from src.query_understanding import understand_query

        captured = {}

        class _FakeLLM:
            def chat(self, messages, usage_out=None, **kwargs):
                captured["user"] = messages[-1]["content"]
                return '{"intent":"i","vector_query":"预算"}', 0.01

        understand_query("预算多少", llm=_FakeLLM())
        self.assertNotIn("【术语对照】", captured["user"])

    def test_build_messages_glossary_and_byte_identity(self):
        from src.prompt import build_messages

        messages = build_messages("资料内容", "A项目的预算",
                                  term_glossary="【术语对照】A项目 即 凤凰项目。沿用用户叫法。\n")
        self.assertIn("【术语对照】A项目 即 凤凰项目", messages[-1]["content"])
        base = build_messages("资料内容", "A项目的预算")
        self.assertNotIn("【术语对照】", base[-1]["content"])
        # 空对照：消息内容与不传参数时逐字节一致
        same = build_messages("资料内容", "A项目的预算", term_glossary="")
        self.assertEqual(same[-1]["content"], base[-1]["content"])


if __name__ == "__main__":
    unittest.main()



class ProjectAliasTests(TempAuthDB):
    """映射表全称=登记项目名时：代号与别名可当作项目名解析（Web 范围与 MCP 参数共用）。"""

    def setUp(self) -> None:
        super().setUp()
        term_map.clear_cache()
        with auth_db._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO projects(name, direction_id, lead_department_id, note,"
                " revision, created_at) VALUES(?,?,?,?,?,?)",
                ("凤凰项目", None, None, "", 1, auth_db._now()))
            self.project_id = cursor.lastrowid
        term_map_store.create_entry("A项目", "凤凰项目", aliases=["凤凰"], actor="tester")

    def tearDown(self) -> None:
        term_map.clear_cache()
        super().tearDown()

    def test_resolve_by_code_and_alias(self):
        self.assertEqual(projects.resolve_project_filter("A项目", None, allow_name_variants=True),
                         [self.project_id])
        self.assertEqual(projects.resolve_project_filter("凤凰", None, allow_name_variants=True),
                         [self.project_id])
        # 全称（登记名）路径在有映射表时不受影响
        self.assertEqual(projects.resolve_project_filter("凤凰项目", None, allow_name_variants=True),
                         [self.project_id])

    def test_strict_mode_still_rejects(self):
        with self.assertRaises(ValueError):
            projects.resolve_project_filter("A项目", None, allow_name_variants=False)

    def test_unregistered_term_honest_error(self):
        with self.assertRaises(ValueError):
            projects.resolve_project_filter("B项目", None, allow_name_variants=True)


class ProjectTurnCodeTests(unittest.TestCase):
    """多轮指代：问题里写项目代号 → 等价命中该项目。"""

    def test_code_recognized_as_project(self):
        catalog = [{"id": 7, "name": "凤凰项目"}, {"id": 8, "name": "昆仑项目"}]
        with patched_snapshot():
            self.assertEqual(_project_turn("A项目进展如何", catalog), {"project_id": 7})
            self.assertEqual(_project_turn("凤凰进展如何", catalog), {"project_id": 7})
            self.assertEqual(_project_turn("无关的对话内容", catalog), {})


if __name__ == "__main__":
    unittest.main()
