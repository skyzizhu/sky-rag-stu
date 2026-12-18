"""Project comparison from Web and MCP through the shared isolated evidence pipeline."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from src import auth_db, mcp_server, pipeline, projects
from src.project_comparison import parse_project_comparison
from src.query_understanding import QueryUnderstanding
from src.retriever import RetrievedItem
from tests._helpers import IngestHarness


COMBINED = "星云项目和天枢项目的负责人分别是谁？这两个项目的预算加起来是多少万元？"
HIGHEST = "星云、天枢、北斗三个项目里预算最大的是哪个项目？预算是多少？"


class ProjectComparisonTests(IngestHarness):
    def setUp(self):
        super().setUp()
        self.use_fakes()
        self.addCleanup(self.store.client.close)
        self.project_ids = {}
        for name, filename, text, groups in (
            ("星云项目", "a.md", "核心成员：陈明（项目负责人）、林岚（架构）。项目预算 1,350,000 元。", ["all"]),
            ("天枢项目", "b.md", "项目负责人：周红。项目预算：0.02 亿元。", ["all"]),
            ("北斗项目", "c.md", "项目负责人：王芳。项目预算：80 万元。", ["finance"]),
        ):
            self.project_ids[name] = projects.save_project(projects.ProjectFields(name, None, None, [], ""))["id"]
            self.ingest([self.write_note(text, filename)], default_project_id=self.project_ids[name],
                        default_groups=groups)

    def query(self, question, *, groups=("finance",), **kwargs):
        return pipeline.query_evidence(question, config=self.cfg, use_rerank=False,
                                       user_groups=list(groups), username="alice", **kwargs)

    def test_sum_has_citations_for_each_project_even_with_top_k_one(self):
        qu = QueryUnderstanding(COMBINED, ok=True, sub_queries=["预算", "负责人"],
                                filters={"source": "wrong.md"}, metadata_scope={"project": "星云项目"})
        with patch("src.pipeline.understand_query", return_value=qu) as understanding, \
             patch("src.pipeline.get_llm_client"):
            result, meta = self.query(COMBINED, top_k=1)
        understanding.assert_called_once()
        self.assertEqual(meta["route"], "project_comparison")
        self.assertEqual([s["source"] for s in result.sources], ["a.md", "b.md"])
        self.assertIn("负责人 陈明 [1]", result.answer)
        self.assertIn("负责人 周红 [2]", result.answer)
        self.assertIn("预算合计 335 万元** [1][2]", result.answer)

    def test_highest_checks_all_projects_and_does_not_expose_hidden_evidence(self):
        result, meta = self.query(HIGHEST, use_llm=False)
        self.assertEqual([s["source"] for s in result.sources], ["a.md", "b.md", "c.md"])
        self.assertIn("预算最高：天枢，200 万元** [1][2][3]", result.answer)
        self.assertFalse(meta["comparison"]["missing"])

        masked, meta = self.query(HIGHEST, groups=("engineering",), use_llm=False)
        self.assertEqual([s["source"] for s in masked.sources], ["a.md", "b.md"])
        self.assertEqual(meta["coverage"], "partial")
        self.assertEqual(meta["comparison"]["missing"], ["北斗的预算"])
        self.assertIn("无法计算全部项目", masked.answer)
        self.assertNotIn("预算最高", masked.answer)
        self.assertNotIn("80 万元", masked.answer)

    def test_declared_project_count_is_a_boundary_not_part_of_the_name(self):
        for wording in ("星云和天枢两个项目的负责人分别是谁？这两个项目的预算加起来是多少万元？",
                        "星云和天枢 2 个 项目的负责人分别是谁？"):
            with self.subTest(wording=wording):
                parsed = parse_project_comparison(wording)
                self.assertEqual(parsed.names, ("星云", "天枢"))
                self.assertTrue(parsed.valid_count)
                result, meta = self.query(wording, use_llm=False)
                self.assertEqual(meta["route"], "project_comparison")
                self.assertEqual({s["source"] for s in result.sources}, {"a.md", "b.md"})
                self.assertIn("陈明", result.answer)
                self.assertIn("周红", result.answer)
        parsed = parse_project_comparison("对比「星云」和「天枢两个项目」的预算")
        self.assertEqual(parsed.names, ("星云", "天枢两个项目"))

    def test_mcp_qa_and_search_reuse_comparison_and_identity(self):
        with patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})), \
             patch("src.config.get_config", return_value=replace(self.cfg, query_understanding=False)):
            qa = json.loads(mcp_server._tool_cc_knowledge_qa_impl(HIGHEST))
            search = json.loads(mcp_server._tool_cc_knowledge_search_impl(HIGHEST, top_k=12, max_evidence_tokens=8000))
        self.assertEqual(qa["coverage"], "partial")
        self.assertIn("无法计算全部项目", qa["answer"])
        self.assertEqual({row["source"] for row in search["matches"]}, {"a.md", "b.md"})
        self.assertEqual(search["coverage_details"]["comparison"]["missing"], ["北斗的预算"])
        self.assertEqual(search["evidence_budget"]["max_evidence_tokens"], 8000)
        self.assertEqual([entry["sources"] for entry in search["coverage_details"]["comparison"]["projects"]], [[1], [2], []])

    def _mcp_comparison(self, question):
        """走真实 MCP search 的项目对比通道，记录每个项目分支拿到的 token 预算。"""
        query_evidence = pipeline.query_evidence
        questions = []
        sky = self.project_ids["星云项目"]
        other = self.project_ids["天枢项目"]

        def query(question, *args, **kwargs):  # 顶层以 question= 关键字调入，形参名不能改
            if question == "项目预算金额":
                [project_id] = kwargs["filters"]["project_id"]
                questions.append((project_id, kwargs["evidence_max_tokens"]))
            return query_evidence(question, *args, **kwargs)

        def retrieve(question, *, filters, **kwargs):
            [project_id] = filters["project_id"]
            text = "项目预算：135 万元。" if project_id == sky else "项目预算：200 万元。" + "背景。" * 1100
            return [RetrievedItem(1, 1.0, text, {"document_id": str(project_id),
                                                 "source": f"{project_id}.md"}, "关键词")]

        with patch.object(pipeline, "query_evidence", side_effect=query), \
             patch.object(pipeline, "get_retriever", return_value=SimpleNamespace(retrieve=retrieve)):
            response = json.loads(mcp_server._tool_cc_knowledge_search_impl(question))
        return sky, other, questions, response

    def test_mcp_comparison_redistributes_only_to_project_with_budget_omission(self):
        # V3.9.1 预扩容后，带「分别/多少」标记的问法在入口即放到渠道上限（见下一个用例）；
        # 这里用不含标记的问法检验预算重分配：默认预算对半分，不够的一方借余量重查。
        sky, other, questions, response = self._mcp_comparison("对比星云和天枢两个项目的预算")
        self.assertEqual(questions[:2], [(sky, 2000), (other, 2000)])
        self.assertEqual(len(questions), 3)
        self.assertEqual(questions[2][0], other)
        self.assertGreater(questions[2][1], 3000)
        self.assertEqual(response["evidence_budget"]["expanded_by"], ["max_evidence_tokens"])
        self.assertFalse(response["coverage_details"]["comparison"]["missing"])
        self.assertEqual([p["sources"] for p in response["coverage_details"]["comparison"]["projects"]], [[1], [2]])

    def test_mcp_comparison_with_multipoint_marker_is_pre_expanded(self):
        # 带标记：入口即 8000 tokens，两个项目各分 4000，长卡片一次放下，无需重分配
        sky, other, questions, response = self._mcp_comparison("星云和天枢两个项目的预算分别是多少？")
        self.assertEqual(questions, [(sky, 4000), (other, 4000)])
        self.assertEqual(response["evidence_budget"]["expanded_by"], [])
        self.assertFalse(response["coverage_details"]["comparison"]["missing"])
        self.assertEqual([p["sources"] for p in response["coverage_details"]["comparison"]["projects"]], [[1], [2]])

    def test_department_budget_uses_ordinary_retrieval_even_with_introductory_comma(self):
        self.ingest([self.write_note("2024 年度研发部预算为 520 万元。", "department-budget.md")],
                    default_department="财务部", default_groups=["finance"])
        for question in ("我们财务部想核对一下，研发部今年的预算是多少？",
                         "财务部和研发部的预算分别是多少？"):
            with self.subTest(question=question):
                result, meta = self.query(question, use_llm=False)
                self.assertEqual(meta["route"], "ordinary")
                self.assertNotIn("project_id", result.filters)
                self.assertIn("department-budget.md", {s["source"] for s in result.sources})
        self.assertIsNone(parse_project_comparison("我们财务部想核对一下，研发部今年的预算是多少？"))
        result, meta = self.query("星云和天枢的预算分别是多少？", use_llm=False)
        self.assertEqual(meta["route"], "project_comparison")
        self.assertEqual({s["source"] for s in result.sources}, {"a.md", "b.md"})

        from datetime import date
        from src.prompt import build_messages
        messages = build_messages("2024 年度研发部预算为 520 万元。", "研发部今年的预算是多少？")
        self.assertIn(date.today().isoformat(), messages[0]["content"])
        self.assertIn("标明其实际年份", messages[0]["content"])

    def test_participant_roster_uses_registered_membership_and_visible_budget_evidence(self):
        finance = auth_db.create_department("市场部")["id"]
        for name, project_id in self.project_ids.items():
            lead = finance if name == "星云项目" else None
            projects.save_project(projects.ProjectFields(name, None, lead, [finance], ""), project_id=project_id,
                                  revision=projects.get_project(project_id)["revision"])
        self.ingest([self.write_note("天枢产品发布，项目预算 800 万元。", "launch-news.md")],
                    default_groups=["all"])
        question = "市场部参与了哪些项目？参与的项目里哪个预算更高，是多少万元？"
        result, meta = self.query(question, groups=("engineering",), use_llm=False)
        self.assertEqual(meta["route"], "project_comparison")
        self.assertEqual({s["source"] for s in result.sources}, {"a.md", "b.md"})
        self.assertIn("预算最高：天枢项目，200 万元", result.answer)
        self.assertNotIn("北斗项目", result.answer)
        self.assertNotIn("800", result.answer)

    def test_explicit_filters_and_multiple_scope_errors(self):
        cases = (
            (HIGHEST, {"project_id": [self.project_ids["星云项目"]]}, "conflict"),
            ("星云、天枢三个项目里预算最高的是哪个项目？", {}, "comparison_count"),
            ("星云、天枢三个项目的预算合计是多少？", {}, "comparison_count"),
            ("星云、星云项目的预算合计多少？", {}, "comparison_count"),
        )
        with patch("src.pipeline.get_retriever") as retrieve:
            for question, filters, expected in cases:
                with self.subTest(question=question):
                    result, meta = self.query(question, filters=filters, use_llm=False)
                    self.assertEqual(meta["scope_issue"], expected)
                    self.assertFalse(result.sources)
            retrieve.assert_not_called()
        filtered, meta = self.query(COMBINED, filters={"source": "a.md"}, use_llm=False)
        self.assertEqual([s["source"] for s in filtered.sources], ["a.md"])
        self.assertEqual(meta["coverage"], "partial")
        self.assertNotIn("335", filtered.answer)

    def test_unregistered_or_ambiguous_projects_do_not_authorize_full_comparison(self):
        # The pipeline can return scoped candidates for unregistered project names.
        for question in ("星云、天枢、陌生三个项目里预算最高的是哪个项目？",
                         "星云、天枢、陌生三个项目的预算合计是多少？", "查星云项目或天枢项目的预算"):
            with self.subTest(question=question), patch("src.pipeline.get_retriever") as retrieve:
                retrieve.return_value.retrieve.return_value = []
                result, meta = self.query(question, filters={}, use_llm=False)
                self.assertEqual(meta["scope_fallback"]["issue"], "multiple")
                self.assertFalse(result.sources)
                self.assertNotIn("335", result.answer or "")
                self.assertFalse(mcp_server._evidence_policy(meta, refused=True)["can_claim_complete"])
                retrieve.assert_called()

    def test_conflicting_amounts_prevent_aggregation_and_quote_preserves_name(self):
        self.ingest([self.write_note("项目预算 144 万元。", "contradiction.md")],
                    default_project_id=self.project_ids["星云项目"])
        result, meta = self.query(COMBINED, use_llm=False)
        self.assertIn("预算证据有冲突", result.answer)
        self.assertIn("星云项目的预算", meta["comparison"]["missing"])
        self.assertNotIn("预算合计", result.answer)
        parsed = parse_project_comparison("比较「星云和天枢」项目和「北斗项目」的预算")
        self.assertEqual(parsed.names, ("星云和天枢", "北斗项目"))
        self.assertIsNone(parse_project_comparison("星云和天枢的 2024 年预算是多少？"))

    def test_permission_change_during_comparison_discards_all_results(self):
        original = pipeline.query_evidence
        changed = []
        def change_after_first_project(*args, **kwargs):
            payload = original(*args, **kwargs)
            if not changed:
                with auth_db.document_acl_write():
                    pass
                changed.append(True)
            return payload
        with patch("src.pipeline.query_evidence", side_effect=change_after_first_project):
            result, meta = self.query(COMBINED, use_llm=False)
        self.assertTrue(changed)
        self.assertEqual(meta["scope_issue"], "index_changed")
        self.assertFalse(result.sources)
        self.assertFalse(result.retrieved)
        self.assertNotIn("335", result.answer)
