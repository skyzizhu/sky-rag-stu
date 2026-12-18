"""Spoken scope coverage through Web evidence and MCP, with isolated dependencies."""
import json
from dataclasses import replace
from unittest import mock

from src import auth_db, business_directions, mcp_server, pipeline, projects
from src.query_scope import extract_scope
from src.query_understanding import QueryUnderstanding, understand_query
from tests._helpers import IngestHarness


class QueryScopeTests(IngestHarness):
    def setUp(self):
        super().setUp()
        self.use_fakes()
        self.addCleanup(self.store.client.close)
        engineering = auth_db.create_department("研发部")["id"]
        auth_db.create_user("alice", "test-password", department_id=engineering)
        direction = business_directions.create_direction("低空经济")["id"]
        self.regulatory = projects.save_project(
            projects.ProjectFields("低空监管平台", direction, None, [], ""))["id"]
        warning = projects.save_project(
            projects.ProjectFields("低空预警平台", direction, None, [], ""))["id"]
        for name, project, department, doc_type, groups, users in (
            ("report.md", self.regulatory, "研发部", "验收报告", ["all"], []),
            ("plan.md", self.regulatory, "研发部", "验收方案", [], ["alice"]),
            ("private.md", self.regulatory, "研发部", "验收报告", ["finance"], []),
            ("purchase.md", self.regulatory, "采购部", "验收报告", ["all"], []),
            ("design.md", self.regulatory, "研发部", "技术方案", ["all"], []),
            ("warning.md", warning, "研发部", "验收报告", ["all"], []),
        ):
            file = self.write_note("低空监管平台验收标准和性能要求。", name)
            self.ingest([file], default_project_id=project, default_department=department,
                        default_doc_type=doc_type, default_groups=groups, default_allowed_users=users)

    def evidence(self, question, **kwargs):
        return pipeline.query_evidence(question, user_groups=["engineering"], username="alice",
                                       config=self.cfg, use_rerank=False, **kwargs)

    def test_business_area_project_roster_counts_projects_without_files(self):
        direction = projects.get_project(self.regulatory)["direction_id"]
        projects.save_project(projects.ProjectFields("低空巡检平台", direction, None, [], "内部备注"))
        empty = business_directions.create_direction("待启动业务")["name"]
        identity = (["engineering"], "alice", {})
        with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=identity), \
             mock.patch.object(pipeline, "get_llm_client", side_effect=AssertionError("项目统计不应调用模型")), \
             mock.patch.object(pipeline, "get_retriever", side_effect=AssertionError("项目统计不应走正文检索")):
            for alias in ("业务领域", "领域", "业务方向", "主业务领域"):
                question = f"低空经济{alias}下都有几个项目？"
                web = pipeline.answer_question(question, config=self.cfg, user_groups=identity[0], username="alice")
                mcp = json.loads(mcp_server._tool_cc_knowledge_search_impl(question))
                self.assertEqual(web.evidence_meta["route"], "project_catalog")
                self.assertEqual(mcp["project_catalog"], web.evidence_meta["project_catalog"])
                self.assertFalse(mcp["refused"])
                self.assertFalse(mcp["matches"])
                self.assertEqual(mcp["project_catalog"]["total"], 3)
                self.assertEqual({row["name"] for row in mcp["project_catalog"]["projects"]},
                                 {"低空监管平台", "低空预警平台", "低空巡检平台"})
                self.assertNotIn("内部备注", web.answer)
            listing = json.loads(mcp_server._tool_cc_knowledge_search_impl("低空经济业务领域下有哪些项目？"))
            self.assertEqual(listing["project_catalog"]["total"], 3)
            zero = json.loads(mcp_server._tool_cc_knowledge_search_impl(f"{empty}业务领域下有哪些项目？"))
            self.assertFalse(zero["refused"])
            self.assertEqual(zero["project_catalog"]["total"], 0)
            unknown = json.loads(mcp_server._tool_cc_knowledge_search_impl("不存在业务领域下有哪些项目？"))
            self.assertTrue(unknown["refused"])
            self.assertIn("找不到主业务领域", unknown["reason"])

    def test_business_area_and_project_file_questions_use_visible_document_catalog(self):
        with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})), \
             mock.patch.object(pipeline, "get_llm_client", side_effect=AssertionError("明确的领域文件清单不应调用模型")), \
             mock.patch.object(pipeline, "get_retriever", side_effect=AssertionError("文件清单不应走正文检索")):
            for question, total in (("低空经济业务领域下有哪些资料文件？", 5),
                                    ("低空经济主业务领域下都有哪些文件？", 5),
                                    ("低空经济领域下低空监管平台项目下有哪些资料文件？", 4)):
                with self.subTest(question=question):
                    web, meta = self.evidence(question)
                    mcp = json.loads(mcp_server._tool_cc_knowledge_search_impl(question))
                    self.assertEqual(meta["route"], "catalog")
                    self.assertEqual(mcp["coverage_details"]["route"], "catalog")
                    self.assertEqual(meta["matched_documents"], total)
                    names = {row["source"] for row in mcp["matches"]}
                    self.assertEqual(names, {row["source"] for row in web.sources})
                    self.assertNotIn("private.md", names)

    def test_web_catalog_intersects_all_four_dimensions_and_acl(self):
        question = "帮我查低空经济方向下低空监管平台项目中归属研发部的验收资料"
        result, meta = self.evidence(question, use_llm=False)
        self.assertEqual(meta["route"], "catalog")
        self.assertEqual(meta["metadata_scope"], {
            "business_direction": "低空经济", "project": "低空监管平台",
            "department": "研发部", "doc_type": "验收资料",
        })
        self.assertEqual({s["source"] for s in result.sources}, {"report.md", "plan.md"})

    def test_mcp_raw_question_and_exact_type_argument(self):
        with mock.patch.object(mcp_server, "_identity_from_ctx",
                               return_value=(["engineering"], "alice", {})):
            result = json.loads(mcp_server._tool_cc_knowledge_search_impl(
                "查「低空监管平台」项目的验收资料", doc_type="验收报告"))
        self.assertEqual({s["source"] for s in result["matches"]}, {"report.md", "purchase.md"})
        self.assertEqual(result["filters_applied"]["project_id"], [self.regulatory])
        self.assertEqual(result["filters_applied"]["doc_type"], "验收报告")

    def test_relaxation_retains_spoken_scope_and_identity(self):
        question = "低空监管平台项目的验收报告里提到哪些标准？"
        qu = QueryUnderstanding(original=question, vector_query="性能要求", ok=True,
                                filters={"source": "missing.md"})
        with mock.patch("src.pipeline.understand_query", return_value=qu), \
             mock.patch("src.pipeline.get_llm_client"):
            result, meta = self.evidence(question)
        self.assertNotEqual(meta["route"], "catalog")
        self.assertEqual({s["source"] for s in result.sources}, {"report.md", "purchase.md"})
        self.assertEqual(result.filters["doc_type"], "验收报告")
        self.assertNotIn("source", result.filters)
        self.assertEqual(result.filters["__viewer__"]["username"], "alice")

    def test_domain_folder_scope_maps_folder_words_to_domains(self):
        """R6-M09 延伸：「项目文件夹/学习目录」= 领域范围的口头说法 → domain 过滤。

        病灶：「项目文件夹里有哪些文档？」被当成未知实体落进 LLM 枚举；
        正确行为是映射 domain=projects 并走零 LLM 目录通道。
        """
        from src.query_scope import domain_folder_scope
        self.assertEqual(domain_folder_scope("项目文件夹里有哪些文档？"), "projects")
        self.assertEqual(domain_folder_scope("项目目录里有哪些文件？"), "projects")
        self.assertEqual(domain_folder_scope("学习目录下的资料都有什么？"), "learning")
        self.assertEqual(domain_folder_scope("归档目录里的文件都有哪些？"), "archive")
        self.assertIsNone(domain_folder_scope("当前工作目录是什么？"))      # 程序语境
        self.assertIsNone(domain_folder_scope("知识库里有哪些文档？"))      # 无文件夹词

    def test_section_words_map_to_domains_but_domain_word_does_not(self):
        """2026-11-28 概念分离：知识板块（domain）与业务领域（business_direction）互不交叉。

        - 知识板块只认「板块 / 知识板块」及原有的「文件夹 / 目录」；
        - 「领域」一词专属业务领域（项目属性），不作为知识板块的别名：
          说「XX领域」的问句不按知识板块解析，交给 Query 理解按 business_direction 处理。
        """
        from src.query_scope import domain_folder_scope, inventory_domain_scope
        # 知识板块：板块 / 知识板块 / 文件夹
        self.assertEqual(domain_folder_scope("工作板块的资料有哪些？"), "work")
        self.assertEqual(domain_folder_scope("学习板块里有哪些文件？"), "learning")
        self.assertEqual(domain_folder_scope("项目板块下有哪些文档？"), "projects")
        self.assertEqual(domain_folder_scope("工作知识板块的资料有哪些？"), "work")
        self.assertEqual(domain_folder_scope("工作文件夹里有哪些文档？"), "work")
        # 「领域」不是知识板块：不再被解析成板块，也不再报板块范围错误
        for question in ("工作领域的资料有哪些？", "低空经济领域的资料有哪些？",
                         "云端业务领域的项目有哪些？", "业务领域有哪些项目？",
                         "主业务领域是云端业务的项目有哪些？"):
            with self.subTest(question=question):
                self.assertIsNone(domain_folder_scope(question))
                self.assertNotEqual(inventory_domain_scope(question, None)[1], "inventory_domain_unresolved")
        # 裸「板块」没有限定名，泛指全部
        self.assertIsNone(domain_folder_scope("板块里有哪些资料？"))
        # 真未登记的板块名仍要拒绝（分离没有放宽板块自身的校验）
        self.assertEqual(inventory_domain_scope("火星板块的文件清单", None)[1], "inventory_domain_unresolved")

    def test_folder_listing_question_routes_catalog_with_domain(self):
        from src.enumeration import enumeration_route
        self.assertEqual(enumeration_route("项目文件夹里有哪些文档？", True), "catalog")
        self.assertEqual(enumeration_route("知识库里有哪些文档？", True), "catalog")
        # 夹具默认在 learning 域；补一份 projects 域文档以验证 domain 过滤生效
        self.ingest([self.write_note("项目域的说明文档。", "proj_doc.md", folder="projects/general")])
        result, meta = self.evidence("项目文件夹里有哪些文档？", use_llm=False)
        self.assertEqual(meta["route"], "catalog")
        self.assertEqual(result.filters.get("domain"), "projects")
        self.assertEqual(meta.get("coverage"), "complete")
        self.assertTrue(result.sources)
        self.assertIn("proj_doc.md", {s["source"] for s in result.sources})
        for source in result.sources:
            self.assertEqual(source.get("domain"), "projects")

    def test_unresolved_scope_falls_back_but_conflict_does_not_search(self):
        with mock.patch("src.pipeline.get_retriever") as retriever:
            retriever.return_value.retrieve.return_value = []
            unresolved, meta = self.evidence("查「不存在」项目的验收资料", use_llm=False)
            self.assertEqual(meta["scope_fallback"]["issue"], "unresolved")
            self.assertNotIn("scope_issue", meta)
            self.assertEqual(unresolved.retrieved, [])
            conflict, meta = self.evidence("查低空监管平台项目的验收资料", use_llm=False,
                                           filters={"doc_type": "技术方案"})
            self.assertEqual(meta["scope_issue"], "conflict")
            self.assertEqual(conflict.retrieved, [])
            # 仅回退的那一次检索；conflict 不触发检索
            retriever.return_value.retrieve.assert_called_once()

    def test_project_scope_relaxes_when_linked_docs_miss_the_fact(self):
        """R6-M09：项目范围 0 召回的两级放宽。

        项目主档存在且库中有关联文档，但目标事实在未挂项目的跨项目文档
        （全公司台账）——二级去掉范围键重试并给出 relaxed_empty 提示；
        主档无任何关联文档时不放宽（诚实空）。
        """
        ledger = self.write_note("凤凰项目 M1 2026-04-30 M2 2026-06-30 M3 2026-09-15。",
                                 "ledger.md", "reference/general")
        self.ingest([ledger])  # 台账不挂项目
        phoenix = projects.save_project(projects.ProjectFields("凤凰项目", None, None, [], ""))["id"]
        charter = self.write_note("凤凰项目章程正文。", "charter.md")
        self.ingest([charter], default_project_id=phoenix)

        # 一级（保留 project_id）召回章程卡但问题问里程碑 → 模拟 0 召回：
        # 用 mock：首次（含范围）返回空，二级（无范围）返回台账卡。
        from src.retriever import RetrievedItem
        def fake_retrieve(query, top_k=None, filters=None, **kwargs):
            if filters and filters.get("project_id"):
                return []
            return [RetrievedItem(rank=1, score=0.5, text="凤凰项目 M1 2026-04-30。",
                                  metadata={"chunk_id": "c1", "source": "ledger.md",
                                            "document_id": "d_ledger", "version": "1.0"})]
        with mock.patch("src.pipeline.get_retriever") as retriever:
            retriever.return_value.retrieve.side_effect = fake_retrieve
            result, meta = self.evidence("凤凰项目的三个里程碑分别计划什么时候完成？", use_llm=False)
        self.assertEqual(meta["scope_fallback"]["issue"], "relaxed_empty")
        # mock 返回的伪造卡与真实库台账卡 chunk_id 不同，但语义同源：按集合断言
        self.assertEqual({s["source"] for s in result.sources}, {"ledger.md"})
        self.assertNotIn("project_id", result.filters)

    def test_comparison_with_unregistered_project_falls_back(self):
        """R6-C02：比较句式含未登记项目名 → 回退普通检索而非拦截。"""
        projects.save_project(projects.ProjectFields("天枢项目", None, None, [], ""))
        with mock.patch("src.pipeline.get_retriever") as retriever:
            retriever.return_value.retrieve.return_value = []
            result, meta = self.evidence(
                "天枢项目、不存在的项目、星云二期三个项目里预算最高的是哪个？", use_llm=False)
        self.assertNotEqual(result.answer, "无法确认所有要比较的项目，请核对项目名称。")
        self.assertNotIn("scope_notice", meta)  # 后续链路接管（multiple 回退或普通检索）
        retriever.return_value.retrieve.assert_called()

    def test_document_route_relaxes_inferred_source_with_notice(self):
        """R6-M09 残余：document 路由 QU 推断 source 0 召回 → 放宽重试 + 提示行。

        手动/MCP 指定的 source（在 filters 里）不放宽——与"手动设置不放宽"一致。
        """
        from src.retriever import RetrievedItem
        question = "三个里程碑的完成日期是什么时候？"
        qu = QueryUnderstanding(original=question, vector_query=question, ok=True,
                                enumeration=True,
                                filters={"source": "不存在的里程碑文档.md"})
        target = RetrievedItem(rank=1, score=0.5, text="凤凰项目 M1 2026-04-30。",
                               metadata={"chunk_id": "c1", "source": "ledger.md",
                                         "document_id": "d_ledger", "version": "1.0"})

        def fake_retrieve(query, top_k=None, filters=None, **kwargs):
            return [] if (filters or {}).get("source") else [target]
        with mock.patch("src.pipeline.understand_query", return_value=qu), \
             mock.patch("src.pipeline.get_llm_client"), \
             mock.patch("src.pipeline.get_retriever") as retriever:
            retriever.return_value.retrieve.side_effect = fake_retrieve
            result, meta = self.evidence(question)
        self.assertEqual(meta["scope_fallback"]["issue"], "source_relaxed")
        self.assertEqual([s["source"] for s in result.sources], ["ledger.md"])
        # 手动 source（filters 传入）0 召回不放宽：只检索一次、诚实空
        with mock.patch("src.pipeline.get_retriever") as retriever:
            retriever.return_value.retrieve.return_value = []
            result, meta = self.evidence("查凤凰项目的里程碑", use_llm=False,
                                         filters={"source": "不存在.md"})
        retriever.return_value.retrieve.assert_called_once()
        self.assertEqual(result.retrieved, [])

    def test_registered_project_suffix_and_charter_scope_keep_acl(self):
        full = projects.save_project(projects.ProjectFields("天枢项目", None, None, [], ""))["id"]
        short = projects.save_project(projects.ProjectFields("天枢", None, None, [], ""))["id"]
        for name, project, groups in (
            ("charter.md", full, ["all"]), ("restricted.md", full, ["finance"]),
            ("short.md", short, ["all"]), ("unlinked.md", None, ["all"]),
        ):
            file = self.write_note("天枢项目的章程记录了项目预算 200 万元、负责人周红和验收里程碑。", name)
            self.ingest([file], default_project_id=project, default_doc_type="项目章程", default_groups=groups)

        question = "天枢项目章程里列了哪些里程碑？"
        qu = QueryUnderstanding(original=question, vector_query=question, ok=True,
                                metadata_scope={"project": "天枢", "doc_type": "章程"})
        with mock.patch("src.pipeline.understand_query", return_value=qu), \
             mock.patch("src.pipeline.get_llm_client"):
            result, _ = self.evidence(question)
        self.assertEqual(result.filters["project_id"], [full])
        # 方案 A（项目语义补全）：挂接的 charter.md + 正文提及天枢的 unlinked.md
        self.assertEqual({s["source"] for s in result.sources}, {"charter.md", "unlinked.md"})
        with mock.patch.object(mcp_server, "_identity_from_ctx",
                               return_value=(["engineering"], "alice", {})):
            mcp = json.loads(mcp_server._tool_cc_knowledge_search_impl("天枢项目目前预算是多少？"))
        self.assertEqual(mcp["filters_applied"]["project_id"], [full])
        self.assertEqual({s["source"] for s in mcp["matches"]}, {"charter.md", "unlinked.md"})

        quoted, _ = self.evidence("查「天枢」项目的预算", use_llm=False)
        self.assertEqual(quoted.filters["project_id"], [short])
        conflict, meta = self.evidence(question, use_llm=False, filters={"project_id": [short]})
        self.assertEqual(meta["scope_issue"], "conflict")
        self.assertFalse(conflict.sources)

    def test_natural_project_alias_accepts_only_a_unique_variant(self):
        full = projects.save_project(projects.ProjectFields("天枢项目", None, None, [], ""))["id"]
        result, _ = self.evidence("查「天枢」项目的预算", use_llm=False)
        self.assertEqual(result.filters["project_id"], [full])
        self.assertFalse(result.sources)  # A master record does not link any existing documents.
        followed, _ = self.evidence("那这个项目的预算呢？", use_llm=False, history=[
            {"role": "user", "content": "查「天枢」项目的负责人"}])
        self.assertEqual(followed.filters["project_id"], [full])
        with self.assertRaises(ValueError):
            projects.resolve_project_filter("天枢", None)
        projects.save_project(projects.ProjectFields("天枢專案", None, None, [], ""))
        # 多个主档匹配「天枢」变体 → unresolved：回退全库语义检索（带 scope_fallback 标记），
        # 不再拦截；retrieve 必须被调用且不携带任何 project_id 过滤。
        with mock.patch("src.pipeline.get_retriever") as retrieve:
            retrieve.return_value.retrieve.return_value = []
            result, meta = self.evidence("查「天枢」项目的预算", use_llm=False)
            retrieve.return_value.retrieve.assert_called_once()
            self.assertNotIn("project_id", retrieve.return_value.retrieve.call_args.kwargs["filters"])
        self.assertEqual(meta["scope_fallback"]["issue"], "unresolved")
        self.assertFalse(result.sources)

    def test_project_reference_uses_selected_project_and_keeps_acl(self):
        for phrase in ("这个项目", "该项目", "本项目", "在所选项目", "请问当前项目"):
            with self.subTest(phrase=phrase):
                query = f"{phrase}的验收材料有哪些？"
                result, meta = self.evidence(query, use_llm=False, filters={"project_id": [self.regulatory]})
                self.assertEqual(meta["route"], "catalog")
                self.assertEqual({row["source"] for row in result.sources}, {"report.md", "plan.md", "purchase.md"})
        with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "guest", {})):
            result = json.loads(mcp_server._tool_cc_knowledge_search_impl(
                "这个项目的验收材料有哪些？", project="低空监管平台"))
        self.assertEqual({row["source"] for row in result["matches"]}, {"report.md", "purchase.md"})

    def test_unbound_project_reference_requests_clarification(self):
        with mock.patch("src.pipeline.get_retriever") as retrieve:
            result, meta = self.evidence("查这个项目的验收资料", use_llm=False)
        self.assertEqual(meta["scope_issue"], "project_reference")
        self.assertEqual(result.sources, [])
        retrieve.assert_not_called()
        self.assertEqual(extract_scope("「这个」项目的验收资料")["project"], "这个")
        self.assertNotIn("project", extract_scope("本项目的验收资料", {"project": "本项目"}))

    def test_project_reference_from_user_history_in_web_and_mcp(self):
        history = [{"role": "user", "content": "低空监管平台有哪些验收资料？"},
                   {"role": "assistant", "content": "建议看看低空预警平台。"}]
        question = "那这个项目的验收资料有哪些？"
        with mock.patch("src.pipeline.get_llm_client", side_effect=AssertionError("额外调用模型")):
            result, meta = self.evidence(question, history=history, use_llm=False)
            self.assertEqual(result.filters["project_id"], [self.regulatory])
            self.assertEqual(meta["metadata_scope"]["project"], "低空监管平台")
            with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})), \
                 mock.patch("src.config.get_config", return_value=replace(self.cfg, query_understanding=False)):
                search = json.loads(mcp_server._tool_cc_knowledge_search_impl(question, history=history))
                qa = json.loads(mcp_server._tool_cc_knowledge_qa_impl(question, history=history))
        self.assertEqual(search["filters_applied"]["project_id"], [self.regulatory])
        self.assertEqual({item["source"] for item in search["matches"]}, {"report.md", "purchase.md", "plan.md"})
        self.assertEqual({item["source"] for item in qa["sources"]}, {"report.md", "purchase.md", "plan.md"})

    def test_latest_project_switch_and_multi_project_ambiguity(self):
        history = [{"role": "user", "content": "先看低空监管平台"},
                   {"role": "user", "content": "再对比低空监管平台和低空预警平台"}]
        question = "查该项目的验收资料"
        with mock.patch("src.pipeline.get_retriever") as retrieve:
            result, meta = self.evidence(question, history=history, use_llm=False)
        self.assertEqual(meta["scope_issue"], "project_reference_ambiguous")
        self.assertFalse(result.sources)
        retrieve.assert_not_called()
        history.append({"role": "user", "content": "现在只看低空预警平台"})
        result, _ = self.evidence(question, history=history, use_llm=False)
        self.assertEqual(result.filters["project_id"], projects.resolve_project_filter("低空预警平台", None))
        result, _ = self.evidence(question, history=history, use_llm=False, filters={"project_id": [self.regulatory]})
        self.assertEqual(result.filters["project_id"], [self.regulatory])
        result, _ = self.evidence("查验收资料", history=history, use_llm=False)
        self.assertNotIn("project_id", result.filters)

    def test_mcp_unique_short_name_and_collision_are_logged(self):
        project = projects.save_project(projects.ProjectFields("天枢项目", None, None, [], ""))["id"]
        note = self.write_note("天枢项目的验收材料已归档。", "tender.md")
        self.ingest([note], default_project_id=project, default_groups=["all"])
        with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})):
            search = json.loads(mcp_server._tool_cc_knowledge_search_impl("验收材料", project="天枢"))
            self.assertEqual(search["filters_applied"]["project_id"], [project])
            self.assertEqual({row["source"] for row in search["matches"]}, {"tender.md"})
            projects.save_project(projects.ProjectFields("天枢专案", None, None, [], ""))
            with mock.patch.object(mcp_server, "_answer_in_scope") as run:
                error = json.loads(mcp_server._tool_cc_knowledge_search_impl("验收材料", project="天枢"))
                self.assertIn("匹配多个主档", error["error"])
                run.assert_not_called()
        bad, good = auth_db.list_qa_logs(limit=2, username="alice")
        self.assertEqual(bad["mcp_context"]["scope_issue"], "invalid_filter")
        self.assertEqual(good["mcp_context"]["project_source"], "project_argument")

    def test_mcp_followup_rejects_stale_project_argument_before_retrieval(self):
        history = [{"role": "user", "content": "先看低空监管平台项目。"},
                   {"role": "user", "content": "不，我说的是低空预警平台项目。"},
                   {"role": "assistant", "content": "好的。"}]
        with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})), \
             mock.patch.object(mcp_server, "_answer_in_scope") as run:
            for tool, result_key in ((mcp_server._tool_cc_knowledge_search_impl, "matches"),
                                     (mcp_server._tool_cc_knowledge_qa_impl, "sources")):
                reply = json.loads(tool("它的验收资料有哪些？", project=self.regulatory, history=history))
                self.assertEqual(reply["coverage_details"]["scope_issue"], "conflict")
                self.assertEqual(reply[result_key], [])
                self.assertTrue(reply["refused"])
            run.assert_not_called()
        log = auth_db.list_qa_logs(limit=1, username="alice")[0]
        self.assertEqual(log["mcp_context"], {
            "tool": "cc_knowledge_qa", "input_mode": "project_and_history", "history_count": 3,
            "project_source": "project_argument", "scope_issue": "conflict",
        })

    def test_mcp_preserves_explicit_scope_against_ordinary_history(self):
        history = [{"role": "user", "content": "先看低空预警平台项目。"}]
        with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})):
            question = "它的验收资料有哪些？"
            explicit = json.loads(mcp_server._tool_cc_knowledge_search_impl(
                question, project=self.regulatory, history=history))
            self.assertEqual({row["source"] for row in explicit["matches"]},
                             {"plan.md", "report.md", "purchase.md"})
            inferred = json.loads(mcp_server._tool_cc_knowledge_search_impl(question, history=history))
            self.assertEqual({row["source"] for row in inferred["matches"]}, {"warning.md"})
        self.assertEqual(auth_db.list_qa_logs(limit=1, username="alice")[0]["mcp_context"]["project_source"],
                         "history")

    def test_mcp_followup_with_no_visible_project_documents_keeps_scope(self):
        project = projects.save_project(projects.ProjectFields("仅财务可见项目", None, None, [], ""))["id"]
        self.ingest([self.write_note("验收标准和性能要求。", "finance-only.md")],
                    default_project_id=project, default_groups=["finance"])
        history = [{"role": "user", "content": "先看「仅财务可见项目」。"}]
        with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})):
            reply = json.loads(mcp_server._tool_cc_knowledge_search_impl("它的验收资料有哪些？", history=history))
        self.assertEqual(reply["filters_applied"]["project_id"], [project])
        self.assertEqual(reply["matches"], [])
        self.assertTrue(reply["refused"])

    def test_explicit_project_switch_and_correction_update_shared_scope(self):
        histories = (
            "现在只看低空预警平台项目的里程碑。",
            "我刚才说的是低空监管平台项目，现在只查低空预警平台项目。",
        )
        target = projects.resolve_project_filter("低空预警平台", None)
        for latest in histories:
            with self.subTest(latest=latest):
                history = [{"role": "user", "content": "先看低空监管平台项目。"},
                           {"role": "user", "content": latest}]
                result, meta = self.evidence("它的验收资料有哪些？", history=history, use_llm=False)
                self.assertEqual(result.filters["project_id"], target)
                self.assertNotIn("scope_issue", meta)
                self.assertEqual({s["source"] for s in result.sources}, {"warning.md"})
        result, meta = self.evidence("我之前说的是低空监管平台项目，现在只查低空预警平台项目的验收资料",
                                     use_llm=False)
        self.assertEqual(result.filters["project_id"], target)
        self.assertNotIn("scope_issue", meta)
        ambiguous = [{"role": "user", "content": "现在只看低空监管平台和低空预警平台两个项目。"}]
        _, meta = self.evidence("它的验收资料有哪些？", history=ambiguous, use_llm=False)
        self.assertEqual(meta["scope_issue"], "project_reference_ambiguous")

    def test_spoken_project_correction_in_web_and_mcp(self):
        previous = {"role": "user", "content": "先讨论低空监管平台项目。"}
        question = "这个项目的验收资料有哪些？"
        target = projects.resolve_project_filter("低空预警平台", None)
        with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})), \
             mock.patch("src.config.get_config", return_value=replace(self.cfg, query_understanding=False)), \
             mock.patch("src.pipeline.get_llm_client", side_effect=AssertionError("额外调用模型")):
            for correction in ("不，我说的是低空预警平台项目。", "不，是「低空预警平台」项目。"):
                with self.subTest(correction=correction):
                    history = [previous, {"role": "user", "content": correction}]
                    web, _ = self.evidence(question, history=history, use_llm=False)
                    search = json.loads(mcp_server._tool_cc_knowledge_search_impl(question, history=history))
                    qa = json.loads(mcp_server._tool_cc_knowledge_qa_impl(question, history=history))
                    self.assertEqual(web.filters["project_id"], target)
                    self.assertEqual(search["filters_applied"]["project_id"], target)
                    for sources in (web.sources, search["matches"], qa["sources"]):
                        self.assertEqual({row["source"] for row in sources}, {"warning.md"})

        same_turn, _ = self.evidence("不，我说的是低空预警平台项目的验收资料", use_llm=False)
        self.assertEqual(same_turn.filters["project_id"], target)
        self.assertEqual({row["source"] for row in same_turn.sources}, {"warning.md"})
        for correction, issue in (
            ("不，我说的是低空监管平台和低空预警平台两个项目。", "project_reference_ambiguous"),
            ("不，我说的是未登记项目。", "project_reference"),
            ("不是低空预警平台项目。", "project_reference"),
        ):
            with self.subTest(correction=correction):
                history = [previous, {"role": "user", "content": correction}]
                result, meta = self.evidence(question, history=history, use_llm=False)
                self.assertEqual(meta["scope_issue"], issue)
                self.assertEqual(result.sources, [])

    def test_bare_project_followup_shares_acl_and_stops_after_topic_change(self):
        question = "它的验收资料有哪些？"
        history = [{"role": "user", "content": "低空监管平台的里程碑有哪些？"},
                   {"role": "user", "content": "用中文回答。"}]
        with mock.patch("src.pipeline.get_llm_client", side_effect=AssertionError("额外调用模型")):
            result, _ = self.evidence(question, history=history, use_llm=False)
            self.assertEqual(result.filters["project_id"], [self.regulatory])
            with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})), \
                 mock.patch("src.config.get_config", return_value=replace(self.cfg, query_understanding=False)):
                search = json.loads(mcp_server._tool_cc_knowledge_search_impl(question, history=history))
        self.assertEqual(search["filters_applied"]["project_id"], [self.regulatory])
        self.assertEqual({item["source"] for item in search["matches"]}, {"report.md", "purchase.md", "plan.md"})

        for changed, issue in (
            ("换个话题，X2000 设备说明书讲了什么？", "project_reference"),
            ("低空监管平台里，这份文件是哪个版本？", "project_reference"),
            ("比较低空监管平台和低空预警平台", "project_reference_ambiguous"),
        ):
            with self.subTest(changed=changed), mock.patch("src.pipeline.get_retriever") as retrieve:
                result, meta = self.evidence(question, history=[*history, {"role": "user", "content": changed}],
                                             use_llm=False)
                self.assertFalse(result.sources)
                self.assertEqual(meta["scope_issue"], issue)
                retrieve.assert_not_called()
        result, _ = self.evidence("它的价格是多少？", history=history, use_llm=False)
        self.assertNotIn("project_id", result.filters)

    def test_bare_project_followup_resolves_before_single_query_understanding(self):
        question = "它的立项预算是多少万元？"
        history = [{"role": "user", "content": "低空监管平台的里程碑有哪些？"}]
        qu = QueryUnderstanding(question, ok=True, vector_query="立项预算",
                                filters={"source": "wrong.md", "domain": "archive"})
        with mock.patch("src.pipeline.get_llm_client"), \
             mock.patch("src.pipeline.understand_query", return_value=qu) as understand:
            result, _ = self.evidence(question, history=history)
        understand.assert_called_once()
        self.assertEqual(understand.call_args.args[0], "低空监管平台的立项预算是多少万元？")
        self.assertEqual(result.filters["project_id"], [self.regulatory])
        self.assertNotIn("source", result.filters)
        self.assertNotIn("domain", result.filters)

    def test_conversation_project_survives_compaction_and_rename_with_current_acl(self):
        from src.manage import update_metadata

        first = "低空监管平台有哪些验收资料？"
        cfg = replace(self.cfg, chat_recent_turns=1, chat_summary_trigger_tokens=1)
        state = {}

        def answer(question, history, session="session-a"):
            return pipeline.answer_question(question, history=history, session_id=session, conversation_state=state,
                                            config=cfg, use_llm=False, use_rerank=False,
                                            user_groups=["engineering"], username="alice")

        answer(first, [])
        self.assertEqual(state["project_reference"]["project_id"], self.regulatory)
        self.assertEqual(state["project_reference"]["turn"], 0)
        history = [{"role": "user", "content": first},
                   {"role": "user", "content": "请保持简洁。" * 10},
                   {"role": "user", "content": "可以按表格展示。"}]
        rename = projects.get_project(self.regulatory)
        projects.save_project(projects.ProjectFields("低空治理平台", rename["direction_id"], None, [], ""),
                              project_id=rename["id"], revision=rename["revision"])
        followup = "查这个项目的验收方案"
        result = answer(followup, history)
        self.assertGreater(state["covered"], 0)
        self.assertEqual(state["project_reference"]["name"], "低空治理平台")
        self.assertEqual({source["source"] for source in result.sources}, {"plan.md"})
        bare = answer("它的验收方案有哪些？", history)
        self.assertEqual(bare.filters["project_id"], [self.regulatory])
        self.assertEqual({source["source"] for source in bare.sources}, {"plan.md"})

        update_metadata("learning/general/plan.md", {"allowed_groups": [], "allowed_users": []})
        revoked = answer(followup, history)
        self.assertEqual(revoked.filters["project_id"], [self.regulatory])
        self.assertFalse(revoked.sources)
        with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})):
            search = json.loads(mcp_server._tool_cc_knowledge_search_impl(
                followup, history=[{"role": "user", "content": "查低空治理平台"}]))
        self.assertEqual(search["filters_applied"]["project_id"], [self.regulatory])
        self.assertFalse(search["matches"])
        new_session = answer(followup, [], session="session-b")
        self.assertEqual(new_session.evidence_meta["scope_issue"], "project_reference")

    def test_literal_model_values_and_content_mentions(self):
        self.assertEqual(extract_scope("这份文档有哪些项目"), {})
        self.assertEqual(extract_scope("哪些资料提到了低空监管平台项目？", {
            "project": "低空监管平台", "allowed_groups": "all",
        }), {})
        self.assertEqual(extract_scope("请找交付核对表", {
            "doc_type": "交付核对表", "department": "模型猜的部门",
        }), {"doc_type": "交付核对表"})
        for question, suggested in (
            ("查找正文提到归属研发部的文件", {"department": "研发部"}),
            ("找正文提到文档类型为验收报告的文件", {"doc_type": "验收报告"}),
            ("哪些文件引用了低空监管平台", {"project": "低空监管平台"}),
        ):
            with self.subTest(question=question):
                self.assertEqual(extract_scope(question, suggested), {})
        self.assertEqual(extract_scope("查正文提到研发部的文件，文档类型为验收报告"),
                         {"doc_type": "验收报告"})

    def test_negated_scope_prompts_and_multiple_values_fall_back(self):
        negated = {
            "列出不归属研发部的文件": "negated",
            "不要查低空监管平台项目的验收报告": "negated",
        }
        with mock.patch("src.pipeline.get_retriever") as retriever:
            for question, issue in negated.items():
                with self.subTest(question=question):
                    result, meta = self.evidence(question, use_llm=False)
                    self.assertEqual(meta["scope_issue"], issue)
                    self.assertTrue(meta["scope_notice"])
                    self.assertFalse(result.retrieved)
            retriever.assert_not_called()
        multiple = {
            "查「低空监管平台」项目或「低空预警平台」项目的验收报告",
            "查「低空监管平台」项目、「低空预警平台」项目的验收报告",
            "查「低空监管平台」项目，查「低空预警平台」项目的验收报告",
            "查低空监管平台或低空预警平台项目的验收报告",
            "查归属研发部和采购部的验收报告",
            "查低空监管平台项目的技术方案和验收报告",
        }
        for question in multiple:
            with self.subTest(question=question), mock.patch("src.pipeline.get_retriever") as retriever:
                retriever.return_value.retrieve.return_value = []
                result, meta = self.evidence(question, use_llm=False)
                self.assertEqual(meta["scope_fallback"]["issue"], "multiple")
                self.assertNotIn("scope_issue", meta)
                retriever.return_value.retrieve.assert_called_once()

    def test_invalid_model_fields_keep_valid_understanding(self):
        for raw_filters, time_range in (
            ({"source": {"name": "note.md"}}, {"from": "2026-02-30", "to": "2026-03-01"}),
            (["source"], {"from": "2026-03-01", "to": "2026-02-28"}),
        ):
            with self.subTest(time_range=time_range):
                llm = mock.Mock()
                llm.chat.return_value = (json.dumps({
                    "vector_query": "性能要求", "filters": raw_filters, "time_range": time_range,
                    "metadata_scope": {"project": "低空监管平台"},
                }), 0.0)
                qu = understand_query("低空监管平台的性能要求", llm=llm, config=self.cfg)
                self.assertTrue(qu.ok)
                self.assertEqual(qu.vector_query, "性能要求")
                self.assertEqual(qu.metadata_scope, {"project": "低空监管平台"})
                self.assertEqual(qu.filters, {})
                self.assertEqual(qu.time_range, {})
                llm.chat.assert_called_once()

    def test_query_understanding_routes_inventory_to_visible_catalog(self):
        self.ingest([self.write_note("公开的项目资料。", "project.md", folder="projects/general")],
                    default_groups=["all"])
        cases = (
            ("盘点一下手头的资料", {}, {"report.md", "plan.md", "purchase.md", "design.md",
                                            "warning.md", "project.md"}, {}),
            ("项目文件清单", {"inventory_domain": "项目"}, {"project.md"}, {"domain": "projects"}),
            ("看看项目底下有什么东西", {"inventory_domain": "项目"}, {"project.md"}, {"domain": "projects"}),
            ("盘点低空监管平台项目的文件", {}, {"report.md", "plan.md", "purchase.md", "design.md"},
             {"project_id": [self.regulatory]}),
        )
        for question, model_fields, names, filters in cases:
            with self.subTest(question=question), mock.patch("src.pipeline.get_llm_client") as client, \
                 mock.patch("src.pipeline.get_retriever", side_effect=AssertionError("目录盘点进入正文检索")):
                chat = client.return_value.chat
                chat.return_value = (json.dumps({"inventory_intent": True, **model_fields}), 0.0)
                result, meta = self.evidence(question)
                self.assertEqual(meta["route"], "catalog")
                self.assertEqual(meta["coverage"], "complete")
                self.assertEqual({row["source"] for row in result.sources}, names)
                for key, value in filters.items():
                    self.assertEqual(result.filters[key], value)
                chat.assert_called_once()

        with mock.patch.object(mcp_server, "_identity_from_ctx", return_value=(["engineering"], "alice", {})), \
             mock.patch("src.config.get_config", return_value=replace(self.cfg, query_understanding=True)), \
             mock.patch("src.pipeline.get_llm_client") as client:
            chat = client.return_value.chat
            chat.return_value = (json.dumps({"inventory_intent": True, "inventory_domain": "项目"}), 0.0)
            answer = json.loads(mcp_server._tool_cc_knowledge_qa_impl("项目文件清单"))
            self.assertEqual(answer["coverage_details"]["route"], "catalog")
            self.assertEqual({row["source"] for row in answer["sources"]}, {"project.md"})
            chat.assert_called_once()
            client.reset_mock()
            evidence = json.loads(mcp_server._tool_cc_knowledge_search_impl("项目文件夹里有哪些文档？"))
            self.assertEqual(evidence["coverage_details"]["route"], "catalog")
            client.assert_not_called()

    def test_inventory_falls_back_without_dropping_content_or_requested_scope(self):
        cases = (
            ("低空监管平台项目的里程碑有哪些", {}, True, None, "cross_document"),
            ("低空监管平台项目有哪些功能", {}, True, None, "cross_document"),
            ("天枢项目预算是多少", {}, False, None, "ordinary"),
            ("有哪些文件提到了低空监管平台项目", {}, True, None, "cross_document"),
            ("盘点资料并总结关键结论", {}, True, None, "cross_document"),
            ("盘点一下手头的资料", {"inventory_intent": "true"}, True, None, "cross_document"),
            ("盘点一下手头的资料", {"inventory_domain": "项目"}, True, None, "cross_document"),
            ("盘点未登记项目的全部资料", {}, True, None, "cross_document"),
        )
        for question, fields, enumeration, filters, route in cases:
            with self.subTest(question=question), mock.patch("src.pipeline.get_llm_client") as client, \
                 mock.patch("src.pipeline.get_retriever") as retriever:
                client.return_value.chat.return_value = (json.dumps({
                    "inventory_intent": True, "enumeration": enumeration, **fields,
                }), 0.0)
                retriever.return_value.retrieve.return_value = []
                _, meta = self.evidence(question, filters=filters)
                self.assertEqual(meta["route"], route)
                self.assertTrue(retriever.return_value.retrieve.called)

    def test_inventory_resolves_registered_domains_and_colloquial_project(self):
        # 2026-11-28 概念分离：知识板块只认「板块 / 知识板块 / 文件夹 / 目录」；
        # 「领域」专属业务领域（项目属性），不再作为知识板块的口头说法（见下一个用例）。
        cases = (
            ("把学习区的文件名给我排个清单", {"inventory_domain": "学习区"}, "domain", "learning"),
            ("工作板块的资料给我列个目录", {"inventory_domain": "work"}, "domain", "work"),
            ("项目文件清单", {}, "domain", "projects"),
            ("麻烦整理归档区的文件名单", {"filters": {"status": "archive"}}, "domain", "archive"),
            ("给我列一份低空监管平台项目下的文件清单",
             {"metadata_scope": {"project": "低空监管平台"}}, "project_id", [self.regulatory]),
        )
        for question, fields, key, expected in cases:
            with self.subTest(question=question), mock.patch("src.pipeline.get_llm_client") as client, \
                 mock.patch("src.pipeline.get_retriever", side_effect=AssertionError("目录盘点进入正文检索")):
                client.return_value.chat.return_value = (json.dumps({"inventory_intent": True, **fields}), 0.0)
                result, meta = self.evidence(question)
                self.assertEqual(meta["route"], "catalog")
                self.assertEqual(result.filters[key], expected)
                self.assertNotIn("private.md", {row["source"] for row in result.sources})

    def test_inventory_bare_domain_name_by_display_label(self):
        """2026-12-14：板块以业务化显示名（项目资料/学习资料）露出后，「知识库里有哪些项目资料？」
        这类以名字收尾的盘点问法应直接走目录通道，而不是因缺少「板块/文件」后缀落进逐条提取通道
        （实测 63 秒只出 3 条记录且伴随双警告；目录通道 0.1 秒给全量清单、coverage=complete）。
        """
        from src.query_scope import inventory_domain_scope, inventory_needs_content
        # 解析层：句首或盘点引导词紧邻的裸板块名充当范围；嵌在项目名里（星云项目资料）不当板块；
        # 正文线索问句（提到了…）被 needs_content 否决；模型提示必须能解析确认，不能凭空供应。
        self.assertEqual(inventory_domain_scope("知识库里有哪些项目资料？", ""), ("projects", ""))
        self.assertEqual(inventory_domain_scope("项目资料有哪些？", ""), ("projects", ""))
        self.assertEqual(inventory_domain_scope("盘点一下项目资料", ""), ("projects", ""))
        self.assertEqual(inventory_domain_scope("知识库里有哪些项目资料？", "项目资料"), ("projects", ""))
        self.assertEqual(inventory_domain_scope("知识库里有哪些项目资料？", "项目"),
                         (None, "inventory_domain_hint"))
        self.assertEqual(inventory_domain_scope("星云项目资料有哪些？", ""), (None, ""))
        self.assertTrue(inventory_needs_content("项目资料里提到了哪些风险？"))
        self.ingest([self.write_note("公开的项目资料。", "project.md", folder="projects/general")],
                    default_groups=["all"])
        with mock.patch("src.pipeline.get_llm_client", side_effect=AssertionError("目录盘点应跳过模型")), \
             mock.patch("src.pipeline.get_retriever", side_effect=AssertionError("盘点应走目录通道")):
            result, meta = self.evidence("知识库里有哪些项目资料？")
            _, listed = self.evidence("请列出知识库里的所有项目资料")
            _, conflict = self.evidence("项目资料有哪些？", filters={"domain": "learning"})
        self.assertEqual(meta["route"], "catalog")
        self.assertEqual(meta["coverage"], "complete")
        self.assertEqual(result.filters["domain"], "projects")
        self.assertEqual({row["source"] for row in result.sources}, {"project.md"})
        self.assertEqual(listed["route"], "catalog")
        self.assertEqual(conflict["scope_issue"], "inventory_domain_conflict")

    def test_inventory_domain_words_are_not_business_domain_words(self):
        """2026-11-28 概念分离：说「领域」的问句不属于知识板块范围解析。

        病灶：「低空经济领域的资料」被当成未登记的知识板块名，报 inventory_domain_unresolved；
        实际「低空经济」是业务领域（项目属性）。分离后这类问句不触发板块范围错误，
        交给 Query 理解按 business_direction 处理。
        """
        from src.query_scope import domain_folder_scope, inventory_domain_scope
        for question in ("低空经济领域的资料有哪些", "云端业务领域的项目有哪些",
                         "业务领域有哪些项目", "主业务领域是云端业务的项目有哪些",
                         "工作领域的资料有哪些", "学习领域里有哪些文件"):
            with self.subTest(question=question):
                self.assertIsNone(domain_folder_scope(question))  # 不按知识板块解析
                self.assertNotEqual(inventory_domain_scope(question, None)[1], "inventory_domain_unresolved")

    def test_inventory_clarifies_explicit_domain_constraints(self):
        # 规则不变，说法改为「板块」：未登记 / 排除 / 多值 / 冲突 都要给出明确提示而不是静默放宽
        cases = (
            ("整理市场板块文件清单", {"inventory_domain": "市场"}, None, "inventory_domain_unresolved"),
            ("火星板块的文件清单", {}, None, "inventory_domain_unresolved"),
            ("高级项目板块的文件清单", {"inventory_domain": "项目"}, None, "inventory_domain_unresolved"),
            ("列出火星文件夹的文档", {}, None, "inventory_domain_unresolved"),
            ("盘点除项目板块以外的已入库资料", {}, None, "inventory_domain_negated"),
            ("列出项目板块之外的所有文档", {"inventory_domain": "项目"}, None, "inventory_domain_negated"),
            ("分别给出项目板块和工作板块的文件清单", {"inventory_domain": "项目"}, None,
             "inventory_domain_multiple"),
            ("工作和学习的文件清单", {}, None, "inventory_domain_multiple"),
            ("项目文件清单", {"inventory_domain": "项目"}, {"domain": "learning"}, "inventory_domain_conflict"),
        )
        for question, fields, filters, issue in cases:
            with self.subTest(question=question), mock.patch("src.pipeline.get_llm_client") as client, \
                 mock.patch("src.pipeline.get_retriever", side_effect=AssertionError("不明确的范围进入正文检索")):
                client.return_value.chat.return_value = (json.dumps({"inventory_intent": True, **fields}), 0.0)
                result, meta = self.evidence(question, filters=filters)
                self.assertEqual(meta["scope_issue"], issue)
                self.assertEqual(meta["scope_notice"], result.answer)
                self.assertEqual(result.sources, [])

    def test_date_survives_retry_with_project_type_and_permissions(self):
        question = "查低空监管平台项目的验收报告，找 2020 年修改的性能要求"
        dates = {"from": "2020-01-01", "to": "2020-12-31"}
        qu = QueryUnderstanding(original=question, vector_query="性能要求", ok=True,
                                metadata_scope={"doc_type": "验收报告"},
                                time_range=dates, filters={"source": "missing.md"})
        with mock.patch("src.pipeline.understand_query", return_value=qu), \
             mock.patch("src.pipeline.get_llm_client"), \
             mock.patch("src.pipeline.get_retriever") as get_retriever:
            retrieve = get_retriever.return_value.retrieve
            retrieve.return_value = []
            result, _ = self.evidence(question)
        # 两级放宽（R6-M09）：一级去 LLM filters 保留口头范围（既有规则）；
        # 仍 0 召回且项目在库中确有关联文档时，二级去范围键重试。
        # 日期与权限身份在全部重试中始终保留。
        calls = [call.kwargs["filters"] for call in retrieve.call_args_list]
        self.assertEqual(len(calls), 3)
        first, level_one, level_two = calls
        self.assertEqual(first, {**level_one, "source": "missing.md"})
        # 一级：保留日期 + 项目 + 类型 + 权限
        self.assertEqual(level_one["updated_at"], dates)
        self.assertEqual(level_one["project_id"], [self.regulatory])
        self.assertEqual(level_one["doc_type"], "验收报告")
        self.assertEqual(level_one["__viewer__"]["username"], "alice")
        # 二级：范围键（project_id/doc_type）被剥离，日期与权限保留
        self.assertNotIn("project_id", level_two)
        self.assertNotIn("doc_type", level_two)
        self.assertEqual(level_two["updated_at"], dates)
        self.assertEqual(level_two["__viewer__"]["username"], "alice")
        self.assertEqual(result.filters["updated_at"], dates)
