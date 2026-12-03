"""Persist server-owned task timing across success, failure, cancellation and recovery."""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.contracts import Settings, RunInput
from app.infrastructure.storage import Storage
from app.modules.runs.service import RunManager
from app.modules.providers.client import Provider
from app.modules.tools.service import ToolRegistry
from app.modules.skills.service import SkillRegistry

ROOT = Path(__file__).resolve().parents[2]


class TaskTimingTests(unittest.IsolatedAsyncioTestCase):
    """Use real task ownership rather than infer elapsed time from user message dates."""

    async def test_terminal_timing_and_recovery(self):
        """Final events match stored durations; restart retains them and old messages stay unknown."""
        with tempfile.TemporaryDirectory() as folder:
            storage = Storage(Path(folder))
            conversation = storage.create_conversation('计时')
            manager = RunManager(storage, ToolRegistry(Path(folder) / 'tools', ROOT / 'tools/runner.py', sys.executable), SkillRegistry([ROOT / 'skills'], storage))
            settings = Settings()
            settings.connection.model = 'chat'
            entered = asyncio.Event()

            async def stream(_provider, messages, _tools):
                """Exercise three distinct terminal paths with a measurable real wait."""
                await asyncio.sleep(.025)
                if messages[-1]['content'] == '失败':
                    raise ValueError('模拟失败')
                yield {'choices': [{'delta': {'content': '正文'}, 'finish_reason': None}]}
                if messages[-1]['content'] == '停止':
                    entered.set()
                    await asyncio.Event().wait()
                yield {'choices': [{'delta': {}, 'finish_reason': 'stop'}]}

            with patch.object(Provider, 'stream', stream):
                for text, status in [('成功', 'completed'), ('失败', 'failed'), ('停止', 'cancelled')]:
                    run = manager.create(RunInput(conversation_id=conversation['id'], text=text), settings, 'key')
                    if text == '停止':
                        await asyncio.wait_for(entered.wait(), 3)
                        await manager.cancel(run['id'])
                    await manager.runs[run['id']].task
                    record = storage.messages(conversation['id'])[-1]
                    self.assertEqual(record['status'], status)
                    self.assertGreaterEqual(record['duration_ms'], 20)
                    self.assertTrue(record['started_at'])
                    self.assertTrue(record['finished_at'])
                    events = []
                    while not manager.runs[run['id']].queue.empty():
                        events.append(manager.runs[run['id']].queue.get_nowait())
                    self.assertEqual(events[-1]['duration_ms'], record['duration_ms'])
            last_duration = record['duration_ms']
            storage.db.execute("INSERT INTO messages(id,conversation_id,role,content,status,created_at) VALUES ('old',?,'assistant','旧消息','completed','2020-01-01T00:00:00Z')", (conversation['id'],))
            storage.db.commit()
            await manager.close()
            storage.db.close()
            restored = Storage(Path(folder))
            self.assertEqual(restored.db.execute('SELECT duration_ms FROM messages WHERE id=?', (record['id'],)).fetchone()[0], last_duration)
            self.assertIsNone(restored.db.execute("SELECT duration_ms FROM messages WHERE id='old'").fetchone()[0])
            restored.db.close()
