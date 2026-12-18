"""术语映射 MCP 出站替换测试：仅敏感条目且总开关打开才替换 + 拒答提示。"""
import json
import unittest
from unittest import mock

from src import mcp_server, term_map
from src.llm import LLMClient
from src.pipeline import QAResult
from tests.test_term_map import make_snapshot


PHOENIX = {"id": 1, "code": "A项目", "term": "凤凰项目", "aliases": ("凤凰",)}
JUNWEI = {"id": 5, "code": "J委", "term": "军委", "sensitive": True}


def patched_snapshot(entries=(PHOENIX,), outbound_active: bool = False):
    return mock.patch.object(term_map, "snapshot",
                             return_value=make_snapshot(*entries, outbound_active=outbound_active))


class OutboundObjTests(unittest.TestCase):
    """递归替换：dict/list 深遍历、键名不转换、无替换时原对象返回。"""

    def test_walk_and_keys_preserved(self):
        from src.term_map import _outbound_walk

        snap = make_snapshot(PHOENIX, JUNWEI, outbound_active=True)
        payload = {"answer": "军委预算100万", "sources": [{"source": "军委方案.docx"}],
                   "count": 3, "flag": True, "note": None}
        result = _outbound_walk(payload, snap)
        self.assertEqual(result["answer"], "J委预算100万")
        self.assertEqual(result["sources"][0]["source"], "J委方案.docx")
        self.assertEqual(result["count"], 3)
        self.assertIs(result["flag"], True)
        self.assertIsNone(result["note"])

    def test_module_bypass_returns_same_object(self):
        with mock.patch.object(term_map, "snapshot", return_value=None):
            payload = {"answer": "军委"}
            self.assertIs(term_map.outbound_obj(payload), payload)


class KnowledgeQaOutboundTests(unittest.TestCase):
    """cc_knowledge_qa 返回内容：仅「敏感∧总开关」条目被替换。"""

    def _qa_result(self) -> QAResult:
        return QAResult(
            question="军委预算多少",
            answer="军委预算为100万，见来源。",
            retrieved=[], context="",
            sources=[{"rank": 1, "source": "军委方案.docx", "document_id": "doc_9f2c",
                      "chunk_ids": ["c1"], "text": "军委预算为100万。", "score": 0.9}],
            filters={},
        )

    def _impl_output(self) -> str:
        """impl 的原始 JSON（替换前）——Windows 测试环境建不了事件循环，
        这里对 impl 输出直接应用包装层用的同一个 _outbound_json 验证转换。"""
        result = self._qa_result()
        with mock.patch.object(mcp_server, "_run_context_query", return_value=(result, None)):
            return mcp_server._tool_cc_knowledge_qa_impl("军委预算多少", 5, None, None,
                                                      None, None)

    def test_sensitive_replaced_when_switch_on(self):
        with patched_snapshot((PHOENIX, JUNWEI), outbound_active=True):
            out = mcp_server._outbound_json(self._impl_output())
        payload = json.loads(out)
        self.assertEqual(payload["answer"], "J委预算为100万，见来源。")
        self.assertEqual(payload["sources"][0]["source"], "J委方案.docx")
        self.assertEqual(payload["sources"][0]["document_id"], "doc_9f2c")  # 编号不动

    def test_switch_off_and_normal_entries_untouched(self):
        # 总开关关：敏感条目也不替换
        with patched_snapshot((PHOENIX, JUNWEI)):
            out = mcp_server._outbound_json(self._impl_output())
        payload = json.loads(out)
        self.assertEqual(payload["answer"], "军委预算为100万，见来源。")
        # 开关开但条目未标敏感：不替换
        with patched_snapshot((PHOENIX,), outbound_active=True):
            out = mcp_server._outbound_json(self._impl_output())
        self.assertEqual(json.loads(out)["answer"], "军委预算为100万，见来源。")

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

    def test_translate_with_terms_lists_unflagged(self):
        client = LLMClient.__new__(LLMClient)  # 跳过 __init__（不发网络）
        exc = self._FakeStatusError("Error code: 400 - content filter triggered", status_code=400)
        with mock.patch.object(term_map, "last_outbound_unflagged", return_value=["QB", "J队"]):
            err = client._translate_with_terms(exc)
        self.assertIn("安全策略", str(err))
        self.assertIn("QB、J队", str(err))
        self.assertIn("映射表", str(err))

    def test_translate_with_terms_no_terms_unchanged(self):
        client = LLMClient.__new__(LLMClient)
        exc = self._FakeStatusError("Error code: 400 - content filter triggered", status_code=400)
        with mock.patch.object(term_map, "last_outbound_unflagged", return_value=[]):
            err = client._translate_with_terms(exc)
        self.assertNotIn("映射词", str(err))


if __name__ == "__main__":
    unittest.main()
