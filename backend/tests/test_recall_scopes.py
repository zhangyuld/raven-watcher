"""Full-word query planning and persona boundaries before vectors, traversal and tools."""
import json
import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import patch
from app.contracts import PersonaProfile, RunInput
from app.infrastructure.storage import Storage
from app.modules.settings.service import SettingsService
from app.modules.cognition.service import CognitionService
from app.modules.cognition.scopes import RecallScopes
from app.modules.cognition.scope_management import ScopeManagement
from app.modules.cognition.retention import GraphRetention
from app.modules.cognition.recall import meaningful_terms, understand, graph_candidates
from app.modules.cognition.admission import Admission
from app.modules.cognition.contracts import Candidates
from app.modules.knowledge.contracts import EmbeddingInput, LibraryInput
from app.modules.knowledge.documents import search_terms
from app.modules.knowledge.service import KnowledgeService
from app.modules.runs.service import RunManager, ActiveRun
from app.modules.tools.service import ToolRegistry
from app.modules.skills.service import SkillRegistry
from app.modules.providers.client import Provider


async def vectors(_profile, _key, _model, texts, dimension=0):
    """Identical semantic scores deliberately stress persona and full-name filters."""
    return [[1., 0., 0.] for _ in texts]


class RecallScopesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.storage = Storage(Path(self.temp.name))
        self.settings = SettingsService(self.storage)
        config = self.settings.get(); config.personas = [PersonaProfile(id='a', name='阿七'), PersonaProfile(id='b', name='小朱')]; config.default_persona_id = 'a'
        self.storage.save_document('settings', config.model_dump())
        self.cognition = CognitionService(self.storage, self.settings, lambda: {})
        self.knowledge = KnowledgeService(self.storage, self.settings, lambda: {'default': 'test'})
        self.repo = self.cognition.repo; self.management = ScopeManagement(self.cognition)
        self.embedding = patch('app.modules.knowledge.service.embed', vectors); self.embedding.start()
        await self.knowledge.save_config(EmbeddingInput(connection_id='default', model='embed', consent=True))
        self.library = self.knowledge.save_library(LibraryInput(name='测试资料', is_default=True))
        self.chat = self.storage.create_conversation('检索测试'); view = self.storage.create_run(self.chat['id'], '问题', {})
        self.storage.set_conversation_persona(self.chat['id'], 'a')
        self.message = view['message_id']

    async def asyncTearDown(self):
        await self.knowledge.close(); await self.cognition.close(); self.embedding.stop(); self.storage.db.close(); self.temp.cleanup()

    async def test_entity_edit_updates_scope_and_endpoint_projection(self):
        """Scoped duplicate checks, rollback and picker projections use the saved ownership."""
        fields = {'name': '同名实体', 'entity_type': '人物'}
        shared = self.repo.save('entity', fields)
        private = self.repo.save('entity', fields, scope_owners=['a'])
        with self.assertRaisesRegex(ValueError, '同名同类型'):
            self.repo.save('entity', fields, private['id'], scope_owners=[])
        self.assertEqual(self.repo.get(private['id'], 'entity')['scope_owners'], ['a'])
        edge = self.repo.save('relation', {'subject_id': private['id'], 'object_id': shared['id'], 'predicate': '认识'})
        self.repo.save('entity', fields, private['id'], scope_owners=['b'])
        self.assertEqual(self.repo.get(edge['id'], 'relation')['subject_entity']['scope_owners'], ['b'])
        self.assertEqual(self.repo.list('entity', owner_scope='persona:b')['items'][0]['id'], private['id'])
        self.assertFalse(self.repo.scopes.visible('entity', private['id'], 'a'))

    async def document(self, name, text):
        result = self.knowledge.import_file(self.library['id'], name, text.encode())
        await self.knowledge.tasks[result['job']['id']]
        return result['job']['document_id']

    def source(self, owner, text):
        chat = self.storage.create_conversation('原始对话')
        self.storage.create_run(chat['id'], text, {})
        row = self.storage.db.execute("SELECT id FROM messages WHERE conversation_id=? AND role='user'", (chat['id'],)).fetchone()
        with self.storage.db:
            self.storage.db.execute('UPDATE messages SET memory_personas=? WHERE id=?', (json.dumps([owner]), row[0]))
        return self.repo.source('message', row[0])

    def entity(self, name, owner):
        item = self.repo.save('entity', {'name': name, 'entity_type': '人物', 'aliases': []}, source=self.source(owner, name + '的独立事实'))
        self.repo.review('entity', item['id'], 'confirm')
        return self.repo.get(item['id'], 'entity')

    async def test_name_not_split_and_single_character_tools_do_not_search(self):
        self.assertEqual(meaningful_terms('我要查找希灵'), ['希灵'])
        self.assertTrue(all(len(term) >= 2 for term in search_terms('希灵帝国')))
        self.assertEqual(understand('希灵帝国', [], [{'name': '希灵', 'aliases': []}, {'name': '希灵帝国', 'aliases': []}]).entities, ('希灵帝国',))
        exact = await self.document('希灵.md', '希灵帝国的资料。')
        await self.document('碎片.md', '希是一种字；灵也是一种字；二者不组成原词。')
        result = await self.knowledge.search('我要查找希灵', [self.library['id']], self.message, persona_id='a')
        self.assertEqual([item['citation']['document_id'] for item in result['results']], [exact])
        for query in ['希', '灵', '希 灵']:
            self.assertFalse((await self.knowledge.search(query, [self.library['id']], self.message, persona_id='a'))['results'])

    async def test_library_default_document_override_and_unknown_exclusion(self):
        a = await self.document('a.md', '希灵阿七专属资料。')
        b = await self.document('b.md', '希灵小朱专属资料。')
        shared = await self.document('shared.md', '希灵通用资料。')
        self.management.assign('library', [self.library['id']], ['a'])
        self.management.assign('document', [b], ['b'])
        self.management.assign('document', [shared], [])
        for owner, expected in [('a', {a, shared}), ('b', {b, shared})]:
            result = await self.knowledge.search('希灵', [self.library['id']], self.message, persona_id=owner)
            self.assertEqual({item['citation']['document_id'] for item in result['results']}, expected)
        self.management.assign('document', [a], None)
        self.assertFalse(self.repo.scopes.visible('document', a, 'a'))
        self.management.assign('document', [b], None, inherit=True)
        self.assertTrue(self.repo.scopes.visible('document', b, 'a'))
        self.assertFalse(self.repo.scopes.visible('document', b, 'b'))

    async def test_graph_endpoints_and_explicit_search_cannot_cross_owner(self):
        a, b = self.entity('阿七', 'a'), self.entity('小朱', 'b')
        edge = self.repo.save('relation', {'subject_id': a['id'], 'predicate': '认识', 'object_id': b['id']})
        plan = understand('阿七认识小朱吗？', [], self.repo.all('entity'))
        candidates = graph_candidates(self.repo, plan, persona_id='a')
        self.assertEqual({item['fact']['id'] for item in candidates}, {a['id']})
        self.assertFalse(self.cognition.search('graph', self.message, '小朱', persona_id='a')['results'])
        self.assertFalse(any(item['fact']['id'] == edge['id'] for item in self.cognition.search('graph', self.message, '阿七', persona_id='a')['results']))

    async def test_legacy_backfill_requires_preview_and_explicit_confirmation(self):
        entity = self.entity('希灵', 'a')
        GraphRetention(self.repo).set('entity', entity['id'], True)
        with self.storage.db:
            self.storage.db.execute('DELETE FROM recall_scopes WHERE kind=? AND identity=?', ('entity', entity['id']))
        self.assertFalse(self.repo.scopes.visible('entity', entity['id'], 'a'))
        preview = self.management.preview()
        self.assertEqual(preview['items'][0]['owners'], ['a'])
        self.assertFalse(self.repo.scopes.visible('entity', entity['id'], 'a'))
        self.management.confirm(preview['preview_id'])
        self.assertTrue(self.repo.scopes.visible('entity', entity['id'], 'a'))
        self.assertFalse(self.repo.scopes.visible('entity', entity['id'], 'b'))

    async def test_same_names_from_two_personas_do_not_merge_during_extraction(self):
        first = self.entity('共同名称', 'a')
        source = self.source('b', '共同名称的独立事实')
        batch = Candidates.model_validate({'entities': [{'name': '共同名称', 'entity_type': '人物', 'aliases': [], 'quote': '共同名称'}]})
        with self.repo.transaction(): Admission(self.repo, source).publish('graph', batch)
        entities = [item for item in self.repo.all('entity') if item['name'] == '共同名称']
        self.assertEqual(len(entities), 2)
        second = next(item for item in entities if item['id'] != first['id'])
        self.assertTrue(self.repo.scopes.visible('entity', second['id'], 'b'))
        self.assertFalse(self.repo.scopes.visible('entity', second['id'], 'a'))
        with self.assertRaises(ValueError): self.repo.merge(first['id'], second['id'])

    async def test_model_tools_use_the_captured_persona_not_query_text(self):
        root = Path(__file__).resolve().parents[2]
        manager = RunManager(self.storage, ToolRegistry(Path(self.temp.name)/'tools', root/'tools/runner.py', sys.executable), SkillRegistry([root/'skills'], self.storage), self.knowledge, self.cognition)
        self.entity('小朱私人秘密', 'b')
        private = await self.document('private.md', '希灵小朱专属密码不能共享。')
        own = await self.document('own.md', '希灵阿七专属说明。')
        self.management.assign('document', [private], ['b']); self.management.assign('document', [own], ['a'])
        observed = []
        async def stream(_provider, messages, _schemas):
            observed.append(json.dumps(messages, ensure_ascii=False))
            if messages[-1]['role'] != 'tool':
                calls = [{'index': 0, 'id': 'graph', 'type': 'function', 'function': {'name': 'graph_search', 'arguments': '{"query":"小朱私人秘密"}'}}, {'index': 1, 'id': 'knowledge', 'type': 'function', 'function': {'name': 'knowledge_search', 'arguments': '{"query":"希灵"}'}}]
                yield {'choices': [{'delta': {'tool_calls': calls}, 'finish_reason': 'tool_calls'}]}
            else:
                yield {'choices': [{'delta': {'content': '已完成'}, 'finish_reason': 'stop'}]}
        config = self.settings.get(); config.connection.model = 'chat'; config.tools_enabled = False
        try:
            with patch.object(Provider, 'stream', stream):
                view = manager.create(RunInput(conversation_id=self.chat['id'], text='查找希灵'), config, 'key')
                await manager.runs[view['id']].task
            self.assertEqual(manager.runs[view['id']].view['status'], 'completed')
            self.assertIn('希灵阿七专属说明', observed[0])
            self.assertNotIn('小朱专属密码', ''.join(observed))
            tool_results = next(json.loads(batch) for batch in observed if any(item['role'] == 'tool' for item in json.loads(batch)))
            graph_result = next(item for item in tool_results if item['role'] == 'tool')
            self.assertFalse(json.loads(graph_result['content'])['results'])
        finally:
            await manager.close()

    @patch('app.features.MULTI_PERSONA_DISCUSSION_ENABLED', True)
    async def test_multimember_knowledge_does_not_reuse_another_personas_cache(self):
        root = Path(__file__).resolve().parents[2]
        manager = RunManager(self.storage, ToolRegistry(Path(self.temp.name)/'tools', root/'tools/runner.py', sys.executable), SkillRegistry([root/'skills'], self.storage), self.knowledge, self.cognition)
        a = await self.document('a.md', '希灵阿七专属信息。'); b = await self.document('b.md', '希灵小朱专属信息。')
        self.management.assign('document', [a], ['a']); self.management.assign('document', [b], ['b'])
        with self.storage.db: self.storage.db.execute('UPDATE conversations SET persona_ids=? WHERE id=?', (json.dumps(['a', 'b']), self.chat['id']))
        outputs = []
        try:
            for owner in ['a', 'b']:
                view = self.storage.create_run(self.chat['id'], '希灵', {})
                source = self.storage.db.execute("SELECT id FROM messages WHERE conversation_id=? AND role='user' ORDER BY rowid DESC LIMIT 1", (self.chat['id'],)).fetchone()[0]
                run = ActiveRun(view=view, conversation_id=self.chat['id'], source_id=source, group_id='scoped-discussion')
                messages = [{'role': 'system', 'content': ''}]
                await manager.automatic_recall(run, {'use_graph': False}, messages, [self.library['id']], owner, lambda _event: None, understand('希灵', [], []))
                outputs.append(messages[0]['content'])
            self.assertIn('阿七专属', outputs[0]); self.assertNotIn('小朱专属', outputs[0])
            self.assertIn('小朱专属', outputs[1]); self.assertNotIn('阿七专属', outputs[1])
        finally:
            await manager.close()
