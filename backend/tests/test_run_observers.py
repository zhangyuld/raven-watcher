"""Verify independent stream observers against synthetic task state without network models."""
from pathlib import Path
import asyncio
import json
import tempfile
import unittest
from types import SimpleNamespace
from app.modules.runs.service import RunManager, ActiveRun


class ObserverTests(unittest.IsolatedAsyncioTestCase):
    """Observers cannot steal events, stop generation or grow an unbounded queue."""

    async def test_two_observers_disconnect_and_snapshot(self):
        """Both devices receive live output while the primary queue remains untouched."""
        manager = object.__new__(RunManager)
        run = ActiveRun(view={'id': 'run', 'status': 'running'}, conversation_id='chat')
        manager.runs = {'run': run}
        manager.storage = SimpleNamespace(messages=lambda _: [{'id': 'message', 'content': 'saved'}])
        one, two = manager.observe('run'), manager.observe('run')
        self.assertEqual(json.loads((await anext(one))[6:])['type'], 'snapshot')
        self.assertEqual(json.loads((await anext(two))[6:])['messages'][0]['content'], 'saved')
        run.queue.put_nowait({'type': 'text', 'text': 'hello'})
        self.assertIn('hello', await anext(one))
        self.assertIn('hello', await anext(two))
        self.assertEqual(run.queue.qsize(), 1)
        await one.aclose()
        self.assertFalse(run.terminal)
        self.assertEqual(len(run.queue.observers), 1)
        run.queue.put_nowait({'type': 'done', 'status': 'completed'})
        self.assertIn('done', await anext(two))
        await two.aclose()
        self.assertEqual(len(run.queue.observers), 0)

    async def test_bounded_slow_observer_and_terminal_reentry(self):
        """Slow viewers receive a fresh snapshot instead of incomplete dropped deltas."""
        manager = object.__new__(RunManager)
        run = ActiveRun(view={'id': 'run', 'status': 'completed'}, conversation_id='chat')
        manager.runs = {'run': run}
        manager.storage = SimpleNamespace(messages=lambda _: [{'id': 'message', 'content': 'complete'}])
        stream = manager.observe('run')
        await anext(stream)
        for index in range(3000):
            run.queue.put_nowait({'type': 'text', 'text': str(index)})
        self.assertLessEqual(run.queue.qsize(), 2048)
        self.assertIn('snapshot', await anext(stream))
        run.terminal = True
        run.queue.put_nowait({'type': 'done', 'status': 'completed'})
        await stream.aclose()
        stream = manager.observe('run')
        self.assertIn('complete', await anext(stream))
        self.assertIn('done', await anext(stream))
        await stream.aclose()


class LongPollTests(unittest.IsolatedAsyncioTestCase):
    """JSON observation stays independent from model execution and event consumers."""

    def setUp(self):
        """Use task buffers and synthetic message records only."""
        self.manager = object.__new__(RunManager)
        self.run = ActiveRun(view={'id': 'run', 'message_id': 'answer', 'status': 'running'}, conversation_id='chat', source_id='user')
        self.manager.runs = {'run': self.run}
        self.records = [{'id': 'user', 'role': 'user', 'content': 'hello'}, {'id': 'answer', 'role': 'assistant', 'content': 'old-checkpoint'}]
        self.manager.storage = SimpleNamespace(messages=lambda _: [dict(item) for item in self.records])

    async def test_initial_snapshot_live_buffers_and_idle_heartbeat(self):
        """Publish live text before the throttled SQLite checkpoint, then omit unchanged payloads."""
        self.run.content = 'current output'
        first = await self.manager.poll('run')
        self.assertTrue(first['changed'])
        self.assertEqual(first['messages'][-1]['content'], 'current output')
        self.assertEqual(first['cursor'], 0)
        unchanged = await self.manager.poll('run', after=0, wait=0.01)
        self.assertFalse(unchanged['changed'])
        self.assertEqual(unchanged['messages'], [])
        self.assertFalse(self.run.terminal)

    async def test_two_waiters_wake_without_consuming_sse(self):
        """Two devices independently receive updates without stealing the native queue."""
        tasks = [asyncio.create_task(self.manager.poll('run', after=0, wait=0.5)) for _ in range(2)]
        await asyncio.sleep(0)
        self.run.content = 'next chunk'
        self.run.queue.put_nowait({'type': 'text', 'text': 'next chunk'})
        pages = await asyncio.gather(*tasks)
        self.assertTrue(all(page['cursor'] == 1 and page['messages'][-1]['content'] == 'next chunk' for page in pages))
        self.assertEqual(self.run.queue.qsize(), 1)

    async def test_disconnect_does_not_cancel_task_and_terminal_stops_waiting(self):
        """Cancelling a read leaves generation alive; failed output stays recoverable."""
        waiter = asyncio.create_task(self.manager.poll('run', after=0, wait=10))
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertFalse(self.run.terminal)
        self.run.terminal = True
        self.run.view['status'] = 'failed'
        self.records[-1].update(content='partial', error='test failure', status='failed')
        final = await self.manager.poll('run', after=0, wait=10)
        self.assertTrue(final['terminal'])
        self.assertEqual(final['run']['status'], 'failed')
        self.assertEqual(final['messages'][-1]['content'], 'partial')

    async def test_fast_discussion_keeps_all_new_speakers(self):
        """A batch includes every new utterance even if more than ten arrive between reads."""
        self.records.extend({'id': f'utterance-{index}', 'role': 'assistant', 'content': str(index)} for index in range(25))
        page = await self.manager.poll('run')
        self.assertEqual(len(page['messages']), 27)
        self.assertEqual(page['messages'][0]['id'], 'user')


class PollHttpTests(unittest.TestCase):
    """Exercise authenticated HTTP JSON polling with a real owned task and a fake provider."""

    def test_poll_routes_validate_and_preserve_native_stream(self):
        """Observe fragmented output without extra model requests or claiming the SSE consumer."""
        import sys
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app.main import create_app
        from app.modules.providers.client import Provider
        calls = []

        async def stream(_self, messages, *args, **kwargs):
            if messages[0].get('content', '').startswith('为下面的首轮问答'):
                yield {'choices': [{'delta': {'content': '测试标题'}, 'finish_reason': 'stop'}]}
                return
            calls.append(True)
            for text in ['第一段', '🙂', '最后一段']:
                yield {'choices': [{'delta': {'content': text}}]}
                await asyncio.sleep(0.03)
            yield {'choices': [{'delta': {}, 'finish_reason': 'stop'}]}

        with tempfile.TemporaryDirectory() as folder:
            app = create_app(Path(folder), 'test', Path(__file__).resolve().parents[2], sys.executable)
            with TestClient(app) as client, patch.object(Provider, 'stream', stream):
                self.assertEqual(client.get('/runs/missing/poll').status_code, 401)
                client.headers['Authorization'] = 'Bearer test'
                self.assertEqual(client.get('/runs/missing/poll').status_code, 404)
                settings = client.get('/settings').json()
                profile = settings['connections'][0]
                profile['model'] = 'poll-model'
                client.put(f"/connections/{profile['id']}", json={'connection': profile, 'api_key': 'synthetic', 'encrypted_api_key': 'test-ciphertext'})
                conversation = client.post('/conversations', json={'title': 'test', 'memory_enabled': False}).json()
                response = client.post('/runs', json={'conversation_id': conversation['id'], 'text': '测试'})
                self.assertEqual(response.status_code, 200, response.text)
                run = response.json()
                url = f"/runs/{run['id']}/poll"
                self.assertEqual(client.get(url, params={'after': -1}).status_code, 422)
                self.assertEqual(client.get(url, params={'wait': 16}).status_code, 422)
                after = None
                for _ in range(20):
                    response = client.get(url, params={'wait': 0.2, **({'after': after} if after is not None else {})})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertIn('application/json', response.headers['content-type'])
                    self.assertEqual(response.headers['cache-control'], 'no-store')
                    page = response.json()
                    after = page['cursor']
                    if page['terminal']:
                        break
                self.assertTrue(page['terminal'])
                self.assertEqual(page['messages'][-1]['content'], '第一段🙂最后一段')
                self.assertEqual(len(calls), 1)
                native = client.get(f"/runs/{run['id']}/events")
                self.assertEqual(native.status_code, 200)
                self.assertIn('最后一段', native.text)
