"""Search page normalization, subprocess cancellation and message activity persistence."""

import asyncio
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from app.main import create_app
from app.contracts import WebSettings, Settings, RunInput
from app.infrastructure.storage import Storage
from app.modules.web.service import WebService
from app.modules.web.search_pages import parse_results
from app.modules.web.worker_client import search_worker
from app.modules.runs.service import RunManager
from app.modules.providers.client import Provider
from app.modules.tools.service import ToolRegistry
from app.modules.skills.service import SkillRegistry

ROOT = Path(__file__).resolve().parents[2]


class SearchEngineTests(unittest.IsolatedAsyncioTestCase):
    """Cover keyless engines and an actual cancellable DDGS process boundary."""

    async def test_public_result_parsers(self) -> None:
        """Decode Bing wrappers and ignore duplicate, missing or non-HTTP results."""
        target = "https://example.org/中文"
        encoded = "a1" + base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
        html = f'<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u={encoded}">结果</a></h2><div class="b_caption"><p>介绍</p></div></li>'
        rows = parse_results(html + html, "bing", "https://www.bing.com/search", 5)
        self.assertEqual(rows, [{"title": "结果", "url": target, "content": "介绍", "published_at": ""}])
        baidu = '<div class="result c-container"><h3><a href="https://example.org/info">中文资料</a></h3><div class="c-abstract">真实摘要</div></div>'
        self.assertEqual(parse_results(baidu, "baidu", "https://www.baidu.com/s", 1)[0]["content"], "真实摘要")
        canonical = baidu.replace('class="result c-container"', 'class="result c-container" mu="https://example.org/canonical"')
        self.assertEqual(parse_results(canonical, "baidu", "https://www.baidu.com/s", 1)[0]["url"], "https://example.org/canonical")
        with self.assertRaisesRegex(ValueError, "未返回可解析结果"):
            parse_results('<form>请完成验证</form>', "baidu", "https://www.baidu.com/s", 5)

    async def test_html_adapter_encodes_query_and_ddgs_options(self) -> None:
        """Search arbitrary topics through shared adapters without generating dedicated tools."""
        service = WebService(WebSettings())
        html = '<li class="b_algo"><h2><a href="https://example.org/info">资料</a></h2><p>摘要</p></li>'
        with patch.object(service, "read_page", AsyncMock(return_value={"url": "https://www.bing.com/search", "text": html})) as read:
            result = await service.query_engine("bing", "合肥 天气 & 新闻", 3)
            self.assertIn("%26", read.call_args.args[0])
            self.assertEqual(result[0]["title"], "资料")
        with patch("app.modules.web.service.search_worker", AsyncMock(return_value=[{"title": "资料", "url": "https://example.org", "content": "内容"}])) as worker:
            await service.query_engine("ddgs", "任意任务", 3)
            self.assertEqual(worker.call_args.args, ("任意任务", "bing", "cn-zh", 3, 15))

    async def test_worker_is_reaped_on_cancel(self) -> None:
        """Terminate an actual worker instead of abandoning a synchronous thread."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            marker = directory / "running"
            script = directory / "worker.py"
            script.write_text('import sys,time\nfrom pathlib import Path\nsys.stdin.read()\np=Path(sys.argv[1])\nwith p.open("w") as stream:\n    stream.write("started");stream.flush()\n    while True:\n        time.sleep(0.05)\n        stream.write(".");stream.flush()\n', encoding="utf-8")
            with patch("app.modules.web.worker_client.worker_command", return_value=[sys.executable, "-I", str(script), str(marker)]):
                task = asyncio.create_task(search_worker("test", "bing", "cn-zh", 1, 60))
                async with asyncio.timeout(3):
                    while not marker.exists():
                        await asyncio.sleep(0.02)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                size = marker.stat().st_size
                await asyncio.sleep(0.1)
                self.assertEqual(marker.stat().st_size, size)


class ActivityTests(unittest.IsolatedAsyncioTestCase):
    """Persist progress and recoverable tool errors with their own assistant message."""

    async def test_failed_search_activity_survives_restart(self) -> None:
        """Record each failed engine and the model's final explanation, without a sidebar channel."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            storage = Storage(directory)
            tools = ToolRegistry(directory / "tools", ROOT / "tools/runner.py", sys.executable)
            manager = RunManager(storage, tools, SkillRegistry([ROOT / "skills"], storage))
            conversation = storage.create_conversation("查询")
            settings = Settings(tools_enabled=True)
            settings.connection.model = "mock"
            count = 0

            async def stream(_provider, messages, schemas):
                """Call the generic search, then honestly explain the failure."""
                nonlocal count
                count += 1
                if count == 1:
                    delta = {"tool_calls": [{"index": 0, "id": "search", "function": {"name": "web_search", "arguments": '{"query":"合肥天气"}'}}]}
                else:
                    delta = {"content": "各搜索来源暂时不可用，未能确认实时天气。"}
                yield {"choices": [{"delta": delta, "finish_reason": "tool_calls" if count == 1 else "stop"}]}

            try:
                with patch.object(Provider, "stream", stream), patch.object(WebService, "query_engine", AsyncMock(side_effect=ValueError("来源暂时限流"))):
                    run = manager.create(RunInput(conversation_id=conversation["id"], text="合肥天气"), settings, "model-key")
                    events = [event async for event in manager.events(run["id"])]
                self.assertTrue(any('"level": "error"' in event for event in events))
                self.assertIn('"completed"', events[-1])
                message = storage.messages(conversation["id"])[-1]
                self.assertGreaterEqual(len(message["activities"]), 7)
                self.assertTrue(any(item["level"] == "error" for item in message["activities"]))
                self.assertEqual(storage.db.execute("PRAGMA user_version").fetchone()[0], 19)
            finally:
                await manager.close()
                storage.db.close()
            with TestClient(create_app(directory, "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                recovered = client.get(f"/conversations/{conversation['id']}/messages").json()["items"][-1]
                self.assertEqual(recovered["activities"], message["activities"])
