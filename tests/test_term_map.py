"""术语映射匹配器测试：归一 / 词边界 / 最长优先 / 出网替换（仅敏感+总开关）/
显示还原（仅被替换条目）/ 术语对照 / 流式 / 检索加法。

直接构造 Snapshot，不依赖数据库；模块级旁路行为用 mock 掉 snapshot 验证。
"""
import unittest
from unittest import mock

from src import term_map
from src.term_map import DisplayRestorer, Entry, Snapshot, Usage


def make_snapshot(*entries, outbound_active: bool = False) -> Snapshot:
    return Snapshot([
        Entry(id=e["id"], code=e["code"], term=e["term"],
              aliases=tuple(e.get("aliases", ())), category=e.get("category", ""),
              sensitive=bool(e.get("sensitive", False)))
        for e in entries
    ], outbound_active=outbound_active)


PHOENIX = {"id": 1, "code": "A项目", "term": "凤凰项目", "aliases": ("凤凰",)}
KUNLUN = {"id": 2, "code": "B项目", "term": "昆仑项目", "aliases": ()}
JUNWEI = {"id": 5, "code": "J委", "term": "军委", "sensitive": True}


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

    # ---- 出网替换：仅敏感条目且总开关打开 ----
    def test_outbound_default_off_replaces_nothing(self):
        snap = make_snapshot(PHOENIX, JUNWEI)  # 敏感已标记，总开关关
        self.assertEqual(snap.to_outbound("军委与凤凰项目的预算"), "军委与凤凰项目的预算")

    def test_outbound_only_sensitive_entries_when_on(self):
        snap = make_snapshot(PHOENIX, JUNWEI, outbound_active=True)
        self.assertEqual(snap.to_outbound("军委与凤凰项目的预算"), "J委与凤凰项目的预算")
        self.assertEqual(snap.to_outbound("J委再谈军委"), "J委再谈J委")  # 代号幂等

    def test_outbound_alias_replaced_for_sensitive(self):
        snap = make_snapshot({"id": 6, "code": "QB", "term": "情报",
                              "aliases": ("情报活动",), "sensitive": True},
                             outbound_active=True)
        self.assertEqual(snap.to_outbound("收集情报开展情报活动"), "收集QB开展QB")

    def test_outbound_messages_scan_and_identity(self):
        snap = make_snapshot(PHOENIX, JUNWEI, outbound_active=True)
        messages = [{"role": "user", "content": "军委和凤凰项目的预算"},
                    {"role": "assistant", "content": "无映射词"}]
        out = snap.outbound_messages(messages)
        self.assertEqual(out[0]["content"], "J委和凤凰项目的预算")
        # 未替换的映射词进入扫描结果（凤凰项目），供拒答提示列出
        self.assertEqual(term_map.last_outbound_unflagged(), ["A项目"])
        untouched = [{"role": "user", "content": "没有命中"}]
        self.assertIs(snap.outbound_messages(untouched)[0], untouched[0])

    # ---- 显示还原：仅被替换条目，按用户叫法 ----
    def test_display_normal_entries_untouched(self):
        usage = self.snap.usage_for_question("凤凰项目预算多少")
        self.assertEqual(self.snap.to_display("凤凰项目预算100万，B项目为80万", usage),
                         "凤凰项目预算100万，B项目为80万")

    def test_display_replaced_entry_follows_user_wording(self):
        snap = make_snapshot(PHOENIX, JUNWEI, outbound_active=True)
        # 用户用全称问 → 回答里的代号还原成全称
        usage = snap.usage_for_question("军委预算多少")
        self.assertEqual(snap.to_display("J委预算为100万，含军费明细", usage),
                         "军委预算为100万，含军费明细")
        # 用户用代号问 → 回答保持代号
        usage = snap.usage_for_question("J委预算多少")
        self.assertEqual(snap.to_display("J委预算为100万", usage), "J委预算为100万")
        # 本轮没提到 → 保持代号（不落盘多余的真实名称）
        usage = snap.usage_for_question("预算规模如何")
        self.assertEqual(snap.to_display("J委预算为100万", usage), "J委预算为100万")

    def test_codes_to_terms_replaced_only(self):
        snap = make_snapshot(PHOENIX, JUNWEI)
        self.assertEqual(snap.codes_to_terms("J委与A项目"), "J委与A项目")  # 开关关：不动
        snap = make_snapshot(PHOENIX, JUNWEI, outbound_active=True)
        self.assertEqual(snap.codes_to_terms("J委与A项目"), "军委与A项目")  # 仅被替换条目

    def test_align_literal_replaced_entry(self):
        snap = make_snapshot(PHOENIX, JUNWEI, outbound_active=True)
        usage = snap.usage_for_question("军委工作方案.docx 进度如何")
        self.assertEqual(snap.align_literal("J委工作方案.docx", usage), "军委工作方案.docx")
        # 开关关：QU 回显原文，对齐无操作
        snap = make_snapshot(PHOENIX)
        usage = snap.usage_for_question("凤凰项目方案.docx 进度如何")
        self.assertEqual(snap.align_literal("凤凰项目方案.docx", usage), "凤凰项目方案.docx")

    # ---- 术语对照：未替换条目进提示词，敏感+开关打开的除外 ----
    def test_glossary_line_normal_entries(self):
        line = self.snap.glossary_line("A项目和B项目的负责人是谁")
        self.assertIn("【术语对照】A项目 即 凤凰项目", line)
        self.assertIn("B项目 即 昆仑项目", line)
        self.assertIn("沿用用户问题中的叫法", line)
        self.assertEqual(self.snap.glossary_line("今天天气如何"), "")

    def test_glossary_excludes_replaced_entries(self):
        snap = make_snapshot(PHOENIX, JUNWEI, outbound_active=True)
        line = snap.glossary_line("军委和A项目的预算")
        self.assertIn("【术语对照】A项目 即 凤凰项目", line)
        self.assertNotIn("J委 即 军委", line)  # J委 即 军委 不能写（=真实名称出网）
        # 开关关时敏感条目与普通条目一样进对照
        snap = make_snapshot(PHOENIX, JUNWEI)
        self.assertIn("J委 即 军委", snap.glossary_line("J委和A项目的预算"))

    # ---- 检索加法：始终生效（与开关无关）----
    def test_augment_query_text(self):
        usage = self.snap.usage_for_question("A项目预算多少")
        augmented = self.snap.augment_query_text("A项目预算多少", usage)
        self.assertIn("凤凰项目", augmented)
        self.assertIn("凤凰", augmented)
        self.assertTrue(augmented.startswith("A项目预算多少"))  # 只加不删
        again = self.snap.augment_query_text(augmented, usage)
        self.assertEqual(again, augmented)  # 已含对照写法时不重复追加
        usage = self.snap.usage_for_question("今天天气如何")
        self.assertEqual(self.snap.augment_query_text("今天天气如何", usage), "今天天气如何")

    def test_augment_from_qu_echoed_code(self):
        """追问场景：代号来自 QU 改写/历史带入（基准文本里有），问题原文没有。"""
        snap = make_snapshot(PHOENIX)
        usage = snap.usage_for_texts("它有哪些要求", "A项目的预算是多少")  # 基准含历史改写
        augmented = snap.augment_query_text("它有哪些要求", usage)
        self.assertIn("凤凰项目", augmented)

    def test_augment_keywords(self):
        usage = self.snap.usage_for_question("凤凰项目预算")
        keywords = self.snap.augment_keywords(["预算"], usage)
        self.assertIn("A项目", keywords)
        self.assertIn("预算", keywords)

    def test_alias_targets_and_codes_by_term(self):
        self.assertEqual(self.snap.alias_targets("A项目"), ["凤凰项目"])
        self.assertEqual(self.snap.alias_targets("凤凰"), ["凤凰项目"])
        self.assertEqual(self.snap.alias_targets("无关词"), [])
        self.assertEqual(sorted(self.snap.codes_by_term["凤凰项目"]), ["A项目", "凤凰"])

    def test_streaming_restorer_matches_wholesale(self):
        snap = make_snapshot(PHOENIX, JUNWEI, outbound_active=True)
        usage = snap.usage_for_question("军委预算多少")
        full = "根据资料，J委预算为100万，其中演习占60万。"
        expected = snap.to_display(full, usage)
        restorer = DisplayRestorer(snap, usage)
        out = ""
        step = 3  # 故意把词条劈开
        for i in range(0, len(full), step):
            out += restorer.feed(full[i:i + step])
        out += restorer.finish()
        self.assertEqual(out, expected)
        self.assertIn("军委预算为100万", out)

    def test_streaming_restorer_noop_when_off(self):
        snap = make_snapshot(PHOENIX, JUNWEI)
        usage = snap.usage_for_question("军委预算多少")
        restorer = DisplayRestorer(snap, usage)
        full = "J委预算为100万。"
        out = "".join(restorer.feed(ch) for ch in full) + restorer.finish()
        self.assertEqual(out, full)


class ModuleBypassTests(unittest.TestCase):
    """开关关闭 / 库不可用 → 模块级入口全部原样返回。"""

    def setUp(self) -> None:
        term_map.clear_cache()

    def tearDown(self) -> None:
        term_map.clear_cache()

    def test_snapshot_none_when_revision_unavailable(self):
        with mock.patch.object(term_map.auth_db, "retrieval_acl_revision", return_value=None):
            self.assertIsNone(term_map.snapshot())
            self.assertFalse(term_map.sensitive_outbound_active())
            self.assertEqual(term_map.to_outbound("军委"), "军委")
            self.assertEqual(term_map.to_display("J委", "军委"), "J委")
            self.assertEqual(term_map.augment_query_text("问题", "问题"), "问题")
            self.assertEqual(term_map.glossary_line("问题"), "")
            self.assertEqual(term_map.alias_targets("A项目"), [])
            self.assertEqual(term_map.codes_by_term_index(), {})

    def test_disabled_by_config(self):
        fake_cfg = mock.Mock()
        fake_cfg.term_map_enabled = False
        with mock.patch.object(term_map, "get_config", return_value=fake_cfg):
            self.assertIsNone(term_map.snapshot())
            self.assertEqual(term_map.codes_to_terms("J委"), "J委")


class QueryUnderstandingAugmentTests(unittest.TestCase):
    """Query 理解产物就地补全：检索字段加对照写法，字面字段对齐回用户写法。"""

    def test_augment_query_understanding(self):
        snap = make_snapshot(PHOENIX, KUNLUN)
        qu = mock.Mock()
        qu.vector_query = "A项目的预算"
        qu.keyword_query = ["预算"]
        qu.sub_queries = ["A项目预算", "昆仑项目工期"]
        qu.filters = {"source": "A项目方案.docx"}
        qu.metadata_scope = {"project": "A项目"}
        usage = snap.usage_for_texts("凤凰项目方案.docx 里凤凰项目和昆仑项目分别什么时候上线")
        with mock.patch.object(term_map, "snapshot", return_value=snap), \
                mock.patch.object(snap, "usage_for_texts", return_value=usage):
            term_map.augment_query_understanding(qu, "问题", "A项目的预算")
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
                mock.patch.object(snap, "usage_for_texts", return_value=empty):
            term_map.augment_query_understanding(qu, "无映射词问题")
        self.assertEqual(qu.vector_query, "预算")
        self.assertEqual(qu.metadata_scope, {})


if __name__ == "__main__":
    unittest.main()
