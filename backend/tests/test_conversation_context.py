"""Verify conversation continuity when long histories are condensed."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.contracts import Settings
from app.infrastructure.storage import Storage, now
from app.modules.prompts.context import ConversationContext, text_cost
from app.modules.prompts.service import build_messages
from app.modules.providers.client import Provider
from app.modules.runs.graph import bounded_tool_history


class ConversationContextTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.directory.name))
        self.context = ConversationContext(self.storage)
        self.conversation = self.storage.create_conversation("长对话")["id"]
        self.settings = Settings(general_prompt="保持通用提示词", normalize_input=False)
        self.provider = Provider(self.settings.connection, "fixture")

    async def asyncTearDown(self):
        self.storage.db.close()
        self.directory.cleanup()

    def populate(self, count: int) -> None:
        """Save a long chat with one early decision and stable message IDs."""
        with self.storage.db:
            for index in range(1, count + 1):
                question = "第3轮确认使用 EXACT_F2.json，端口 9637。" if index == 3 else f"话题 {index}"
                answer = ("这一轮的补充说明和重复背景。" * 36) + str(index)
                self.storage.db.executemany(
                    "INSERT INTO messages(id,conversation_id,role,content,status,created_at) VALUES (?,?,?,?,'completed',?)",
                    [(f"u{index}", self.conversation, "user", question, now()),
                     (f"a{index}", self.conversation, "assistant", answer, now())],
                )

    def prepare(self, question: str, window: int | None = None):
        """Assemble from the same source rows that a normal send uses."""
        rows = self.storage.messages(self.conversation)
        current = {"role": "user", "content": question, "status": "completed"}
        return self.context.prepare(self.conversation, self.settings, [*rows, current], rows, "", None, window)

    async def test_long_chat_keeps_recent_pairs_and_recalls_early_verbatim_decision(self):
        self.populate(30)
        question = "第3轮约定的 EXACT_F2.json 用哪个端口？"
        prepared = self.prepare(question)
        self.assertIn("保持通用提示词", prepared.messages[0]["content"])
        self.assertEqual(prepared.messages[-1]["content"], question)
        self.assertIn("端口 9637", prepared.messages[1]["content"])
        self.assertIn("u3", prepared.usage.recalled_message_ids)
        self.assertEqual(prepared.usage.retained_message_ids, ["u28", "a28", "u29", "a29", "u30", "a30"])
        old = build_messages(self.settings, [*self.storage.messages(self.conversation),
                                            {"role": "user", "content": question, "status": "completed"}], "")
        self.assertLess(sum(text_cost(item["content"]) for item in prepared.messages),
                        sum(text_cost(item["content"]) for item in old) * 0.5)

    async def test_background_checkpoint_is_reused_and_removed_when_a_source_changes(self):
        self.populate(10)
        calls = 0

        async def stream(_provider, _messages, _tools):
            nonlocal calls
            calls += 1
            yield {"choices": [{"delta": {"content": "[u3] 已确认使用 EXACT_F2.json，端口 9637。"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream):
            await self.context.refresh(self.conversation, self.provider)
            await self.context.refresh(self.conversation, self.provider)
        self.assertEqual(calls, 1)
        self.assertEqual(self.prepare("继续").usage.summary_through_message_id, "a7")
        with self.storage.db:
            self.storage.db.execute("UPDATE messages SET content='端口改为 8000' WHERE id='u3'")
        prepared = self.prepare("第3轮端口是什么？")
        self.assertIsNone(prepared.usage.summary_through_message_id)
        self.assertIn("8000", prepared.messages[1]["content"])
        self.assertNotIn("9637", prepared.messages[1]["content"])

    async def test_rewind_during_summary_discards_the_late_result(self):
        self.populate(10)
        started, release = asyncio.Event(), asyncio.Event()

        async def stream(_provider, _messages, _tools):
            started.set()
            await release.wait()
            yield {"choices": [{"delta": {"content": "已被删除的源内容"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream):
            task = asyncio.create_task(self.context.refresh(self.conversation, self.provider))
            await started.wait()
            with self.storage.db:
                self.storage.db.execute("DELETE FROM messages WHERE id='u3'")
            release.set()
            await task
        self.assertIsNone(self.context.checkpoint(self.conversation, self.context.saved_rows(self.conversation)))
        self.assertEqual(self.storage.db.execute("SELECT count(*) FROM conversation_context_checkpoints").fetchone()[0], 0)

    async def test_short_history_and_current_input_are_preserved(self):
        self.populate(2)
        prepared = self.prepare("后续问题")
        self.assertEqual([item["role"] for item in prepared.messages], ["system", "user", "assistant", "user", "assistant", "user"])
        with self.assertRaisesRegex(ValueError, "所选模型"):
            self.prepare("当前输入" * 1000, window=2_048)

    def test_tool_pruning_preserves_pairing_and_the_latest_results(self):
        oldest = ToolMessage(content="早期工具返回" * 700, tool_call_id="first")
        latest = ToolMessage(content="最后一批数据", tool_call_id="second")
        original = [HumanMessage(content="请求"),
                    AIMessage(content="", tool_calls=[{"name": "read", "args": {}, "id": "first"}]), oldest,
                    AIMessage(content="", tool_calls=[{"name": "read", "args": {}, "id": "second"}]), latest]
        trimmed = bounded_tool_history(original, 2_000)
        self.assertIs(trimmed[1], original[1])
        self.assertIs(trimmed[4], latest)
        self.assertEqual(trimmed[2].tool_call_id, oldest.tool_call_id)
        self.assertIn("已压缩", trimmed[2].content)
        self.assertNotIn("已压缩", oldest.content)
