"""Spark draft isolation without modifying other model protocols or stored history."""

import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from langchain_core.messages import HumanMessage
from app.contracts import Connection, Settings, RunInput
from app.infrastructure.storage import Storage
from app.modules.providers.client import Provider
from app.modules.providers.langchain_model import CompatibleChatModel
from app.modules.providers.content_boundary import clean_spark_content
from app.modules.prompts.service import build_messages
from app.modules.runs.service import RunManager
from app.modules.tools.service import ToolRegistry
from app.modules.skills.service import SkillRegistry


class BoundaryTests(unittest.IsolatedAsyncioTestCase):
    """Exercise broken boundary tokens, history projection and fragmented streams."""

    async def test_run_saves_raw_content_without_streaming_draft(self) -> None:
        """Keep raw output in SQLite while SSE and history expose only the final answer."""
        async def stream(provider, messages, tools):
            """Replay one broken-boundary response without any model network access."""
            for text in ('废弃草稿', '</th', 'ink>', '正式回答'):
                yield {'choices': [{'delta': {'content': text}, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'stop'}]}

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            root = Path(__file__).resolve().parents[2]
            storage = Storage(folder)
            manager = RunManager(storage, ToolRegistry(folder / 'tools', root / 'tools/runner.py', sys.executable), SkillRegistry([root / 'skills'], storage))
            settings = Settings()
            settings.connection.model = 'spark-x2.6'
            try:
                with patch.object(Provider, 'stream', stream):
                    conversation = storage.create_conversation('测试')
                    view = manager.create(RunInput(conversation_id=conversation['id'], text='测试'), settings, 'fixture')
                    events = [event async for event in manager.events(view['id'])]
                self.assertNotIn('废弃草稿', ''.join(events))
                self.assertIn('"completed"', events[-1])
                row = storage.db.execute('SELECT content,raw_content FROM messages WHERE id=?', (view['message_id'],)).fetchone()
                self.assertEqual(tuple(row), ('正式回答', '废弃草稿</think>正式回答'))
            finally:
                await manager.close()
                storage.db.close()

    def test_boundaries_and_literal_examples(self) -> None:
        """Prefer the final answer without guessing from language or rewrite wording."""
        for source, expected in (
            ('草稿 重写 деревни</think>最终回答', '最终回答'),
            ('<think>草稿</think>答案', '答案'),
            ('前言<think>思考</think>答案', '前言答案'),
            ('<think>未闭合', ''),
            ('直接重写 деревни', '直接重写 деревни'),
            ('示例 `</think>` 保留', '示例 `</think>` 保留'),
            ('```xml\n<think>例子</think>\n```', '```xml\n<think>例子</think>\n```'),
            ('草稿</think>草稿二</think>答案', '答案'),
        ):
            with self.subTest(source=source):
                self.assertEqual(clean_spark_content(source), expected)

    async def test_stream_buffers_drafts_and_preserves_protocol_fields(self) -> None:
        """Prevent transient draft display even when the closing tag arrives in pieces."""
        async def stream(provider, messages, tools):
            """Supply a synthetic upstream stream with separate reasoning."""
            for content in ('草稿 деревни', '</th', 'ink>', '正式回答'):
                yield {'choices': [{'delta': {'content': content, 'reasoning_content': '思考'}, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'stop'}]}

        for name in ('spark-x2.6', 'deepseek-test', 'glm-test'):
            model = CompatibleChatModel(provider=Provider(Connection(model=name), 'fixture'))
            with patch.object(Provider, 'stream', stream):
                chunks = [chunk async for chunk in model.astream([HumanMessage(content='测试')])]
            text = ''.join(chunk.content for chunk in chunks)
            self.assertEqual(text, '正式回答' if name == 'spark-x2.6' else '草稿 деревни</think>正式回答')
            self.assertEqual(''.join(chunk.additional_kwargs.get('reasoning_content', '') for chunk in chunks), '思考' * 4)
            if name == 'spark-x2.6':
                self.assertTrue(all(not chunk.content for chunk in chunks[:-2]))
                self.assertEqual(''.join(chunk.additional_kwargs.get('raw_content', '') for chunk in chunks), '草稿 деревни</think>正式回答')

    def test_old_history_projection_keeps_database_original(self) -> None:
        """Clean display and prompt history while keeping original SQLite content intact."""
        with tempfile.TemporaryDirectory() as temporary:
            storage = Storage(Path(temporary))
            conversation = storage.create_conversation('测试')
            view = storage.create_run(conversation['id'], '问题', {'settings': Settings().model_dump()})
            raw = '草稿 重写 деревни</think>最终回答'
            storage.db.execute('UPDATE messages SET model_name=? WHERE id=?', ('spark-x2.6', view['message_id']))
            storage.update_run(view['id'], 'completed', raw, '', raw_content=raw)
            history = storage.messages(conversation['id'])
            self.assertEqual(history[-1]['content'], '最终回答')
            self.assertNotIn('raw_content', history[-1])
            history[-1]['content'] = raw
            self.assertEqual(build_messages(Settings(), history, '')[-1]['content'], '最终回答')
            stored = storage.db.execute('SELECT content,raw_content FROM messages WHERE id=?', (view['message_id'],)).fetchone()
            self.assertEqual(tuple(stored), (raw, raw))
            storage.db.close()
