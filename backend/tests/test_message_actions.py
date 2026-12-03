"""Exercise actual rewind endpoints, history integrity, cancellation and current model selection."""
import json
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from app.infrastructure.storage import Storage
from app.modules.providers.client import Provider
from app.modules.cognition.service import CognitionService

ROOT = Path(__file__).resolve().parents[2]


class MessageActionTests(unittest.TestCase):
    """Keep edits transactional and retries tied to the original user, including after restart."""

    def test_history_returns_saved_token_usage_after_reopening(self):
        """The HTTP history schema preserves saved counts, including zero and missing fields."""
        usage = {'total_tokens': 12, 'prompt_tokens': 10, 'cached_tokens': 0}
        with tempfile.TemporaryDirectory() as folder:
            storage = Storage(Path(folder))
            conversation = storage.create_conversation('用量历史')
            run = storage.create_run(conversation['id'], '问题', {})
            storage.update_run(run['id'], 'completed', '回复', '', token_usage=usage)
            storage.db.close()

            with TestClient(create_app(Path(folder), 'test', ROOT, sys.executable)) as client:
                response = client.get(f"/conversations/{conversation['id']}/messages", headers={'Authorization': 'Bearer test'})
                self.assertEqual(response.status_code, 200, response.text)
                user, reply = response.json()['items']
                self.assertIsNone(user['token_usage'])
                self.assertEqual(reply['token_usage'], usage)

    def test_endpoint_cancels_active_stream_before_replacement(self):
        """A direct API caller cannot bypass upstream cancellation when editing a running turn."""
        closed = []

        async def stream(_provider, messages, _tools):
            """Keep the first request open and record cancellation before the replacement starts."""
            if messages[-1]['content'] == '原问题':
                try:
                    yield {"choices": [{"delta": {"content": "部分输出"}}]}
                    await asyncio.Event().wait()
                finally:
                    closed.append(True)
            else:
                self.assertTrue(closed)
                yield {"choices": [{"delta": {"content": "重写完成"}, "finish_reason": "stop"}]}

        with tempfile.TemporaryDirectory() as folder:
            headers = {'Authorization': 'Bearer test'}
            with TestClient(create_app(Path(folder), 'test', ROOT, sys.executable)) as client, patch.object(Provider, 'stream', stream):
                settings = client.get('/settings', headers=headers).json()
                profile = settings['connections'][0]
                profile['model'] = 'current-model'
                client.put('/connections/default', headers=headers, json={'connection': profile, 'api_key': 'key', 'encrypted_api_key': 'ciphertext'})
                conversation = client.post('/conversations', headers=headers, json={}).json()
                first = client.post('/runs', headers=headers, json={'conversation_id': conversation['id'], 'text': '原问题'}).json()
                messages = client.get(f"/conversations/{conversation['id']}/messages", headers=headers).json()['items']
                response = client.post(f"/conversations/{conversation['id']}/messages/{messages[0]['id']}/regenerate", headers=headers, json={'mode': 'edit', 'text': '新问题'})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(closed)
                self.assertEqual(client.get(f"/runs/{first['id']}/events", headers=headers).status_code, 404)
                result = response.json()
                self.assertIn('重写完成', client.get(f"/runs/{result['id']}/events", headers=headers).text)

    def test_edit_retry_context_and_cleanup(self):
        """Replace only the chosen suffix, reuse user identity and clear its dependent records."""
        observed = []

        async def stream(provider, messages, _tools):
            """Capture actual provider context instead of mirroring storage implementation."""
            observed.append((provider.connection.model, messages))
            yield {"choices": [{"delta": {"content": "新的回复"}, "finish_reason": "stop"}]}

        with tempfile.TemporaryDirectory() as folder:
            storage = Storage(Path(folder))
            conversation = storage.create_conversation('编辑测试')
            first = storage.create_run(conversation['id'], '最初的问题', {})
            storage.update_run(first['id'], 'completed', '旧答案不应进入上下文', '')
            user = storage.messages(conversation['id'])[0]['id']
            cognition = CognitionService(storage, None, lambda: {})
            fact = cognition.repo.save('memory', {'category': '项目', 'key': '原文', 'content': '最初的问题'}, source=cognition.repo.source('message', user))
            cognition.repo.review('memory', fact['id'], 'confirm')
            second = storage.create_run(conversation['id'], '后续问题不应保留', {})
            storage.update_run(second['id'], 'failed', '', '', '网络故障')
            storage.db.close()
            headers = {'Authorization': 'Bearer test'}
            with TestClient(create_app(Path(folder), 'test', ROOT, sys.executable)) as client, patch.object(Provider, 'stream', stream):
                settings = client.get('/settings', headers=headers).json()
                profile = settings['connections'][0]
                profile['model'] = 'current-model'
                client.put('/connections/default', headers=headers, json={'connection': profile, 'api_key': 'test-key', 'encrypted_api_key': 'test-ciphertext'})
                endpoint = f"/conversations/{conversation['id']}/messages/{user}/regenerate"
                self.assertEqual(client.post(endpoint, json={'mode': 'edit', 'text': '修改问题'}).status_code, 401)
                response = client.post(endpoint, headers=headers, json={'mode': 'edit', 'text': '修改问题'})
                self.assertEqual(response.status_code, 200, response.text)
                run = response.json()
                events = client.get(f"/runs/{run['id']}/events", headers=headers).text
                self.assertIn('新的回复', events)
                self.assertEqual(observed[0][0], 'current-model')
                self.assertEqual([item['content'] for item in observed[0][1] if item['role'] != 'system'], ['修改问题'])
                messages = client.get(f"/conversations/{conversation['id']}/messages", headers=headers).json()['items']
                self.assertEqual(len(messages), 2)
                self.assertEqual(messages[0]['id'], user)
                self.assertEqual(messages[0]['content'], '修改问题')
                self.assertEqual(client.get('/cognition/memories', headers=headers).json()['total'], 0)
                # Current key validation happens before suffix replacement.
                retry = f"/conversations/{conversation['id']}/messages/{run['message_id']}/regenerate"
                self.assertEqual(client.post(retry, headers=headers, json={'mode': 'retry'}).status_code, 400)
            storage = Storage(Path(folder))
            storage.db.execute("UPDATE messages SET status='interrupted' WHERE id=?", (run['message_id'],))
            storage.db.commit()
            storage.db.close()
            with TestClient(create_app(Path(folder), 'test', ROOT, sys.executable)) as client, patch.object(Provider, 'stream', stream):
                response = client.post(retry, headers=headers, json={'mode': 'retry'})
                self.assertEqual(response.status_code, 400, 'Missing restored key must leave history intact')
                before = client.get(f"/conversations/{conversation['id']}/messages", headers=headers).json()['items']
                self.assertEqual(before[-1]['id'], run['message_id'])
                client.put('/session/credential', headers=headers, json={'connection_id': 'default', 'api_key': 'key'})
                response = client.post(retry, headers=headers, json={'mode': 'retry'})
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                client.get(f"/runs/{result['id']}/events", headers=headers)
                after = client.get(f"/conversations/{conversation['id']}/messages", headers=headers).json()['items']
                self.assertEqual(len(after), 2)
                self.assertEqual(after[0]['id'], user)
                self.assertNotEqual(after[1]['id'], run['message_id'])
                reminders = client.get('/notifications', headers=headers).json()
                self.assertEqual(len(reminders['items']), 1)

    def test_cross_conversation_and_invalid_input_preserve_history(self):
        """Reject foreign identities, empty edits and user-message retry without deleting content."""
        with tempfile.TemporaryDirectory() as folder:
            storage = Storage(Path(folder))
            first, second = storage.create_conversation('一'), storage.create_conversation('二')
            storage.create_run(first['id'], '原文', {})
            user = storage.messages(first['id'])[0]['id']
            storage.db.close()
            headers = {'Authorization': 'Bearer test'}
            with TestClient(create_app(Path(folder), 'test', ROOT, sys.executable)) as client:
                self.assertEqual(client.post(f"/conversations/{second['id']}/messages/{user}/regenerate", headers=headers, json={'mode': 'edit', 'text': '篡改'}).status_code, 404)
                endpoint = f"/conversations/{first['id']}/messages/{user}/regenerate"
                self.assertEqual(client.post(endpoint, headers=headers, json={'mode': 'edit', 'text': '  '}).status_code, 400)
                self.assertEqual(client.post(endpoint, headers=headers, json={'mode': 'retry'}).status_code, 400)
                messages = client.get(f"/conversations/{first['id']}/messages", headers=headers).json()['items']
                self.assertEqual(messages[0]['content'], '原文')
