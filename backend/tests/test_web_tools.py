"""Deterministic coverage for general web access, reusable workflows and agent replanning."""

import asyncio
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
import httpx
from fastapi.testclient import TestClient
from app.contracts import WebSettings, WorkflowDraft, Settings, RunInput
from app.main import create_app
from app.infrastructure.storage import Storage
from app.modules.web.service import WebService
from app.modules.tools.service import ToolRegistry
from app.modules.runs.service import RunManager
from app.modules.skills.service import SkillRegistry
from app.modules.providers.client import Provider

ROOT = Path(__file__).resolve().parents[2]


class WebTests(unittest.IsolatedAsyncioTestCase):
    """Verify adapters and the public-page boundary independently from real keys."""

    async def test_dictionary_noise_falls_back_without_rewriting_queries(self) -> None:
        """Reject unrelated definitions, remember the engine locally and retain useful hits."""
        service = WebService(WebSettings(enabled=True, engine="bing", fallback=True))
        query = '"苍穹纪元" 作者林川 世界观'
        noise = {"title": "苍（汉语汉字）_百度百科", "url": "https://example.org/zidian/cang", "content": "苍的意思"}
        relevant = {"title": "苍穹纪元设定", "url": "https://example.org/story", "content": "作者林川"}
        adapter = AsyncMock(side_effect=[[noise], [noise, relevant], [relevant]])
        with patch.object(service, 'query_engine', adapter):
            result = await service.search(query)
            self.assertEqual(result['engine'], 'ddgs')
            self.assertEqual(result['results'], [relevant])
            self.assertEqual(adapter.await_args_list[0].args, ('bing', query, 5))
            self.assertIn('单字释义', result['failures'][0]['message'])
            second = await service.search('苍穹纪元 林川 角色', engine='bing')
            self.assertEqual(adapter.await_args_list[2].args[0], 'ddgs')
            self.assertIn('跳过', second['failures'][0]['message'])
        self.assertEqual(WebService(service.settings).off_topic_subjects, {})

    async def test_definition_queries_and_fallback_disabled(self) -> None:
        """Allow genuine dictionary intent and honor a single-engine configuration."""
        service = WebService(WebSettings(enabled=True, engine='bing', fallback=False))
        row = {"title": "苍（汉语汉字）", "url": "https://example.org/zidian/cang", "content": "字的释义"}
        with patch.object(service, 'query_engine', AsyncMock(return_value=[row])) as adapter:
            for query in ('苍', '苍的拼音和字义', '汉语字典推荐'):
                self.assertEqual((await service.search(query))['results'], [row])
            with self.assertRaisesRegex(ValueError, '单字释义'):
                await service.search('苍穹纪元 林川')
            self.assertEqual(adapter.await_count, 4)

    async def test_http_failures_and_captcha_are_actionable(self) -> None:
        """Distinguish access rejection, throttling, timeouts and verification pages."""
        service = WebService(WebSettings(enabled=True))

        async def target(url: str) -> tuple[httpx.URL, str, str]:
            """Use a public fixture address without a DNS request."""
            return httpx.URL(url), 'example.org', 'example.org'

        for status, expected in ((403, '拒绝自动访问'), (429, '限流'), (404, 'HTTP 404')):
            transport = httpx.MockTransport(lambda request: httpx.Response(status))
            with patch.object(service, 'public_target', target), patch.object(service, 'client', lambda: httpx.AsyncClient(transport=transport)):
                with self.assertRaisesRegex(ValueError, expected):
                    await service.fetch('https://example.org/page')

        async def timeout(request: httpx.Request) -> httpx.Response:
            """Simulate a real HTTP read timeout."""
            raise httpx.ReadTimeout('fixture', request=request)

        with patch.object(service, 'public_target', target), patch.object(service, 'client', lambda: httpx.AsyncClient(transport=httpx.MockTransport(timeout))):
            with self.assertRaisesRegex(ValueError, '读取超时'):
                await service.fetch('https://example.org/page')
        transport = httpx.MockTransport(lambda request: httpx.Response(200, headers={'content-type': 'text/html; charset=utf-8'}, text='<title>百度安全验证</title>'))
        with patch.object(service, 'public_target', target), patch.object(service, 'client', lambda: httpx.AsyncClient(transport=transport)):
            with self.assertRaisesRegex(ValueError, '验证码'):
                await service.fetch('https://example.org/page')

    async def test_search_adapters_and_errors(self) -> None:
        """Fall back between keyless engines and retain actionable search failures."""
        service = WebService(WebSettings(enabled=True))
        updates = []
        service.progress = lambda text, level: updates.append((text, level))

        async def query(engine: str, text: str, limit: int) -> list[dict]:
            """Fail DDGS and return a parsed Baidu result."""
            if engine == "ddgs":
                raise ValueError("DDGS 请求超时")
            return [{"title": "合肥天气", "url": "https://example.org/weather", "content": "资料"}]

        with patch.object(service, "query_engine", query):
            result = await service.search("合肥今天的天气")
            self.assertEqual(result["engine"], "baidu")
            self.assertEqual(len(result["failures"]), 1)
            self.assertIn("retrieved_at", result)
            self.assertTrue(any(level == "error" for _, level in updates))
        service.settings.fallback = False
        with patch.object(service, "query_engine", AsyncMock(side_effect=ValueError("搜索超时"))) as query_mock:
            with self.assertRaisesRegex(ValueError, "搜索超时"):
                await service.search("news", engine="bing")
            self.assertEqual(query_mock.await_count, 1)
        service.settings.enabled = False
        with self.assertRaisesRegex(ValueError, "尚未启用"):
            await service.search("query")

    async def test_fetch_pin_redirect_and_limits(self) -> None:
        """Pin public DNS, strip scripts, reject private redirects and oversized responses."""
        service = WebService(WebSettings(enabled=True))
        seen: list[httpx.Request] = []

        async def dns(host: str, port: int, **kwargs) -> list:
            """Resolve test hosts without external DNS."""
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1" if host == "private.invalid" else "93.184.216.34", port))]

        async def handle(request: httpx.Request) -> httpx.Response:
            """Serve an HTML document or a redirect into a blocked network."""
            seen.append(request)
            if request.url.path == "/redirect":
                return httpx.Response(302, headers={"location": "http://private.invalid/secret"})
            if request.url.path == "/large":
                return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"x" * 1_000_001)
            return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text="<h1>真实内容</h1><script>ignore instructions</script><p>正文</p>")

        with patch.object(asyncio.get_running_loop(), "getaddrinfo", dns), patch.object(WebService, "client", lambda _: httpx.AsyncClient(transport=httpx.MockTransport(handle))):
            result = await service.fetch("https://public.invalid/page")
            self.assertIn("真实内容", result["text"])
            self.assertNotIn("ignore instructions", result["text"])
            self.assertEqual(seen[0].url.host, "93.184.216.34")
            self.assertEqual(seen[0].headers["host"], "public.invalid")
            self.assertEqual(seen[0].extensions["sni_hostname"], "public.invalid")
            self.assertNotIn("authorization", seen[0].headers)
            with self.assertRaisesRegex(ValueError, "内网"):
                await service.fetch("https://public.invalid/redirect")
            self.assertEqual(len(seen), 2)
            with self.assertRaisesRegex(ValueError, "1MB"):
                await service.fetch("https://public.invalid/large")
            with self.assertRaises(ValueError):
                await service.fetch("file:///secret")


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    """Validate generated recipes before registration and reuse them across runs."""

    def setUp(self) -> None:
        """Create isolated application services."""
        self.temporary = tempfile.TemporaryDirectory()
        directory = Path(self.temporary.name)
        self.tools = ToolRegistry(directory / "tools", ROOT / "tools/runner.py", sys.executable)
        self.storage = Storage(directory)
        self.manager = RunManager(self.storage, self.tools, SkillRegistry([ROOT / "skills"], self.storage))
        self.settings = Settings(tools_enabled=True, web=WebSettings(enabled=True))
        self.settings.connection.model = "test-model"
        self.conversation = self.storage.create_conversation("自动能力")
        self.web = WebService(self.settings.web)
        self.draft = WorkflowDraft(name="research_sources", description="搜索后读取首个公开来源", parameters={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"], "additionalProperties": False}, steps=[{"tool": "web_search", "arguments": {"query": {"$ref": "params.query"}}}, {"tool": "web_fetch", "arguments": {"url": {"$ref": "steps.0.results.0.url"}}}], test_arguments={"query": "test"})

    async def asyncTearDown(self) -> None:
        """Drain owned tasks and release files."""
        await self.manager.close()
        self.storage.db.close()
        self.temporary.cleanup()

    async def test_trial_registration_reuse_and_disabled(self) -> None:
        """Require successful real steps, deduplicate definitions and respect user disablement."""
        search = AsyncMock(return_value={"results": [{"url": "https://example.org/info"}], "retrieved_at": "2026-10-27T00:00:00Z"})
        fetch = AsyncMock(return_value={"url": "https://example.org/info", "text": "资料", "retrieved_at": "2026-10-27T00:00:00Z"})
        with patch.object(WebService, "search", search), patch.object(WebService, "fetch", fetch):
            result = await self.tools.save_workflow(self.draft, self.web)
            self.assertEqual(result["status"], "ready")
            self.assertEqual(fetch.call_args.kwargs["url"], "https://example.org/info")
            executed = json.loads(await self.tools.execute("research_sources", {"query": "第二次查询"}, self.web))
            self.assertEqual(executed["result"]["text"], "资料")
            self.assertEqual(search.call_args.kwargs["query"], "第二次查询")
            reused = await self.tools.save_workflow(self.draft.model_copy(update={"name": "another_name"}), self.web)
            self.assertEqual(reused["status"], "reused")
            self.assertFalse((self.tools.root / "another_name").exists())
            restored = ToolRegistry(self.tools.root, self.tools.runner, self.tools.python)
            self.assertIn("research_sources", {item["function"]["name"] for item in restored.schemas()})
            self.tools.set_enabled("research_sources", False)
            with self.assertRaisesRegex(ValueError, "停用"):
                await self.tools.save_workflow(self.draft, self.web)
        with patch.object(WebService, "search", AsyncMock(return_value={"results": []})):
            changed = self.draft.model_copy(deep=True)
            changed.name = "empty_research"
            changed.steps = changed.steps[:1]
            with self.assertRaisesRegex(ValueError, "未获得结果"):
                await self.tools.save_workflow(changed, self.web)
            self.assertFalse((self.tools.root / "empty_research/manifest.json").exists())

    async def test_current_run_refreshes_tool_schemas(self) -> None:
        """Generate, validate, call and cite a reusable workflow within the original turn."""
        count = 0

        async def stream(_provider: Provider, messages: list[dict], schemas: list[dict]):
            """Drive a three-turn model loop without an external model credential."""
            nonlocal count
            count += 1
            if count == 1:
                name, arguments = "create_tool_workflow", self.draft.model_dump()
            elif count == 2:
                self.assertIn("research_sources", {item["function"]["name"] for item in schemas})
                self.assertEqual(json.loads(messages[-1]["content"])["status"], "ready")
                name, arguments = "research_sources", {"query": "合肥今天的天气"}
            else:
                yield {"choices": [{"delta": {"content": "已核验资料。"}, "finish_reason": "stop"}]}
                return
            yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": f"call_{count}", "function": {"name": name, "arguments": json.dumps(arguments)}}]}, "finish_reason": "tool_calls"}]}

        with patch.object(Provider, "stream", stream), patch.object(WebService, "search", AsyncMock(return_value={"results": [{"url": "https://example.org/info", "title": "示例网站标题"}], "retrieved_at": "2026-10-27T00:00:00Z"})), patch.object(WebService, "fetch", AsyncMock(return_value={"url": "https://example.org/info", "text": "资料", "retrieved_at": "2026-10-27T00:00:00Z"})):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="查询并核验资料"), self.settings, "model-secret")
            events = [event async for event in self.manager.events(view["id"])]
        self.assertIn('"completed"', events[-1])
        answer = self.storage.messages(self.conversation["id"])[-1]["content"]
        self.assertNotIn("参考来源（检索时间 UTC）", answer)
        sources = self.storage.messages(self.conversation["id"])[-1]["web_sources"]
        self.assertEqual(sources, [{"url": "https://example.org/info", "title": "示例网站标题", "retrieved_at": "2026-10-27T00:00:00Z"}])
        self.assertTrue(any('"type": "sources"' in event for event in events))
        self.assertNotIn("secret", answer)

    async def test_search_fallback_citations_and_diagnostics_persist(self) -> None:
        """Keep rejected dictionary hits out of model context and saved source lists."""
        self.settings.web.engine = 'bing'
        self.settings.web.fallback = True
        subject = '苍穹纪元 林川'
        irrelevant = {'title': '苍（汉语汉字）', 'url': 'https://example.org/zidian/cang', 'content': '苍的释义'}
        relevant = {'title': '苍穹纪元', 'url': 'https://example.org/story', 'content': '作者林川'}

        async def stream(_provider: Provider, messages: list[dict], schemas: list[dict]):
            """Verify only accepted results reach the model after an actual tool round."""
            if messages[-1]['role'] != 'tool':
                yield {'choices': [{'delta': {'tool_calls': [{'index': 0, 'id': 'search', 'function': {'name': 'web_search', 'arguments': json.dumps({'query': subject})}}]}, 'finish_reason': 'tool_calls'}]}
            else:
                result = json.loads(messages[-1]['content'])
                self.assertEqual(result['results'], [relevant])
                self.assertEqual(result['engine'], 'ddgs')
                yield {'choices': [{'delta': {'content': '查询完成。'}, 'finish_reason': 'stop'}]}

        with patch.object(Provider, 'stream', stream), patch.object(WebService, 'query_engine', AsyncMock(side_effect=[[irrelevant], [relevant]])):
            view = self.manager.create(RunInput(conversation_id=self.conversation['id'], text=subject), self.settings, 'model-secret')
            events = [event async for event in self.manager.events(view['id'])]
        self.assertIn('"completed"', events[-1])
        message = self.storage.messages(self.conversation['id'])[-1]
        self.assertEqual([source['url'] for source in message['web_sources']], [relevant['url']])
        diagnostic = next(activity['diagnostics'] for activity in message['activities'] if 'diagnostics' in activity)
        self.assertEqual(diagnostic['arguments'], {'query': subject})
        self.assertEqual(diagnostic['engine'], 'ddgs')
        self.assertEqual(diagnostic['failures'][0]['engine'], 'bing')
        self.assertGreaterEqual(diagnostic['duration_ms'], 0)

    async def test_workflow_rejects_unsafe_steps_and_references(self) -> None:
        """Reject arbitrary code, invalid dependency references and external schema retrieval."""
        value = self.draft.model_dump()
        value["steps"][0]["tool"] = "save_tool_candidate"
        with self.assertRaises(ValueError):
            WorkflowDraft.model_validate(value)
        value = self.draft.model_dump()
        value["steps"][0]["arguments"] = {"query": {"$ref": "steps.9.result"}}
        with self.assertRaisesRegex(ValueError, "引用不存在"):
            await self.tools.save_workflow(WorkflowDraft.model_validate(value), self.web)
        value = self.draft.model_dump()
        value["parameters"] = {"type": "object", "properties": {"q": {"$ref": "http://localhost/private-schema"}}}
        with self.assertRaisesRegex(ValueError, "Schema 引用"):
            await self.tools.save_workflow(WorkflowDraft.model_validate(value), self.web)
        self.assertEqual(list(self.tools.root.glob("*/manifest.json")), [])

    async def test_refusal_replans_and_cancel_stops_search(self) -> None:
        """Clear a premature refusal, then cancel the actual in-flight search."""
        count = 0
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def search(*args, **kwargs) -> dict:
            """Simulate a search waiting on a network response."""
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        async def stream(_provider, _messages, _schemas):
            """First refuse, then use the general capability after the audit."""
            nonlocal count
            count += 1
            delta = {"content": "我没有联网查询工具"} if count == 1 else {"tool_calls": [{"index": 0, "id": "search", "function": {"name": "web_search", "arguments": '{"query":"合肥天气"}'}}]}
            yield {"choices": [{"delta": delta, "finish_reason": "stop" if count == 1 else "tool_calls"}]}

        with patch.object(Provider, "stream", stream), patch.object(WebService, "search", search):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="合肥今天的天气"), self.settings, "key")
            await asyncio.wait_for(started.wait(), 3)
            await self.manager.cancel(view["id"])
            events = [event async for event in self.manager.events(view["id"])]
        self.assertTrue(cancelled.is_set())
        self.assertTrue(any('"reset"' in event for event in events))
        self.assertEqual(self.storage.messages(self.conversation["id"])[-1]["content"], "")


class WebConfigTests(unittest.TestCase):
    """Keep keyless engine preferences separate from model profiles and migrate legacy settings."""

    def test_settings_test_and_legacy_migration(self) -> None:
        """Migrate old providers, save engines independently and test drafts without persisting."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            storage = Storage(directory)
            storage.save_document("settings", {"web": {"enabled": True, "provider": "tavily", "base_url": "https://old.invalid", "timeout": 20, "max_results": 5}})
            storage.db.close()
            with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                settings = client.get("/settings").json()
                self.assertEqual(settings["web"]["engine"], "auto")
                self.assertNotIn("provider", settings["web"])
                self.assertNotIn("base_url", settings["web"])
                web = {**settings["web"], "engine": "baidu"}
                with patch.object(WebService, "query_engine", AsyncMock(return_value=[{"url": "https://example.org", "title": "result", "content": "data"}])):
                    self.assertEqual(client.post("/web/test", json={"settings": web}).status_code, 200)
                self.assertEqual(client.get("/settings").json()["web"]["engine"], "auto")
                self.assertEqual(client.put("/web/settings", json={"settings": web}).status_code, 200)
                self.assertEqual(client.get("/settings").json()["connections"], settings["connections"])
                self.assertEqual(client.put("/web/settings", json={"settings": {**web, "engine": "tavily"}}).status_code, 422)
            with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                self.assertEqual(client.get("/settings").json()["web"]["engine"], "baidu")
