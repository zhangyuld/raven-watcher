"""Persistent conversation pinning and ordering without changing content or recency."""

import asyncio
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.infrastructure.storage import Storage
from app.main import create_app
from app.modules.providers.client import Provider

ROOT = Path(__file__).resolve().parents[2]


class ConversationPinTests(unittest.TestCase):
    """Use real migration and authenticated routes against isolated SQLite data."""

    def test_migrate_order_unpin_and_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            db = sqlite3.connect(directory / 'raven-watcher.sqlite3')
            db.execute('CREATE TABLE conversations(id TEXT PRIMARY KEY,title TEXT NOT NULL,updated_at TEXT NOT NULL)')
            db.executemany('INSERT INTO conversations VALUES (?,?,?)', [('a', '旧对话', '2020'), ('b', '中间对话', '2021'), ('c', '最新对话', '2022')])
            db.commit(); db.close()
            storage = Storage(directory)
            self.assertFalse(storage.conversation('a')['is_pinned'])
            storage.set_conversation_pinned('a', True)
            storage.set_conversation_pinned('b', True)
            self.assertEqual([item['id'] for item in storage.conversations()], ['b', 'a', 'c'])
            self.assertEqual(storage.conversation('a')['updated_at'], '2020')
            storage.db.execute("UPDATE conversations SET updated_at='2023' WHERE id='a'")
            storage.db.commit()
            self.assertEqual([item['id'] for item in storage.conversations()], ['a', 'b', 'c'])
            storage.db.close()
            storage = Storage(directory)
            self.assertTrue(storage.conversation('a')['is_pinned'])
            storage.set_conversation_pinned('a', False)
            self.assertEqual([item['id'] for item in storage.conversations()], ['b', 'a', 'c'])
            self.assertEqual(storage.conversation('a')['updated_at'], '2023')
            self.assertEqual(storage.db.execute('PRAGMA user_version').fetchone()[0], 19)
            storage.db.close()

    def test_authenticated_pin_validation_and_active_task_guard(self):
        async def stream(_provider, _messages, _schemas):
            yield {'choices': [{'delta': {'content': '等待'}}]}
            await asyncio.Event().wait()
        with tempfile.TemporaryDirectory() as temporary:
            app = create_app(Path(temporary), 'pin-token', ROOT, sys.executable)
            with TestClient(app) as client:
                client.headers['Authorization'] = 'Bearer pin-token'
                conversation = client.post('/conversations', json={'title': '置顶测试'}).json()
                path = '/conversations/' + conversation['id'] + '/pin'
                self.assertEqual(client.put(path, json={'pinned': None}).status_code, 422)
                self.assertEqual(client.put('/conversations/missing/pin', json={'pinned': True}).status_code, 404)
                client.headers.pop('Authorization')
                self.assertEqual(client.put(path, json={'pinned': True}).status_code, 401)
                client.headers['Authorization'] = 'Bearer pin-token'
                response = client.put(path, json={'pinned': True})
                self.assertTrue(response.json()['is_pinned'])
                self.assertEqual(response.json()['updated_at'], conversation['updated_at'])
                profile = {'id': 'default', 'name': '测试', 'base_url': 'https://example.invalid/v1', 'model': 'test', 'timeout': 120}
                client.put('/connections/default', json={'connection': profile, 'api_key': 'key', 'encrypted_api_key': 'cipher'})
                with patch.object(Provider, 'stream', stream):
                    run = client.post('/runs', json={'conversation_id': conversation['id'], 'text': '进行中'}).json()
                    self.assertEqual(client.put(path, json={'pinned': False}).status_code, 409)
                    client.post('/runs/' + run['id'] + '/cancel')
                self.assertFalse(client.put(path, json={'pinned': False}).json()['is_pinned'])
                messages = client.get('/conversations/' + conversation['id'] + '/messages').json()['items']
                self.assertEqual(messages[0]['content'], '进行中')
