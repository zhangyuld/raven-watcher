"""Unsent drafts persist independently, survive rejected sends and cascade with conversations."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from app.infrastructure.storage import Storage
from app.modules.chat.drafts import ChatDrafts, DraftInput
from app.modules.providers.client import Provider

ROOT = Path(__file__).resolve().parents[2]


class DraftTests(unittest.TestCase):
    """Exercise real SQLite and authenticated HTTP without external model calls."""

    def test_roundtrip_scratch_isolation_and_delete(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            storage = Storage(directory)
            drafts = ChatDrafts(storage)
            first = storage.create_conversation("甲")['id']
            second = storage.create_conversation("乙")['id']
            value = DraftInput(text="  保留缩进\n\n中文正文  ", references=[{"kind": "tool", "id": "current_time", "name": "时间", "description": "查询时间"}], revision="first")
            for identity in (first, "__new__"):
                drafts.save(identity, value)
            drafts.save(second, DraftInput(text="另一份草稿", revision="second"))
            self.assertFalse(storage.messages(first))
            storage.db.close()
            restored = Storage(directory)
            drafts = ChatDrafts(restored)
            self.assertEqual(drafts.all()[first], value.model_dump())
            self.assertEqual(drafts.all()['']['text'], value.text)
            self.assertEqual(drafts.all()[second]['text'], '另一份草稿')
            restored.delete_conversation(first)
            self.assertNotIn(first, drafts.all())
            self.assertIn(second, drafts.all())
            drafts.save("__new__", DraftInput(revision="empty"))
            self.assertNotIn('', drafts.all())
            with self.assertRaises(ValueError):
                drafts.save(first, value)
            restored.db.close()

    def test_consumption_is_revision_bound(self):
        with tempfile.TemporaryDirectory() as temporary:
            storage = Storage(Path(temporary))
            drafts = ChatDrafts(storage)
            identity = storage.create_conversation('草稿')['id']
            drafts.save(identity, DraftInput(text='旧内容', revision='old'))
            drafts.save(identity, DraftInput(text='新内容', revision='new'))
            drafts.consume(identity, 'old')
            self.assertEqual(drafts.all()[identity]['text'], '新内容')
            drafts.consume(identity, 'new')
            self.assertNotIn(identity, drafts.all())
            storage.db.close()

    def test_http_auth_validation_and_rejected_accepted_turns(self):
        async def stream(_provider, _messages, _schemas):
            yield {"choices": [{"delta": {"content": "回复"}, "finish_reason": "stop"}]}
        with tempfile.TemporaryDirectory() as temporary:
            app = create_app(Path(temporary), 'draft-token', ROOT, sys.executable)
            with TestClient(app) as client:
                self.assertEqual(client.get('/chat-drafts').status_code, 401)
                client.headers['Authorization'] = 'Bearer draft-token'
                identity = client.post('/conversations', json={'title': '草稿'}).json()['id']
                value = {'text': '未发送正文', 'references': [], 'revision': 'submitted'}
                self.assertEqual(client.put('/chat-drafts/' + identity, json=value).status_code, 200)
                self.assertEqual(client.put('/chat-drafts/' + identity, json={**value, 'secret': 'forbidden'}).status_code, 422)
                self.assertEqual(client.put('/chat-drafts/missing', json=value).status_code, 400)
                request = {'conversation_id': identity, 'text': value['text'], 'draft_revision': value['revision']}
                self.assertEqual(client.post('/runs', json=request).status_code, 400)
                self.assertEqual(client.get('/chat-drafts').json()[identity], value)
                connection = {'id': 'default', 'name': '测试', 'base_url': 'https://example.invalid/v1', 'model': 'test', 'timeout': 120}
                client.put('/connections/default', json={'connection': connection, 'api_key': 'key', 'encrypted_api_key': 'cipher'})
                with patch.object(Provider, 'stream', stream):
                    run = client.post('/runs', json=request)
                    self.assertEqual(run.status_code, 200)
                    self.assertNotIn(identity, client.get('/chat-drafts').json())
                    client.get('/runs/' + run.json()['id'] + '/events')
                client.put('/chat-drafts/' + identity, json=value)
                self.assertEqual(client.delete('/conversations/' + identity).status_code, 200)
                self.assertNotIn(identity, client.get('/chat-drafts').json())
