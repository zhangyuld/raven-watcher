"""Turn-level source cleanup and independent background conversations."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.contracts import RunInput
from app.infrastructure.storage import Storage
from app.main import create_app
from app.modules.chat.attachments import AttachmentService
from app.modules.chat.deletion import ChatDeletion
from app.modules.chat.drafts import ChatDrafts
from app.modules.cognition.service import CognitionService
from app.modules.knowledge.service import KnowledgeService
from app.modules.memory.service import MemoryService
from app.modules.providers.client import Provider
from app.modules.runs.service import RunManager
from app.modules.runs.workspace import WorkspaceFiles
from app.modules.runs.workspace_outputs import record_workspace_file
from app.modules.settings.service import SettingsService
from app.modules.skills.service import SkillRegistry
from app.modules.tools.service import ToolRegistry

ROOT = Path(__file__).resolve().parents[2]


class TurnDeletionTests(unittest.IsolatedAsyncioTestCase):
    """Use real persistence, evidence reconciliation and on-disk memory snapshots."""

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp.name))
        self.preferences = SettingsService(self.storage)
        self.storage.save_document('cognition', {'automatic_memory': False, 'automatic_graph': False})
        self.knowledge = KnowledgeService(self.storage, self.preferences, lambda: {})
        self.cognition = CognitionService(self.storage, self.preferences, lambda: {})
        self.memory = MemoryService(self.cognition, self.knowledge)
        self.attachments = AttachmentService(self.storage, Path(self.temp.name))
        self.manager = RunManager(self.storage, ToolRegistry(Path(self.temp.name) / 'tools', ROOT / 'tools/runner.py', sys.executable), SkillRegistry([ROOT / 'skills'], self.storage), self.knowledge, self.cognition, self.attachments)
        self.deletion = ChatDeletion(self.storage, self.manager, self.cognition, self.attachments, ChatDrafts(self.storage, self.attachments))
        self.conversation = self.storage.create_conversation('删除测试')['id']

    async def asyncTearDown(self):
        await self.manager.close()
        await self.cognition.close()
        await self.memory.close()
        await self.knowledge.close()
        self.storage.db.close()
        self.temp.cleanup()

    def turn(self, text, conversation=None):
        """Persist an already completed turn without invoking a provider."""
        identity = conversation or self.conversation
        run = self.storage.create_run(identity, text, {})
        self.storage.update_run(run['id'], 'completed', '回复：' + text, '')
        return self.storage.messages(identity)[-2:]

    def fact(self, kind, payload, source):
        """Create a confirmed assertion backed by a real user message."""
        repo = self.cognition.repo
        item = repo.save(kind, payload, source=repo.source('message', source))
        repo.review(kind, item['id'], 'confirm')
        return item['id']

    async def test_full_deletion_cleans_only_confirmed_unmodified_workspace_outputs(self):
        """Delete newly created files only after the user confirms their current identities."""
        workspace = self.manager.tools.workspace.resolve()
        outside = workspace.parent / "outside.txt"
        outside.write_text("read only", encoding="utf-8")
        existing = workspace / "existing.txt"
        existing.write_text("pre-existing", encoding="utf-8")
        broker = WorkspaceFiles(workspace, (workspace,), created=lambda path: record_workspace_file(self.storage, self.conversation, path))
        response = json.loads(await broker.execute(operations=[
            {"action": "read", "path": str(outside)},
            {"action": "write", "path": str(outside), "text": "denied"},
            {"action": "write", "path": "created.txt", "text": "generated"},
            {"action": "write", "path": "existing.txt", "text": "updated"},
        ]))
        self.assertEqual(response["results"][0]["text"], "read only")
        self.assertIn("工作区外只读", response["results"][1]["error"])
        token, files = self.deletion.workspace_cleanup(self.conversation)
        self.assertEqual([path.name for path in files], ["created.txt"])
        result = await self.deletion.remove(self.conversation, cleanup_token=token)
        self.assertFalse(result["workspace_cleanup_skipped"])
        self.assertFalse((workspace / "created.txt").exists())
        self.assertEqual(existing.read_text(encoding="utf-8"), "updated")

    async def test_middle_turn_cleans_only_unsupported_facts_vectors_and_summaries(self):
        first = self.turn('旧记录')
        middle = self.turn('我在合肥，阿七喜欢咖啡。')
        last = self.turn('另一条独立来源')
        repo, db = self.cognition.repo, self.storage.db
        lost = self.fact('memory', {'category': '事实', 'key': '城市', 'content': '我在合肥'}, middle[0]['id'])
        kept = self.fact('memory', {'category': '偏好', 'key': '饮料', 'content': '喜欢咖啡'}, middle[0]['id'])
        with db:
            repo.attach(kept, repo.evidence(repo.source('message', last[0]['id'])))
        entity = self.fact('entity', {'name': '阿七', 'entity_type': '人物'}, middle[0]['id'])
        target = repo.save('entity', {'name': '咖啡', 'entity_type': '饮料'})['id']
        edge = self.fact('relation', {'subject_id': entity, 'object_id': target, 'predicate': '喜欢'}, middle[0]['id'])
        pending = repo.save('memory', {'category': '候选', 'key': '候选', 'content': '待处理'}, source=repo.source('message', middle[0]['id']))['id']
        # More replies than a single history page, including group utterances.
        for _ in range(12):
            with db:
                db.execute("INSERT INTO messages(id,conversation_id,role,content,reasoning,status,error,created_at,discussion_id) VALUES (lower(hex(randomblob(16))),?,'assistant','多人回复','','completed','','2026-11-04','group')", (self.conversation,))
        supplement = self.storage.append_discussion_reply(self.conversation, {'source_user_id': middle[0]['id']})
        self.storage.update_run(supplement['id'], 'completed', '较早话题的补充回复', '')
        self.assertEqual(self.storage.messages(self.conversation)[-1]['turn_user_id'], middle[0]['id'])
        # These appended utterances belong to the last turn, and must be preserved.
        self.memory.sync()
        with db:
            db.execute('INSERT INTO memory_vectors VALUES (?,?,?,?)', ('old', lost, '1', '[0.1]'))
            db.execute('INSERT INTO memory_summaries VALUES (?,?,?,?,?,?,?,?,0)', ('summary', '', self.conversation, '摘要', json.dumps([middle[0]['id']]), 2, 'now', 'now'))
        result = await self.deletion.remove(self.conversation, [middle[0]['id']])
        self.assertEqual(set(result['message_ids']), {item['id'] for item in middle} | {supplement['message_id']})
        self.assertIsNone(repo.find(lost))
        self.assertIsNone(repo.find(pending))
        self.assertIsNone(repo.find(entity))
        self.assertIsNone(repo.find(edge))
        self.assertIsNotNone(repo.find(target))
        self.assertEqual(len(repo.get(kept, 'memory')['sources']), 1)
        self.assertEqual(db.execute('SELECT count(*) FROM memory_vectors WHERE record_id=?', (lost,)).fetchone()[0], 0)
        self.assertEqual(db.execute('SELECT count(*) FROM memory_summaries').fetchone()[0], 0)
        tombstone = next(item for item in self.memory.records() if item['id'] == lost)
        self.assertTrue(tombstone['deleted'])
        self.assertNotIn(lost, [item['id'] for item in self.memory.candidates('', 'new-chat')])
        records = self.storage.messages(self.conversation)
        self.assertEqual(len(records), 16)
        self.assertEqual(records[0]['id'], first[0]['id'])
        # Delete from an assistant-only latest page using its server anchor.
        page = self.storage.messages_page(self.conversation)
        self.assertTrue(all(item['turn_user_id'] == last[0]['id'] for item in page['items']))
        result = await self.deletion.remove(self.conversation, [page['items'][0]['turn_user_id']])
        self.assertEqual(len(result['message_ids']), 14)
        self.assertIsNone(repo.find(kept))

    async def test_observer_detach_and_delete_do_not_cancel_another_conversation(self):
        settings = self.preferences.get().model_copy(deep=True)
        settings.connection.model = 'mock'
        started, cancelled = set(), set()

        async def stream(_provider, messages, _tools):
            text = messages[-1]['content']
            started.add(text)
            try:
                yield {'choices': [{'delta': {'content': '部分输出' + text}}]}
                await asyncio.Event().wait()
            finally:
                cancelled.add(text)

        other = self.storage.create_conversation('其他对话')['id']
        with patch.object(Provider, 'stream', stream):
            one = self.manager.create(RunInput(conversation_id=self.conversation, text='第一'), settings, 'key')
            two = self.manager.create(RunInput(conversation_id=other, text='第二'), settings, 'key')
            for _ in range(100):
                if len(started) == 2: break
                await asyncio.sleep(.01)
            self.assertEqual(started, {'第一', '第二'})
            observer = self.manager.observe(one['id'])
            self.assertIn('snapshot', await anext(observer))
            await observer.aclose()
            self.assertFalse(self.manager.runs[one['id']].terminal)
            with self.assertRaises(ValueError):
                self.manager.create(RunInput(conversation_id=other, text='重复占用'), settings, 'key')
            user = self.storage.messages(self.conversation)[0]['id']
            await self.deletion.remove(self.conversation, [user])
            self.assertIn('第一', cancelled)
            self.assertNotIn('第二', cancelled)
            self.assertFalse(self.manager.runs[two['id']].terminal)
            await self.deletion.remove(other)
            self.assertIn('第二', cancelled)
            self.assertIsNone(self.storage.conversation(other))


class TurnDeletionEndpointTests(unittest.TestCase):
    """Check authorization and membership/context compatibility at the real HTTP boundary."""

    def test_validation_and_persona_notices_never_reach_model(self):
        with tempfile.TemporaryDirectory() as folder:
            headers = {'Authorization': 'Bearer test'}
            storage = Storage(Path(folder))
            conversation = storage.create_conversation('保留')
            first = storage.create_run(conversation['id'], '保留的问题', {})
            storage.update_run(first['id'], 'completed', '保留的回复', '')
            user = storage.messages(conversation['id'])[0]['id']
            storage.conversation_event(conversation['id'], '阿七来了', 'member_join')
            storage.conversation_event(conversation['id'], '甲离开了', 'member_leave')
            storage.db.close()
            observed = []

            async def stream(_provider, messages, _tools):
                observed.extend(messages)
                yield {'choices': [{'delta': {'content': '答复'}, 'finish_reason': 'stop'}]}

            with TestClient(create_app(Path(folder), 'test', ROOT, sys.executable)) as client, patch.object(Provider, 'stream', stream):
                endpoint = f"/conversations/{conversation['id']}/messages/delete"
                self.assertEqual(client.post(endpoint, json={'turn_ids': [user]}).status_code, 401)
                for invalid in [[], ['foreign'], [first['message_id']]]:
                    self.assertIn(client.post(endpoint, headers=headers, json={'turn_ids': invalid}).status_code, [400, 422])
                page = client.get(f"/conversations/{conversation['id']}/messages", headers=headers).json()
                self.assertEqual(len(page['items']), 2)
                settings = client.get('/settings', headers=headers).json()
                profile = settings['connections'][0]
                profile['model'] = 'mock'
                client.put('/connections/default', headers=headers, json={'connection': profile, 'api_key': 'key', 'encrypted_api_key': 'synthetic'})
                persona = settings['default_persona_id']
                self.assertEqual(client.put(f"/conversations/{conversation['id']}/persona", headers=headers, json={'persona_ids': [persona]}).status_code, 200)
                response = client.post('/runs', headers=headers, json={'conversation_id': conversation['id'], 'text': '新的问题'})
                self.assertEqual(response.status_code, 200, response.text)
                run = response.json()
                client.get(f"/runs/{run['id']}/events", headers=headers)
                self.assertFalse(any('阿七来了' in item['content'] or '甲离开了' in item['content'] for item in observed))
                response = client.post(endpoint, headers=headers, json={'turn_ids': [user]})
                self.assertEqual(response.status_code, 200, response.text)
                page = client.get(f"/conversations/{conversation['id']}/messages", headers=headers).json()
                self.assertEqual(page['items'][0]['content'], '新的问题')
