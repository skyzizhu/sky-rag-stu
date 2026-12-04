"""术语映射 MCP 出站代号化测试：工具返回内容统一出网 + 拒答提示。"""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from src import mcp_server, term_map
from src.llm import LLMClient
from src.pipeline import QAResult
from tests.test_term_map import make_snapshot


PHOENIX = {"id": 1, "code": "A项目", "term": "凤凰项目", "aliases": ("凤凰",)}


def patched_snapshot(entries=(PHOENIX,)):
    return mock.patch.object(term_map, "snapshot",
                             return_value=make_snapshot(*entries))


class OutboundObjTests(unittest.TestCase):
    """递归出网化：dict/list 深遍历、键名不转换、无映射时原对象返回。"""

    def test_walk_and_keys_preserved(self):
        from src.term_map import _outbound_walk

        snap = make_snapshot(PHOENIX)
        payload = {"answer": "凤凰项目预算100万", "sources": [{"source": "凤凰项目方案.docx"}],
                   "count": 3, "flag": True, "note": None}
        result = _outbound_walk(payload, snap)
        self.assertEqual(result["answer"], "A项目预算100万")
        self.assertEqual(result["sources"][0]["source"], "A项目方案.docx")
        self.assertEqual(result["count"], 3)
        self.assertIs(result["flag"], True)
        self.assertIsNone(result["note"])

    def test_module_bypass_returns_same_object(self):
        with mock.patch.object(term_map, "snapshot", return_value=None):
            payload = {"answer": "凤凰项目"}
            self.assertIs(term_map.outbound_obj(payload), payload)


class KnowledgeQaOutboundTests(unittest.TestCase):
    """knowledge_qa 返回的 answer/sources 统一换成代号。"""

    def _qa_result(self) -> QAResult:
        return QAResult(
            question="凤凰项目预算多少",
            answer="凤凰项目预算为100万，见来源。",
            retrieved=[], context="",
            sources=[{"rank": 1, "source": "凤凰项目方案.docx", "document_id": "doc_9f2c",
                      "chunk_ids": ["c1"], "text": "凤凰项目预算为100万。", "score": 0.9}],
            filters={},
        )

    def _impl_output(self) -> str:
        """impl 的原始 JSON（出网化前）——Windows 测试环境建不了事件循环，
        这里对 impl 输出直接应用包装层用的同一个 _outbound_json 验证转换。"""
        result = self._qa_result()
        with mock.patch.object(mcp_server, "_run_context_query", return_value=(result, None)):
            return mcp_server._tool_knowledge_qa_impl("凤凰项目预算多少", 5, None, None,
                                                      None, None)

    def test_answer_and_sources_outbound(self):
        with patched_snapshot():
            out = mcp_server._outbound_json(self._impl_output())
        payload = json.loads(out)
        self.assertEqual(payload["answer"], "A项目预算为100万，见来源。")
        self.assertEqual(payload["sources"][0]["source"], "A项目方案.docx")
        self.assertEqual(payload["sources"][0]["document_id"], "doc_9f2c")  # 编号不动

    def test_disabled_keeps_original(self):
        fake_cfg = SimpleNamespace(term_map_enabled=False, term_map_mcp_outbound=True)
        with mock.patch("src.config.get_config", return_value=fake_cfg):
            out = mcp_server._outbound_json(self._impl_output())
        payload = json.loads(out)
        self.assertEqual(payload["answer"], "凤凰项目预算为100万，见来源。")
        self.assertEqual(payload["sources"][0]["source"], "凤凰项目方案.docx")

    def test_outbound_json_passthrough_on_non_json(self):
        with patched_snapshot():
            self.assertEqual(mcp_server._outbound_json("不是JSON的文本"), "不是JSON的文本")


class PolicyHintTests(unittest.TestCase):
    """拒答识别：报错文本命中安全策略特征词时附加指引，其余错误文案不变。"""

    class _FakeStatusError(Exception):
        def __init__(self, message, status_code=None):
            super().__init__(message)
            self.status_code = status_code

    def test_policy_hit_adds_hint(self):
        err = LLMClient._translate_error(self._FakeStatusError(
            "Error code: 400 - content filter triggered", status_code=400))
        self.assertIn("安全策略", str(err))
        self.assertIn("映射表", str(err))

    def test_policy_hit_without_status(self):
        err = LLMClient._translate_error(self._FakeStatusError("响应含 sensitive content"))
        self.assertIn("安全策略", str(err))

    def test_plain_400_unchanged(self):
        err = LLMClient._translate_error(self._FakeStatusError("bad request", status_code=400))
        self.assertEqual(str(err), "大模型服务返回客户端错误（400）。请检查 .env 里的配置项是否正确。")

    def test_balance_error_unchanged(self):
        err = LLMClient._translate_error(self._FakeStatusError("insufficient balance", status_code=402))
        self.assertIn("余额不足", str(err))


if __name__ == "__main__":
    unittest.main()
