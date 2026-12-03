"""Integration tests for persistence, cancellation and provider protocol boundaries."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
import sys
import httpx
from fastapi.testclient import TestClient
from app.main import create_app
from app.contracts import Settings, RunInput, ToolDraftInput, ConnectionProfile
from app.infrastructure.storage import Storage
from app.modules.providers.client import Provider
from app.modules.runs.service import RunManager
from app.modules.skills.service import SkillRegistry
from app.modules.tools.service import ToolRegistry

ROOT = Path(__file__).resolve().parents[2]


class HttpTests(unittest.TestCase):
    """Verify private HTTP access and recovery across backend restarts."""

    def test_auth_settings_and_recovery(self) -> None:
        """Reject unauthenticated requests and preserve stopped partial messages."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            app = create_app(directory, "test-token", ROOT, sys.executable)
            with TestClient(app) as client:
                self.assertEqual(client.get("/health").status_code, 401)
                client.headers["Authorization"] = "Bearer test-token"
                settings = client.get("/settings").json()
                settings["persona"]["assistant_name"] = "测试助手"
                self.assertEqual(client.put("/settings", json=settings).status_code, 200)
                conversation = client.post("/conversations", json={"title": "新对话"}).json()
                missing = client.post("/runs", json={"conversation_id": conversation["id"], "text": "你好"})
                self.assertEqual(missing.status_code, 400)
                self.assertNotIn("api_key", client.get("/settings").text)
            storage = Storage(directory)
            task = storage.create_run(conversation["id"], "你好", {})
            storage.update_run(task["id"], "running", "部分输出", "推理摘要")
            storage.db.close()
            app = create_app(directory, "next-token", ROOT, sys.executable)
            with TestClient(app) as client:
                client.headers["Authorization"] = "Bearer next-token"
                self.assertEqual(client.get("/settings").json()["persona"]["assistant_name"], "测试助手")
                answer = client.get(f"/conversations/{conversation['id']}/messages").json()["items"][-1]
                self.assertEqual((answer["content"], answer["status"]), ("部分输出", "interrupted"))

    def test_cursor_history(self) -> None:
        """Keep recent and older pages stable when new tail messages arrive."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            storage = Storage(directory)
            conversation = storage.create_conversation("分页")
            other = storage.create_conversation("其他")
            for index in range(13):
                task = storage.create_run(conversation["id"], f"问题{index}", {})
                storage.update_run(task["id"], "completed", f"回答{index}", "")
            # Identical timestamps must not affect insertion-order cursor boundaries.
            storage.db.execute("UPDATE messages SET created_at='2026-01-01'")
            storage.db.commit()
            original = storage.messages(conversation["id"])
            storage.db.close()
            with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                url = f"/conversations/{conversation['id']}/messages"
                latest = client.get(url).json()
                self.assertEqual([item["id"] for item in latest["items"]], [item["id"] for item in original[-10:]])
                self.assertTrue(latest["has_more"])
                writer = Storage(directory)
                writer.create_run(conversation["id"], "新增尾部", {})
                self.assertEqual(len(writer.messages(conversation["id"])), 28)
                writer.db.close()
                middle = client.get(url, params={"before": latest["next_cursor"]}).json()
                first = client.get(url, params={"before": middle["next_cursor"]}).json()
                self.assertEqual([item["id"] for page in [first, middle, latest] for item in page["items"]], [item["id"] for item in original])
                self.assertFalse(first["has_more"])
                self.assertIsNone(first["next_cursor"])
                self.assertEqual(client.get(url, params={"before": "missing"}).status_code, 400)
                self.assertEqual(client.get(f"/conversations/{other['id']}/messages", params={"before": latest["next_cursor"]}).status_code, 400)
                self.assertEqual(client.get(url, params={"limit": 0}).status_code, 422)
                self.assertEqual(client.get(url, params={"limit": 101}).status_code, 422)
                self.assertEqual(client.get("/conversations/missing/messages").status_code, 404)
                self.assertEqual(client.get(f"/conversations/{other['id']}/messages").json(), {"items": [], "next_cursor": None, "has_more": False})

    def test_search_archived_history_and_load_both_directions(self) -> None:
        """Find literal matches and read an isolated conversation window in order."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            storage = Storage(directory)
            conversation = storage.create_conversation("归档 预算100%")
            other = storage.create_conversation("其他")
            for index in range(22):
                task = storage.create_run(conversation["id"], f"预算100% 第 {index} 条", {})
                storage.update_run(task["id"], "completed", f"预算100% 回答{index}", "仅推理可见")
            storage.create_run(other["id"], "预算100% 其他聊天", {})
            storage.set_conversation_archived(conversation["id"], True)
            original = [item["id"] for item in storage.messages(conversation["id"])]
            storage.db.close()
            with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                params = {"conversation_id": conversation["id"], "query": "预算100%"}
                self.assertEqual(client.get("/chat-search", params=params).status_code, 401)
                client.headers["Authorization"] = "Bearer token"
                search = client.get("/chat-search", params=params).json()
                tail = client.get("/chat-search", params={**params, "before": search["next_cursor"]}).json()
                items = search["items"] + tail["items"]
                self.assertEqual(len({item["message_id"] for item in items}), 22)
                self.assertTrue(all(item["role"] == "assistant" and item["created_at"] for item in items))
                questions = client.get("/chat-search", params={**params, "answers": False, "questions": True}).json()
                self.assertTrue(all(item["role"] == "user" and item["conversation_id"] == conversation["id"] for item in questions["items"]))
                both = client.get("/chat-search", params={**params, "questions": True}).json()["items"]
                self.assertEqual({item["role"] for item in both}, {"user", "assistant"})
                self.assertFalse(client.get("/chat-search", params={**params, "query": "仅推理可见"}).json()["items"])
                root = f"/conversations/{conversation['id']}"
                center = client.get(root + "/message-window", params={"anchor": original[20]}).json()
                self.assertEqual([item["id"] for item in center["items"]], original[10:31])
                older = client.get(root + "/messages", params={"before": center["next_cursor"]}).json()
                self.assertEqual([item["id"] for item in older["items"]], original[:10])
                newer = client.get(root + "/message-window", params={"anchor": center["newer_cursor"], "after": True}).json()
                self.assertEqual([item["id"] for item in newer["items"]], original[31:41])
                latest = client.get(root + "/messages").json()
                self.assertEqual([item["id"] for item in latest["items"]], original[-10:])
                self.assertTrue(center["conversation"]["archived_at"])
                self.assertEqual(client.get(f"/conversations/{other['id']}/message-window", params={"anchor": original[20]}).status_code, 404)

    def test_profiles_and_ephemeral_probe(self) -> None:
        """Separate profile persistence, activation, credentials and unsaved tests."""
        observed: list[tuple[str, str]] = []

        async def probe(provider: Provider) -> dict:
            """Capture the exact draft endpoint and key used for the test."""
            observed.append((provider.connection.model, provider.api_key))
            return {"message": "ok"}

        async def fake_stream(_provider, _messages, _tools):
            """Answer without reaching a real provider."""
            yield {"choices": [{"delta": {"content": "OK"}, "finish_reason": "stop"}]}

        with tempfile.TemporaryDirectory() as temporary:
            with TestClient(create_app(Path(temporary), "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                first = {"id": "default", "name": "主连接", "base_url": "https://one.invalid/v1", "model": "first", "timeout": 120}
                second = {**first, "id": "second", "name": "备用连接", "model": "second", "base_url": "https://two.invalid/v1"}
                for profile, key in ((first, "first-key"), (second, "second-key")):
                    result = client.put(f"/connections/{profile['id']}", json={"connection": profile, "api_key": key, "encrypted_api_key": f"cipher-{profile['id']}"})
                    self.assertEqual(result.status_code, 200)
                saved = client.get("/settings").json()
                self.assertEqual(saved["active_connection_id"], "default")
                self.assertEqual(len(saved["connections"]), 2)
                with patch.object(Provider, "test", probe):
                    draft = {**second, "id": "unsaved", "model": "draft"}
                    self.assertEqual(client.post("/connections/test", json={"connection": draft, "api_key": "transient"}).status_code, 200)
                    self.assertEqual(client.post("/connections/test", json={"connection": second}).status_code, 200)
                    self.assertEqual(client.post("/connections/test", json={"connection": draft}).status_code, 400)
                self.assertEqual(observed, [("draft", "transient"), ("second", "second-key")])
                self.assertEqual(client.get("/settings").json(), saved)
                self.assertNotIn("unsaved", client.get("/session/credentials").json())
                self.assertEqual(client.post("/connections/second/activate").status_code, 200)
                self.assertEqual(client.delete("/connections/second").status_code, 400)
                globals_payload = {"persona": saved["persona"], "normalize_input": False, "tools_enabled": False}
                updated = client.put("/settings", json=globals_payload).json()
                self.assertEqual(updated["active_connection_id"], "second")
                self.assertEqual(updated["connections"], saved["connections"])
                invalid = client.put("/connections/default", json={"connection": {**first, "model": "invalid-change"}, "api_key": "unpaired"})
                self.assertEqual(invalid.status_code, 422)
                self.assertEqual(client.get("/settings").json()["connections"][0]["model"], "first")
                conversation = client.post("/conversations", json={"title": "Uses the removed profile"}).json()
                identity = conversation["id"]
                selection = client.put(f"/conversations/{identity}/model", json={
                    "connection_id": "default", "model": "old-override", "model_mode": "responses",
                })
                self.assertEqual(selection.status_code, 200)
                self.assertEqual(client.delete("/connections/default").status_code, 200)
                self.assertNotIn("default", client.get("/session/credentials").json())
                self.assertFalse(client.get("/session/credentials/default/status").json()["has_key"])
                restored = next(item for item in client.get("/conversations").json() if item["id"] == identity)
                self.assertEqual([restored["connection_id"], restored["model"], restored["model_mode"]], ["", "", ""])
                with patch.object(Provider, "stream", fake_stream):
                    turn = client.post("/chat/submit", json={"conversation_id": identity, "text": "Continue the conversation"})
                    self.assertEqual(turn.status_code, 200, turn.text)
                    self.assertEqual(turn.json()["run"]["model"], "second")

    def test_legacy_settings_migration(self) -> None:
        """Migrate the old singleton config once and preserve global preferences."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            storage = Storage(directory)
            storage.save_document("settings", {"connection": {"base_url": "https://legacy.invalid/v1", "model": "legacy", "timeout": 60}, "persona": {"assistant_name": "原助手"}, "normalize_input": False})
            storage.db.close()
            for _ in range(2):
                with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                    client.headers["Authorization"] = "Bearer token"
                    settings = client.get("/settings").json()
                    self.assertEqual(settings["active_connection_id"], "default")
                    self.assertEqual(settings["connections"][0]["model"], "legacy")
                    self.assertEqual(len(settings["connections"]), 1)
                    self.assertEqual(settings["persona"]["assistant_name"], "原助手")
                    self.assertFalse(settings["normalize_input"])

    def test_conversation_override_and_cascade_delete(self) -> None:
        """Persist model overrides without changing global settings and delete all history."""
        observed: list[tuple[str, str]] = []

        async def stream(provider: Provider, _messages: list[dict], _tools: list[dict]):
            """Capture the conversation-specific provider and complete immediately."""
            observed.append((provider.connection.model, provider.api_key))
            yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                profile = {"id": "second", "name": "另一连接", "base_url": "https://second.invalid/v1", "model": "default-model", "timeout": 60}
                client.put("/connections/second", json={"connection": profile, "api_key": "second-key", "encrypted_api_key": "cipher"})
                conversation = client.post("/conversations", json={"title": "删除测试"}).json()
                path = f"/conversations/{conversation['id']}"
                self.assertEqual(client.put(path + "/model", json={"connection_id": "second", "model": "override-model"}).status_code, 200)
                with patch.object(Provider, "stream", stream):
                    task = client.post("/runs", json={"conversation_id": conversation["id"], "text": "验证模型"}).json()
                    self.assertEqual(task["model"], "override-model")
                    self.assertIn('"completed"', client.get(f"/runs/{task['id']}/events").text)
                self.assertEqual(observed, [("override-model", "second-key")] * 5)
                self.assertEqual(client.get("/settings").json()["active_connection_id"], "default")
                self.assertEqual(client.delete(path).status_code, 200)
                self.assertEqual(client.get(path + "/messages").status_code, 404)
                self.assertEqual(client.get(f"/runs/{task['id']}/events").status_code, 404)
                self.assertEqual(client.delete(path).status_code, 404)
            storage = Storage(directory)
            for table in ("conversations", "messages", "runs", "task_notifications"):
                self.assertEqual(storage.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.assertEqual(storage.db.execute("PRAGMA user_version").fetchone()[0], 20)
            storage.db.close()

    def test_completion_inbox(self) -> None:
        """Persist exactly one reminder per success and cascade read reminders on deletion."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            storage = Storage(directory)
            conversation = storage.create_conversation("提醒测试")
            success = storage.create_run(conversation["id"], "成功", {})
            storage.update_run(success["id"], "completed", "结果", "")
            storage.update_run(success["id"], "completed", "结果", "")
            for status in ("cancelled", "failed", "interrupted"):
                task = storage.create_run(conversation["id"], status, {})
                storage.update_run(task["id"], status, "部分", "")
            storage.db.close()
            with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                inbox = client.get("/notifications").json()
                self.assertEqual(inbox["unread_count"], 1)
                self.assertEqual(len(inbox["items"]), 1)
                self.assertEqual(inbox["items"][0]["conversation_id"], conversation["id"])
                self.assertFalse(inbox["items"][0]["is_read"])
                self.assertEqual(client.post(f"/notifications/{success['id']}/read").status_code, 200)
                self.assertEqual(client.post("/notifications/missing/read").status_code, 404)
            with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                self.assertTrue(client.get("/notifications").json()["items"][0]["is_read"])
                self.assertEqual(client.get("/notifications").json()["unread_count"], 0)
                self.assertEqual(client.post("/notifications/read-all").status_code, 200)
                client.delete(f"/conversations/{conversation['id']}")
                self.assertEqual(client.get("/notifications").json(), {"items": [], "unread_count": 0})

    def test_conversation_rename(self) -> None:
        """Validate names and preserve messages, ordering, model choices and reminder links."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            storage = Storage(directory)
            conversation = storage.create_conversation("原名称")
            storage.set_conversation_model(conversation["id"], "default", "saved-model")
            task = storage.create_run(conversation["id"], "已有消息", {})
            storage.update_run(task["id"], "completed", "已有回答", "思考")
            original = storage.conversation(conversation["id"])
            messages = storage.messages(conversation["id"])
            storage.db.close()
            with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                url = f"/conversations/{conversation['id']}/title"
                for title in ("", "   ", "a" * 101):
                    self.assertEqual(client.put(url, json={"title": title}).status_code, 422)
                renamed = client.put(url, json={"title": "  自定义名称  "}).json()
                self.assertEqual(renamed, {**original, "title": "自定义名称"})
                self.assertEqual(client.get(f"/conversations/{conversation['id']}/messages").json()["items"], messages)
                self.assertEqual(client.get("/notifications").json()["items"][0]["title"], "自定义名称")
                self.assertEqual(client.put("/conversations/missing/title", json={"title": "名称"}).status_code, 404)
            with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                self.assertEqual(client.get("/conversations").json()[0]["title"], "自定义名称")

    def test_running_conversation_deletion_stops_generation(self) -> None:
        """Cancel upstream generation before acknowledging complete conversation deletion."""
        async def stream(_provider: Provider, _messages: list[dict], _tools: list[dict]):
            """Hold an active provider request until cancellation."""
            yield {"choices": [{"delta": {"content": "部分"}}]}
            await asyncio.sleep(60)

        with tempfile.TemporaryDirectory() as temporary:
            with TestClient(create_app(Path(temporary), "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                profile = {"id": "default", "name": "默认", "model": "test"}
                client.put("/connections/default", json={"connection": profile, "api_key": "key", "encrypted_api_key": "cipher"})
                conversation = client.post("/conversations", json={}).json()
                with patch.object(Provider, "stream", stream):
                    task = client.post("/runs", json={"conversation_id": conversation["id"], "text": "等待"}).json()
                    self.assertEqual(client.put(f"/conversations/{conversation['id']}/title", json={"title": "运行中"}).status_code, 409)
                    self.assertEqual(client.delete(f"/conversations/{conversation['id']}").status_code, 200)
                    self.assertEqual(client.post(f"/runs/{task['id']}/cancel").status_code, 404)
                    self.assertEqual(client.get('/conversations').json(), [])


class TaskTests(unittest.IsolatedAsyncioTestCase):
    """Exercise model streaming and cancellation without paid external calls."""

    async def asyncSetUp(self) -> None:
        """Prepare isolated module services for each integration test."""
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.storage = Storage(self.directory)
        self.tools = ToolRegistry(self.directory / "tools", ROOT / "tools/runner.py", sys.executable)
        self.skills = SkillRegistry([ROOT / "skills"], self.storage)
        self.manager = RunManager(self.storage, self.tools, self.skills)
        self.conversation = self.storage.create_conversation("新对话")
        self.settings = Settings()
        self.settings.connection.model = "test-model"

    async def asyncTearDown(self) -> None:
        """Close pending tasks and all temporary persistence."""
        await self.manager.close()
        self.storage.db.close()
        self.temporary.cleanup()

    async def test_cancel_partial_output(self) -> None:
        """Stop the upstream generator and retain reasoning and partial text."""
        started, closed = asyncio.Event(), asyncio.Event()

        async def fake_stream(_provider, _messages, _tools):
            """Emit one chunk and block until cancellation closes the generator."""
            try:
                yield {"choices": [{"delta": {"content": "你好", "reasoning_content": "摘要"}}]}
                started.set()
                await asyncio.sleep(60)
            finally:
                closed.set()

        with patch.object(Provider, "stream", fake_stream):
            task = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="测试"), self.settings, "secret")
            await asyncio.wait_for(started.wait(), timeout=2)
            result = await self.manager.cancel(task["id"])
            self.assertEqual(result["status"], "cancelled")
            self.assertTrue(closed.is_set())
            answer = self.storage.messages(self.conversation["id"])[-1]
            self.assertEqual((answer["content"], answer["reasoning"]), ("你好", "摘要"))

    async def test_tool_loop_and_completion(self) -> None:
        """Reassemble fragmented tool arguments and feed results into the next turn."""
        self.settings.tools_enabled = True
        count = 0

        async def fake_stream(_provider, messages, _tools):
            """Request one builtin tool and then finish the answer."""
            nonlocal count
            count += 1
            if count == 1:
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "current_time", "arguments": "{"}}]}}]}
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]}, "finish_reason": "tool_calls"}]}
            else:
                self.assertEqual(messages[-1]["role"], "tool")
                self.assertIn("utc", messages[-1]["content"])
                yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", fake_stream):
            task = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="现在几点"), self.settings, "secret")
            events = [event async for event in self.manager.events(task["id"])]
            self.assertIn('"completed"', events[-1])
            self.assertEqual(self.storage.messages(self.conversation["id"])[-1]["content"], "完成")

    async def test_candidate_requires_activation(self) -> None:
        """Candidates cannot execute until explicitly trusted and enabled."""
        self.tools.save_candidate(ToolDraftInput(name="echo_message", description="echo", code='def main(params):\n    return {"message": "中文"}\n'))
        with self.assertRaises(ValueError):
            await self.tools.execute("echo_message", {})
        self.tools.set_enabled("echo_message", True)
        result = json.loads(await self.tools.execute("echo_message", {}))
        self.assertEqual(result["message"], "中文")

    async def test_cancel_tool_process(self) -> None:
        """Cancel a running Python tool and wait until its process is reaped."""
        self.tools.save_candidate(ToolDraftInput(name="slow_tool", description="wait", code='import time\ndef main(params):\n    time.sleep(60)\n    return {}\n'))
        self.tools.set_enabled("slow_tool", True)
        task = asyncio.create_task(self.tools.execute("slow_tool", {}))
        await asyncio.sleep(0.3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)

    async def test_truncated_stream_is_failed(self) -> None:
        """Preserve partial output but reject a missing model finish marker."""
        async def fake_stream(_provider, _messages, _tools):
            """Simulate a network stream ending without finish_reason."""
            yield {"choices": [{"delta": {"content": "未完成"}}]}

        with patch.object(Provider, "stream", fake_stream):
            task = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="测试中断"), self.settings, "secret")
            events = [event async for event in self.manager.events(task["id"])]
            self.assertIn('"failed"', events[-1])
            answer = self.storage.messages(self.conversation["id"])[-1]
            self.assertEqual(answer["content"], "未完成")
            self.assertEqual(answer["status"], "failed")

    async def test_reasoning_model_test_parameter(self) -> None:
        """Retry the connectivity probe only when max_tokens is explicitly rejected."""
        requests: list[dict] = []

        async def handle(request: httpx.Request) -> httpx.Response:
            """Simulate a provider requiring max_completion_tokens."""
            payload = json.loads(request.content)
            requests.append(payload)
            if "max_tokens" in payload:
                return httpx.Response(400, json={"error": {"param": "max_tokens"}})
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

        def client(_provider: Provider) -> httpx.AsyncClient:
            """Inject a deterministic HTTP transport without real credentials."""
            return httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="https://mock.invalid/v1/")

        with patch.object(Provider, "client", client):
            await Provider(self.settings.connection, "secret").test()
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[-1]["max_completion_tokens"], 8)

    async def test_running_profile_snapshot(self) -> None:
        """Editing and switching saved connections cannot mutate an in-flight provider."""
        started, finish = asyncio.Event(), asyncio.Event()
        observed: list[tuple[str, str]] = []

        async def fake_stream(provider: Provider, _messages: list[dict], _tools: list[dict]):
            """Observe provider state on both sides of a settings change."""
            observed.append((provider.connection.model, provider.api_key))
            started.set()
            await finish.wait()
            observed.append((provider.connection.model, provider.api_key))
            yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", fake_stream):
            task = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="连接快照"), self.settings, "first-key")
            await started.wait()
            self.settings.connection.model = "edited"
            self.settings.connections.append(ConnectionProfile(id="other", name="其他连接", model="other"))
            self.settings.active_connection_id = "other"
            finish.set()
            await self.manager.runs[task["id"]].task
            self.assertEqual(observed, [("test-model", "first-key")] * 4)
            self.assertEqual(task["connection_id"], "default")
            snapshot = json.loads(self.storage.db.execute("SELECT snapshot FROM runs WHERE id=?", (task["id"],)).fetchone()[0])
            self.assertEqual(snapshot["settings"]["connections"][0]["model"], "test-model")

    async def test_model_catalog_grouping(self) -> None:
        """Group unqualified model name prefixes and deduplicate IDs."""
        async def handle(_request: httpx.Request) -> httpx.Response:
            """Return mixed provider metadata representative of compatible gateways."""
            return httpx.Response(200, json={"data": [{"id": "deepseek-chat", "owned_by": "owner"}, {"id": "deepseek-chat", "owned_by": "duplicate"}, {"id": "vendor/deepseek-r1"}, {"id": "plain"}, {"id": ""}, {"id": 42}]})

        def client(_provider: Provider) -> httpx.AsyncClient:
            """Keep catalog discovery independent from external network access."""
            return httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="https://mock.invalid/v1/")

        with patch.object(Provider, "client", client):
            groups = await Provider(self.settings.connection, "key").models()
        self.assertEqual({group.label: [model.id for model in group.models] for group in groups}, {"deepseek": ["deepseek-chat", "vendor/deepseek-r1"], "plain": ["plain"]})

    async def test_explicit_tools_are_references_not_forced_calls(self) -> None:
        """Validate explicit references while retaining autonomous access to other tools."""
        value = RunInput(conversation_id=self.conversation["id"], text="按需处理", tool_names=["current_time"])
        with self.assertRaises(ValueError):
            self.manager.create(value, self.settings, "key")
        self.settings.tools_enabled = True

        async def stream(_provider: Provider, messages: list[dict], schemas: list[dict]):
            """Complete directly even though the user selected a tool."""
            self.assertIn("current_time", messages[0]["content"])
            self.assertIn("save_tool_candidate", {schema["function"]["name"] for schema in schemas})
            yield {"choices": [{"delta": {"content": "无需工具"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream), patch.object(self.tools, "execute", new_callable=AsyncMock) as execute:
            task = self.manager.create(value, self.settings, "key")
            await self.manager.runs[task["id"]].task
            execute.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
