"""术语映射匹配器测试：归一 / 词边界 / 最长优先 / 出网 / 显示还原 / 流式 / 检索加法。

直接构造 Snapshot，不依赖数据库；模块级旁路行为用 mock 掉 snapshot 验证。
"""
import unittest
from unittest import mock

from src import term_map
from src.term_map import DisplayRestorer, Entry, Snapshot, Usage


def make_snapshot(*entries) -> Snapshot:
    return Snapshot([
        Entry(id=e["id"], code=e["code"], term=e["term"],
              aliases=tuple(e.get("aliases", ())), category=e.get("category", ""))
        for e in entries
    ])


PHOENIX = {"id": 1, "code": "A项目", "term": "凤凰项目", "aliases": ("凤凰",)}
KUNLUN = {"id": 2, "code": "B项目", "term": "昆仑项目", "aliases": ()}


class MatcherTests(unittest.TestCase):

    def setUp(self) -> None:
        self.snap = make_snapshot(PHOENIX, KUNLUN)

    def test_normalization_fullwidth_case_space(self):
        hits = self.snap.find("Ａ项目进展（全角+大写）")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].variant.entry.id, 1)

    def test_ascii_word_boundary(self):
        snap = make_snapshot({"id": 3, "code": "AI", "term": "人工智能平台"})
        self.assertEqual(snap.find("我们用API和AIR系统"), [])
        self.assertEqual(len(snap.find("部署 AI 系统")), 1)

    def test_longest_first_no_overlap(self):
        snap = make_snapshot(PHOENIX, {"id": 4, "code": "A", "term": "甲项目"})
        hits = snap.find("A项目")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].variant.entry.id, 1)  # 「A项目」整体命中，短代号让位

    def test_to_outbound_replaces_term_and_alias(self):
        # 出网形式只保留代号：全称、别名一律换成代号；代号本身幂等
        self.assertEqual(self.snap.to_outbound("凤凰项目（凤凰）和昆仑项目"),
                         "A项目（A项目）和B项目")
        self.assertEqual(self.snap.to_outbound("A项目"), "A项目")

    def test_usage_and_display_rules(self):
        # 场景1：用户用代号问 → 回答里的代号保持
        usage = self.snap.usage_for_question("A项目预算多少")
        self.assertTrue(usage.has_code)
        self.assertEqual(self.snap.to_display("A项目预算是100万，B项目为80万", usage),
                         "A项目预算是100万，B项目为80万")
        # 场景2：用户用全称问 → 该条目还原成用户写法；没提的条目也整体还原全称
        # （问题里没有任何代号 → 按用户用词走）
        usage = self.snap.usage_for_question("凤凰项目预算多少")
        self.assertFalse(usage.has_code)
        self.assertEqual(self.snap.to_display("A项目预算是100万，B项目为80万", usage),
                         "凤凰项目预算是100万，昆仑项目为80万")
        # 场景2b：用户用别名问 → 还原成别名
        usage = self.snap.usage_for_question("凤凰的预算多少")
        self.assertEqual(self.snap.to_display("A项目预算是100万", usage),
                         "凤凰预算是100万")
        # 场景3：问题什么都没提 → 所有代号还原全称
        usage = Usage()
        self.assertEqual(self.snap.to_display("A项目与B项目的差值", usage),
                         "凤凰项目与昆仑项目的差值")

    def test_codes_to_terms_unconditional(self):
        self.assertEqual(self.snap.codes_to_terms("A项目与B项目"), "凤凰项目与昆仑项目")

    def test_align_literal(self):
        usage = self.snap.usage_for_question("凤凰项目方案.docx 进度如何")
        self.assertEqual(self.snap.align_literal("A项目方案.docx", usage), "凤凰项目方案.docx")
        usage = self.snap.usage_for_question("A项目方案.docx 进度如何")
        self.assertEqual(self.snap.align_literal("A项目方案.docx", usage), "A项目方案.docx")

    def test_augment_query_text(self):
        usage = self.snap.usage_for_question("A项目预算多少")
        augmented = self.snap.augment_query_text("A项目预算多少", usage)
        self.assertIn("凤凰项目", augmented)
        self.assertIn("凤凰", augmented)
        self.assertTrue(augmented.startswith("A项目预算多少"))  # 只加不删
        # 已含对照写法时不重复追加
        again = self.snap.augment_query_text(augmented, usage)
        self.assertEqual(again, augmented)
        # 无映射词 → 原样
        usage = self.snap.usage_for_question("今天天气如何")
        self.assertEqual(self.snap.augment_query_text("今天天气如何", usage), "今天天气如何")

    def test_augment_keywords(self):
        usage = self.snap.usage_for_question("凤凰项目预算")
        keywords = self.snap.augment_keywords(["预算"], usage)
        self.assertIn("A项目", keywords)
        self.assertIn("预算", keywords)

    def test_alias_targets_and_codes_by_term(self):
        self.assertEqual(self.snap.alias_targets("A项目"), ["凤凰项目"])
        self.assertEqual(self.snap.alias_targets("凤凰"), ["凤凰项目"])
        self.assertEqual(self.snap.alias_targets("无关词"), [])
        # codes_by_term 的键是 NFKC+casefold（保留空白）：全称 → 代号+别名，
        # 多轮指代里这些写法与登记项目名等价
        self.assertEqual(sorted(self.snap.codes_by_term["凤凰项目"]), ["A项目", "凤凰"])

    def test_streaming_restorer_matches_wholesale(self):
        usage = self.snap.usage_for_question("凤凰项目预算多少")
        full = "根据资料，A项目预算为100万，其中凤凰项目一期占60万。"
        expected = self.snap.to_display(full, usage)
        restorer = DisplayRestorer(self.snap, usage)
        out = ""
        step = 3  # 故意把词条劈开
        for i in range(0, len(full), step):
            out += restorer.feed(full[i:i + step])
        out += restorer.finish()
        self.assertEqual(out, expected)
        self.assertIn("凤凰项目预算为100万", out)

    def test_outbound_messages(self):
        messages = [{"role": "user", "content": "凤凰项目预算多少"},
                    {"role": "assistant", "content": "无映射词的消息"}]
        out = self.snap.outbound_messages(messages)
        self.assertEqual(out[0]["content"], "A项目预算多少")
        self.assertEqual(out[1]["content"], "无映射词的消息")
        untouched = [{"role": "user", "content": "没有命中"}]
        same = self.snap.outbound_messages(untouched)
        self.assertIs(same[0], untouched[0])  # 无命中：原对象返回，零拷贝


class ModuleBypassTests(unittest.TestCase):
    """开关关闭 / 库不可用 → 模块级入口全部原样返回。"""

    def setUp(self) -> None:
        term_map.clear_cache()

    def tearDown(self) -> None:
        term_map.clear_cache()

    def test_snapshot_none_when_revision_unavailable(self):
        with mock.patch.object(term_map.auth_db, "retrieval_acl_revision", return_value=None):
            self.assertIsNone(term_map.snapshot())
            self.assertEqual(term_map.to_outbound("凤凰项目"), "凤凰项目")
            self.assertEqual(term_map.to_display("A项目", "凤凰项目"), "A项目")
            self.assertEqual(term_map.augment_query_text("问题", "问题"), "问题")
            self.assertEqual(term_map.alias_targets("A项目"), [])
            self.assertEqual(term_map.codes_by_term_index(), {})

    def test_disabled_by_config(self):
        fake_cfg = mock.Mock()
        fake_cfg.term_map_enabled = False
        with mock.patch.object(term_map, "get_config", return_value=fake_cfg):
            self.assertIsNone(term_map.snapshot())
            self.assertEqual(term_map.codes_to_terms("A项目"), "A项目")


class QueryUnderstandingAugmentTests(unittest.TestCase):
    """Query 理解产物就地补全：检索字段加对照、字面字段对齐回问题写法。"""

    def test_augment_query_understanding(self):
        snap = make_snapshot(PHOENIX, KUNLUN)
        qu = mock.Mock()
        qu.vector_query = "A项目的预算"
        qu.keyword_query = ["预算"]
        qu.sub_queries = ["A项目预算", "昆仑项目工期"]
        qu.filters = {"source": "A项目方案.docx"}
        qu.metadata_scope = {"project": "A项目"}
        usage = snap.usage_for_question("凤凰项目方案.docx 里凤凰项目和昆仑项目分别什么时候上线")
        with mock.patch.object(term_map, "snapshot", return_value=snap), \
                mock.patch.object(snap, "usage_for_question", return_value=usage):
            term_map.augment_query_understanding(qu, "问题")
        self.assertIn("凤凰项目", qu.vector_query)      # 全称补进检索语句
        self.assertIn("A项目", qu.keyword_query)
        self.assertIn("凤凰项目", qu.sub_queries[0])
        self.assertIn("B项目", qu.sub_queries[1])       # 子查询补代号
        self.assertEqual(qu.filters["source"], "凤凰项目方案.docx")
        self.assertEqual(qu.metadata_scope["project"], "凤凰项目")

    def test_augment_noop_without_usage(self):
        snap = make_snapshot(PHOENIX)
        qu = mock.Mock()
        qu.vector_query = "预算"
        qu.keyword_query = []
        qu.sub_queries = []
        qu.filters = {}
        qu.metadata_scope = {}
        empty = Usage()
        with mock.patch.object(term_map, "snapshot", return_value=snap), \
                mock.patch.object(snap, "usage_for_question", return_value=empty):
            term_map.augment_query_understanding(qu, "无映射词问题")
        self.assertEqual(qu.vector_query, "预算")
        self.assertEqual(qu.metadata_scope, {})


if __name__ == "__main__":
    unittest.main()
