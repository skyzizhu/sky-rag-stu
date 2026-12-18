"""In-process MCP SDK requests, isolated auth, Streamlit and knowledge data."""
import asyncio
import json
import os
import platform
import sys
from types import SimpleNamespace
from unittest import mock

from mcp import types
from src import auth_db, mcp_capabilities as caps, mcp_server as ms
from tests._helpers import IngestHarness, TempAuthDB, isolate_app_settings


async def inline(fn, *args):
    return fn(*args)


def run(coro):
    # No TCP socketpair on Windows. The SDK dispatches our async tools inline.
    with mock.patch.object(ms.anyio.to_thread, "run_sync", inline):
        return drive(coro)


def drive(coro):
    try:
        coro.send(None)
    except StopIteration as end:
        return end.value
    finally:
        coro.close()
    raise AssertionError("Unexpected I/O")


def _in_process_client(app):
    """Windows asyncio normally needs a loopback socketpair, forbidden by tests._safety.
    Wake the in-process ASGI event loop with a thread event. No socket I/O.
    """
    from starlette.testclient import TestClient
    if sys.platform != "win32":
        return TestClient(app)

    import selectors
    import threading

    class MemorySelector(selectors.BaseSelector):
        def __init__(self):
            self.ready = threading.Event()

        def register(self, *args, **kwargs):
            raise RuntimeError("In-process tests do not support socket I/O")

        def unregister(self, *args):
            raise KeyError

        def get_map(self):
            return {}

        def select(self, timeout=None):
            self.ready.wait(timeout)
            self.ready.clear()
            return []

    class MemoryLoop(asyncio.SelectorEventLoop):
        def __init__(self):
            super().__init__(selector=MemorySelector())

        def _make_self_pipe(self):
            pass

        def _close_self_pipe(self):
            pass

        def _write_to_self(self):
            if self._selector is not None:
                self._selector.ready.set()

    return TestClient(app, backend_options={"loop_factory": MemoryLoop})


class PolicyTests(TempAuthDB):
    def test_first_save_on_older_db_preserves_policy_and_employee(self):
        employee = self.make_employee()
        caps.set_limits(["cc_knowledge_search"], "full")
        with auth_db._connect() as conn:
            conn.execute("DROP TABLE mcp_preferences")
        caps.save("alice", "custom", ["cc_knowledge_search"])
        self.assertEqual(caps.read("alice").selection(), {"cc_knowledge_search"})
        self.assertEqual(caps.read().allowed, {"cc_knowledge_search"})
        self.assertEqual(auth_db.get_user("alice")["id"], employee["id"])
        auth_db.init_db()
        self.assertEqual(caps.read("alice").preset, "custom")

    def test_parallel_writes_reset_and_inheritance_are_per_employee(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        self.make_employee("alice")
        self.make_employee("bob")
        self.make_employee("carol")
        caps.save("carol", "knowledge")
        gate = Barrier(2, timeout=12)

        def exercise(username, tool):
            for i in range(12):
                gate.wait()
                caps.save(username, "custom", [tool])
                self.assertEqual(caps.read(username).selection(), {tool})
                if i % 2 == 0:
                    caps.save(username, "inherit")
                    self.assertEqual(caps.read(username).preset, "inherit")
                self.assertEqual(caps.read("carol").preset, "knowledge")
                self.assertEqual(caps.read(), caps.Policy())

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(exercise, "alice", "cc_knowledge_status")
            second = pool.submit(exercise, "bob", "cc_get_document")
            first.result()
            second.result()
        caps.save("alice", "inherit")
        caps.set_limits(sorted(caps.ALL), "full")
        self.assertEqual(caps.read("alice").selection(), caps.ALL)
        self.assertEqual(caps.read("bob").selection(), {"cc_get_document"})
        self.assertEqual(caps.read("carol").selection(), caps.ALL - caps.DOCUMENTS)

    def test_snapshot_cannot_be_reused_after_account_or_policy_change(self):
        self.make_employee("alice")
        bob = self.make_employee("bob")
        before = caps.read("alice")
        with self.assertRaises(caps.StaleSettings):
            caps.save("bob", "full", expected=before)
        self.assertEqual(caps.read("bob").preset, "inherit")
        caps.save("alice", "knowledge")
        with self.assertRaises(caps.StaleSettings):
            caps.save("alice", "full", expected=before)
        self.assertEqual(caps.read("alice").preset, "knowledge")
        auth_db.update_user(bob["id"], status="disabled")
        with self.assertRaises(PermissionError):
            caps.save("bob", "full")
        with self.assertRaises(ValueError):
            caps.save(None, "full")

    def test_invalid_headers_and_middleware_cleanup(self):
        alice = self.make_employee()
        token = auth_db.create_token(alice["id"])
        groups_before, user_before = ms._request_groups.get(), ms._request_user.get()

        async def endpoint(scope, receive, send):
            self.assertEqual(ms._current_username(), "alice")
            self.assertEqual(scope["user"].access_token.subject, str(alice["id"]))
            self.assertFalse(scope["user"].access_token.token)
            raise RuntimeError("test disconnect")

        middleware = ms._TokenAuthMiddleware(endpoint)

        def dispatch(*tokens):
            headers = [(b"authorization", ("Bearer " + t).encode()) for t in tokens]
            scope = {"type": "http", "method": "GET", "headers": headers}
            send = mock.AsyncMock()
            run(middleware(scope, mock.AsyncMock(), send))
            return send.await_args_list[0].args[0]["status"]

        self.assertEqual(dispatch(token, token), 401)
        self.assertEqual(dispatch(), 401)
        with self.assertRaisesRegex(RuntimeError, "test disconnect"):
            dispatch(token)
        self.assertIs(ms._request_user.get(), user_before)
        self.assertIs(ms._request_groups.get(), groups_before)

    def test_employee_credentials_cannot_change_admin_policy(self):
        from src import admin_app
        alice = self.make_employee()
        token = auth_db.create_token(alice["id"])
        caps.save("alice", "full")
        with _in_process_client(admin_app.app) as client:
            client.cookies.set("front_auth", auth_db.make_session_cookie("alice"))
            client.headers.update({"Authorization": "Bearer " + token})
            self.assertEqual(client.get("/api/mcp-policy").status_code, 401)
            response = client.post("/api/mcp-policy", json={"default": "full", "allowed": []})
            self.assertEqual(response.status_code, 401)
        self.assertEqual(caps.read(), caps.Policy())
        self.assertEqual(caps.read("alice").preset, "full")

    def test_http_sessions_follow_individual_settings(self):
        from itertools import count

        a, b = self.make_employee("alice"), self.make_employee("bob")
        first, second = [auth_db.create_token(a["id"]) for _ in range(2)]
        other = auth_db.create_token(b["id"])
        caps.save("alice", "full")
        caps.save("bob", "custom", ["cc_knowledge_status"])
        ids = count(1)
        version = "2025-06-18"

        def rpc(token, session, method, params=None):
            headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}
            if session:
                headers.update({"Mcp-Session-Id": session, "MCP-Protocol-Version": version})
            body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            if not method.startswith("notifications/"):
                body["id"] = next(ids)
            return client.post("/mcp", json=body, headers=headers)

        def start(token):
            response = rpc(token, None, "initialize", {
                "protocolVersion": version, "clientInfo": {"name": "test", "version": "1.0"}, "capabilities": {}})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(result(response)["serverInfo"]["name"], "cc-rag-mcp")
            sid = response.headers["mcp-session-id"]
            self.assertEqual(rpc(token, sid, "notifications/initialized").status_code, 202)
            return sid

        def result(response):
            self.assertEqual(response.status_code, 200)
            data = next(line[5:] for line in response.text.splitlines() if line.startswith("data:"))
            return json.loads(data)["result"]

        def names(token, sid):
            return {t["name"] for t in result(rpc(token, sid, "tools/list"))["tools"]}

        with (mock.patch.object(ms.mcp, "_session_manager", None),
              _in_process_client(ms._TokenAuthMiddleware(ms.mcp.streamable_http_app())) as client):
            left, right = start(first), start(other)
            self.assertEqual(names(first, left), set(ms.REGISTERED_TOOLS))
            self.assertEqual(names(other, right), {"cc_knowledge_status"})
            self.assertEqual(rpc(other, left, "tools/list").status_code, 404)
            self.assertEqual(rpc(first, right, "tools/list").status_code, 404)
            denied = client.delete("/mcp", headers={"Authorization": "Bearer " + other, "Mcp-Session-Id": left,
                                                    "MCP-Protocol-Version": version})
            self.assertEqual(denied.status_code, 404)
            caps.save("alice", "custom", [])
            self.assertEqual(names(second, left), set())
            self.assertEqual(names(first, left), set())
            self.assertTrue(result(rpc(first, left, "tools/call",
                                       {"name": "cc_knowledge_status", "arguments": {}}))["isError"])
            self.assertEqual(names(other, right), {"cc_knowledge_status"})
            auth_db.revoke_token(first[:16])
            self.assertEqual(rpc(first, left, "tools/list").status_code, 401)
            self.assertEqual(names(second, left), set())
            self.assertEqual(names(other, right), {"cc_knowledge_status"})

    def test_overlapping_calls_keep_their_own_tool_sets(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, local

        gate = Barrier(2, timeout=12)
        request = local()
        alice = self.make_employee()
        bob = self.make_employee("bob")
        first, second = [auth_db.create_token(alice["id"]) for _ in range(2)]
        other = auth_db.create_token(bob["id"])
        caps.save("alice", "custom", ["cc_knowledge_status"])
        caps.save("bob", "custom", ["cc_list_documents"])

        async def observe(server, name, arguments):
            gate.wait()
            current = caps.active_tools.get()
            catalog = caps.catalog_allowed()
            gate.wait()
            return current, catalog

        def exercise(tokens, own, blocked):
            for token in tokens:
                headers = {"authorization": "Bearer " + token}
                request.ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers=headers)))
                self.assertEqual({t.name for t in drive(ms.mcp.list_tools())}, {own})
                with self.assertRaises(PermissionError):
                    drive(ms.mcp.call_tool(blocked, {}))
                self.assertEqual(drive(ms.mcp.call_tool(own, {})), ({own}, own == "cc_list_documents"))
                self.assertIsNone(caps.active_tools.get())

        with (mock.patch.object(ms.anyio.to_thread, "run_sync", inline),
              mock.patch.object(ms.mcp, "get_context", new=lambda: request.ctx),
              mock.patch.object(ms.FastMCP, "call_tool", new=observe),
              ThreadPoolExecutor(max_workers=2) as pool):
            left = pool.submit(exercise, [first, second], "cc_knowledge_status", "cc_list_documents")
            right = pool.submit(exercise, [other, other], "cc_list_documents", "cc_knowledge_status")
            left.result()
            right.result()

    def test_direct_call_discards_results_after_access_changes(self):
        user = self.make_employee()
        caps.save("alice", "full")
        token = auth_db.create_token(user["id"])
        request = SimpleNamespace(headers={"authorization": "Bearer " + token})
        ctx = SimpleNamespace(request_context=SimpleNamespace(request=request))

        async def change(server, name, arguments):
            if action == "scope":
                with auth_db.document_acl_write():
                    pass
            elif action == "policy":
                caps.save("alice", "knowledge")
            else:
                auth_db.revoke_token(token[:16])
            return "must not be returned"

        with (mock.patch.object(ms.mcp, "get_context", return_value=ctx),
              mock.patch.object(ms.FastMCP, "call_tool", new=change)):
            for action in ("scope", "policy", "revoked"):
                caps.save("alice", "full")
                with self.subTest(action), self.assertRaises(PermissionError):
                    run(ms.mcp.call_tool("cc_get_document", {}))
                self.assertIsNone(caps.active_tools.get())
            with mock.patch.object(auth_db, "retrieval_acl_revision", return_value=None):
                request.headers["authorization"] = "Bearer " + auth_db.create_token(user["id"])
                with self.assertRaisesRegex(PermissionError, "暂不可核验"):
                    run(ms.mcp.call_tool("cc_get_document", {}))

    def test_only_the_changed_account_receives_tool_notifications(self):
        self.make_employee()
        self.make_employee("bob")
        watchers = []
        for name in ("alice", "bob"):
            watcher = ms._Subscription()
            session = mock.Mock(send_tool_list_changed=mock.AsyncMock())
            watcher.snapshot = (session, name, caps.read(name).effective(ms.MCP_MODE))
            watchers.append(watcher)
        caps.save("alice", "full")
        for watcher in watchers:
            run(watcher.check())
        watchers[0].snapshot[0].send_tool_list_changed.assert_awaited_once()
        watchers[1].snapshot[0].send_tool_list_changed.assert_not_awaited()

    def test_ceiling_modes_and_validation(self):
        self.make_employee()
        self.assertEqual(caps.read("alice").effective("answer"),
                         {"cc_knowledge_qa", "cc_knowledge_digest", "cc_knowledge_status"})
        caps.save("alice", "full")
        caps.set_limits(["cc_knowledge_search", "cc_get_document"], "knowledge")
        self.assertEqual(caps.read("alice").effective("answer"), {"cc_get_document"})
        self.assertEqual(caps.read().effective("query"), {"cc_knowledge_search"})
        with self.assertRaises(ValueError):
            caps.save("alice", "custom", ["cc_list_documents"])
        with self.assertRaises(ValueError):
            caps.set_limits(["unknown"], "full")
        with self.assertRaises(PermissionError):
            caps.read("missing")
        caps.save("alice", "custom", [])
        self.assertFalse(caps.read("alice").selection())
        caps.save("alice", "inherit")
        self.assertEqual(caps.read("alice").selection(), {"cc_knowledge_search"})

    def test_admin_settings_use_authenticated_routes(self):
        from src import admin_app
        from starlette.requests import Request
        routes = [r for r in admin_app.app.routes if r.path == "/api/mcp-policy"]
        self.assertEqual(len(routes), 2)
        for route in routes:
            self.assertIn(admin_app.require_admin_api, [d.call for d in route.dependant.dependencies])
        request = Request({"type": "http", "headers": []})
        with self.assertRaises(admin_app.HTTPException):
            admin_app.require_admin_api(request)
        admin = {"username": "manager"}
        body = admin_app.MCPPolicyBody(default="full", allowed=["cc_list_documents"])
        admin_app.api_set_mcp_policy(body, request, admin)
        self.assertEqual(admin_app.api_mcp_policy(admin)["allowed"], ["cc_list_documents"])
        self.assertEqual(caps.read().selection(), {"cc_list_documents"})

    def test_admin_preview_and_concurrent_edits(self):
        from src import admin_app
        from starlette.requests import Request

        admin = {"username": "manager"}
        request = Request({"type": "http", "headers": []})
        self.make_employee()
        caps.save("alice", "full")
        for mode in ("query", "answer", "invalid"):
            with mock.patch.dict(os.environ, MCP_MODE=mode):
                data = admin_app.api_mcp_policy(admin)
                expected_mode = "answer" if mode == "answer" else "query"
                self.assertEqual(data["mode"], expected_mode)
                for preset in caps.PRESETS:
                    self.assertEqual(set(data["presets"][preset]),
                                     caps.Policy(default=preset).effective(expected_mode))
        snapshot = {"default": data["default"], "allowed": data["allowed"]}
        body = admin_app.MCPPolicyBody(default="full", allowed=["cc_knowledge_status"], expected=snapshot)
        admin_app.api_set_mcp_policy(body, request, admin)
        self.assertEqual(caps.read("alice").preset, "full")
        self.assertEqual(caps.read("alice").selection(), {"cc_knowledge_status"})
        stale = admin_app.MCPPolicyBody(default="knowledge", allowed=[], expected=snapshot)
        with self.assertRaises(admin_app.HTTPException) as caught:
            admin_app.api_set_mcp_policy(stale, request, admin)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caps.read().selection(), {"cc_knowledge_status"})

    def test_token_scoped_list_and_calls_ignore_previous_session_identity(self):
        alice = self.make_employee()
        bob = self.make_employee("bob")
        token = auth_db.create_token(alice["id"])
        other = auth_db.create_token(bob["id"])
        caps.save("alice", "full")
        low = ms.mcp._mcp_server
        self.assertTrue(low.create_initialization_options().capabilities.tools.listChanged)
        watcher = ms._Subscription()
        rc = SimpleNamespace(request=SimpleNamespace(headers={"authorization": "Bearer "+token}),
                             session=mock.Mock(send_tool_list_changed=mock.AsyncMock()), lifespan_context=watcher)
        def names():
            request = types.ListToolsRequest(method="tools/list")
            listed = run(low.request_handlers[type(request)](request)).root
            return {t.name for t in listed.tools}

        def invoke(name):
            request = types.CallToolRequest(method="tools/call", params=types.CallToolRequestParams(
                name=name, arguments={}))
            return run(low.request_handlers[type(request)](request)).root

        with mock.patch.object(ms.mcp, "get_context", return_value=SimpleNamespace(request_context=rc)):
            self.assertEqual(names(), set(ms.REGISTERED_TOOLS))
            rc.request.headers["authorization"] = "Bearer "+other
            self.assertTrue(invoke("cc_list_documents").isError)
            self.assertEqual(names(), set(ms.REGISTERED_TOOLS)-caps.DOCUMENTS)
            caps.save("bob", "full")
            run(watcher.check())
            rc.session.send_tool_list_changed.assert_awaited_once()
            self.assertIn("cc_get_document", names())
            caps.save("bob", "custom", [])
            self.assertTrue(invoke("cc_knowledge_status").isError)
            self.assertTrue(invoke("cc_get_document").isError)
            self.assertEqual(names(), set())
            self.assertIsNone(caps.active_tools.get())
            rc.request.headers.clear()
            with self.assertRaises(PermissionError):
                names()


class IntegrationTests(IngestHarness):
    def setUp(self):
        super().setUp()
        self.use_fakes()
        self.addCleanup(self.store.client.close)
        self.addCleanup(isolate_app_settings("zh-CN"))
        auth_db.create_user("tester", "test-123")

    def test_answer_and_digest_withhold_unsupported_claims(self):
        from src.pipeline import QAResult
        result = QAResult("test", "不应展示的断言", [], "", [], filters={})
        for topic in (None, "test"):
            key = "answer" if topic is None else "digest"
            result.sources = []
            result.evidence_meta = {"coverage": "complete", "answer_status": "answered"}
            reply = ms._answer_payload(result, topic=topic)
            self.assertTrue(reply["refused"])
            self.assertNotIn("不应展示", reply[key])
            result.sources = [{"source": "sample.md", "text": "仅作线索"}]
            for meta in ({"answer_status": "insufficient_evidence"}, {"scope_issue": "conflict"},
                         {"generation_status": "invalidated"}, {"coverage": "not_found"}):
                result.evidence_meta = meta
                reply = ms._answer_payload(result, topic=topic)
                self.assertTrue(reply["refused"])
                self.assertNotIn("不应展示", reply[key])
                self.assertFalse(reply["evidence_policy"]["can_claim_complete"])
            for meta in ({"scope_fallback": {"issue": "multiple"}}, {"comparison": {"missing": ["A"]}},
                         {"coverage": "partial"}):
                result.evidence_meta = {"coverage": "complete", **meta}
                reply = ms._answer_payload(result, topic=topic)
                self.assertEqual(reply["answer_status"], "partial")
                self.assertFalse(reply["evidence_policy"]["can_claim_complete"])
                self.assertTrue(reply["evidence_policy"]["notices"])

    def test_catalog_guard_leaves_web_access_and_citations(self):
        from src import pipeline
        from src.ftp_import import Site, browse, download
        from tests.test_ftp_import import Server
        site = Site("cc-ftp", "server.invalid", root="/docs")
        client = Server()
        files, origins = download(client, site, "/项目", [browse(client, site, "/项目")["方案.md"]])
        path = self.knowledge / "learning/general/note.md"
        path.write_bytes(files[0][1])
        def publish(origin):
            return self.ingest([path], skip_unchanged=True, ftp_origins={str(path.resolve()): origin})
        self.assertEqual(publish(origins[0]).ok_files, 1)
        changed = dict(origins[0], server="second")
        self.assertEqual(publish(changed).ok_files, 1)
        for bad in ({}, dict(changed, path="/../bad"), dict(changed, bytes=1), dict(changed, server="")):
            self.assertTrue(publish(bad).failed_files)
        token = caps.active_tools.set(caps.ALL - caps.DOCUMENTS)
        try:
            with self.assertRaises(PermissionError):
                ms._tool_cc_knowledge_search_impl("列出所有文件")
            with mock.patch("src.config.get_config", return_value=self.cfg):
                hits = json.loads(ms._tool_cc_knowledge_search_impl("验收方案"))["matches"]
            self.assertEqual(hits[0]["ftp_origin"], changed)
        finally:
            caps.active_tools.reset(token)
        self.assertEqual(pipeline._catalog_evidence("列出所有文件", {}, self.cfg)[1]["matched_documents"], 1)

    def test_status_uses_same_policy_and_rejects_stale_calls(self):
        user = auth_db.get_user("tester")
        bearer = auth_db.create_token(user["id"])
        request = SimpleNamespace(headers={"authorization": "Bearer "+bearer})
        ctx = SimpleNamespace(request_context=SimpleNamespace(request=request))
        with mock.patch.object(ms.mcp, "get_context", return_value=ctx), \
                mock.patch("src.embedding.get_embedding_client") as emb:
            emb.return_value.model_available.return_value = True
            out = run(ms.mcp.call_tool("cc_knowledge_status", {}))
            status = json.loads(out[0][0].text)
            self.assertEqual(set(status["tools"]), caps.read("tester").effective(ms.MCP_MODE))
            self.assertIsNone(caps.active_tools.get())
            caps.set_limits([], "full")
            with self.assertRaises(PermissionError):
                run(ms.mcp.call_tool("cc_knowledge_status", {}))
            self.assertEqual(run(ms.mcp.list_tools()), [])

    def _settings_app(self):
        if sys.platform == "win32":
            self.enterContext(mock.patch.object(platform, "system", return_value="Windows"))
            self.enterContext(mock.patch.object(platform, "machine", return_value="AMD64"))
            loop = mock.MagicMock(spec=asyncio.AbstractEventLoop)
            loop.is_closed.return_value = loop.is_running.return_value = False
            self.enterContext(mock.patch.object(asyncio, "new_event_loop", return_value=loop))
        from streamlit.testing.v1 import AppTest
        self.enterContext(mock.patch.dict(os.environ, MCP_MODE="query"))
        return AppTest.from_string(
            'import streamlit as st\nfrom src.mcp_settings import render\n'
            'render(st, st.session_state.get("employee", "tester"))', default_timeout=30)

    def test_switch_user_and_stale_browser_form(self):
        auth_db.create_user("second", "test-456")
        caps.save("second", "custom", ["cc_knowledge_status"])
        app = self._settings_app().run()
        app.radio[0].set_value("full").run()
        app.session_state["employee"] = "second"
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertFalse(app.error)
        self.assertEqual(app.radio[0].value, "custom")
        self.assertEqual([t.label.split()[-1] for t in app.toggle if t.value], ["cc_knowledge_status"])
        self.assertEqual(caps.read("tester").preset, "inherit")
        self.assertEqual(caps.read("second").selection(), {"cc_knowledge_status"})
        app.radio[0].set_value("knowledge").run()
        app.button[0].click().run()
        self.assertEqual(caps.read("second").preset, "knowledge")
        app.session_state["employee"] = "tester"
        app.run()
        self.assertEqual(app.radio[0].value, "inherit")
        app.radio[0].set_value("full").run()
        caps.save("tester", "custom", [])
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.warning)
        self.assertEqual(caps.read("tester").selection(), set())
        self.assertEqual(caps.read("second").preset, "knowledge")

    def test_default_follows_admin_and_preserves_explicit_choice(self):
        app = self._settings_app().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.radio[0].value, "inherit")
        self.assertEqual(app.radio[0].options[0], "跟随管理员 (仅知识检索)")
        self.assertEqual(sum(t.value for t in app.toggle), 2)
        caps.set_limits(caps.TOOLS, "full")
        app.run()
        self.assertEqual(app.radio[0].value, "inherit")
        self.assertEqual(app.radio[0].options[0], "跟随管理员 (完整检索)")
        self.assertEqual(sum(t.value for t in app.toggle), 4)
        app.radio[0].set_value("knowledge").run()
        app.button[0].click().run()
        self.assertEqual(self._settings_app().run().radio[0].value, "knowledge")
        caps.set_limits(["cc_list_documents"], "full")
        app.run()
        self.assertTrue(app.warning)
        self.assertEqual(sum(t.value for t in app.toggle), 0)
        app.radio[0].set_value("inherit").run()
        app.button[0].click().run()
        self.assertEqual(caps.read("tester").preset, "inherit")
        self.assertEqual(caps.read("tester").effective("query"), {"cc_list_documents"})

    def test_settings(self):
        # Simulate Streamlit hot reload before either of the other services restarts.
        with auth_db._connect() as conn:
            conn.execute("DROP TABLE mcp_preferences")
            conn.execute("DROP TABLE mcp_policy")
        app = self._settings_app().run()
        self.assertFalse(app.exception)
        self.assertFalse(app.error)
        self.assertEqual(sum(t.value for t in app.toggle), 2)
        app.radio[0].set_value("full").run()
        app.button[0].click().run()
        self.assertEqual(caps.read("tester").preset, "full")
        app.radio[0].set_value("custom").run()
        next(t for t in app.toggle if "cc_get_document" in t.label).set_value(False).run()
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertEqual(caps.read("tester").selection(), caps.ALL-{"cc_get_document"})
        caps.set_limits(["cc_knowledge_status"], "knowledge")
        app.run()
        self.assertEqual(sum(t.disabled for t in app.toggle), 3)
        app.radio[0].set_value("inherit").run()
        app.button[0].click().run()
        self.assertEqual(caps.read("tester").preset, "inherit")
