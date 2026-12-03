"""Automatic, source-backed recall without depending on model tool selection."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from fastapi import FastAPI
import httpx

from app.contracts import RunInput
from app.infrastructure.storage import Storage
from app.modules.cognition.recall import graph_candidates, similar, understand
from app.modules.cognition.retrieval_debug import retrieval_debug_router
from app.modules.cognition.graph_ranking import rank_graph
from app.modules.cognition.service import CognitionService
from app.modules.knowledge.service import KnowledgeService
from app.modules.memory.service import MemoryService
from app.modules.providers.client import Provider
from app.modules.prompts.service import HISTORY_BUDGET, build_messages
from app.modules.runs.service import ActiveRun, RunManager
from app.modules.settings.service import SettingsService
from app.modules.skills.service import SkillRegistry
from app.modules.tools.service import ToolRegistry

ROOT = Path(__file__).resolve().parents[2]


class AutomaticRecallTests(unittest.IsolatedAsyncioTestCase):
    """Exercise real persisted facts and the final prompt received by the provider."""

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp.name))
        self.settings = SettingsService(self.storage)
        self.storage.save_document('cognition', {'automatic_memory': False, 'automatic_graph': False})
        self.knowledge = KnowledgeService(self.storage, self.settings, lambda: {})
        self.cognition = CognitionService(self.storage, self.settings, lambda: {})
        self.memory = MemoryService(self.cognition, self.knowledge)
        self.manager = RunManager(self.storage, ToolRegistry(Path(self.temp.name) / 'tools', ROOT / 'tools/runner.py', sys.executable), SkillRegistry([ROOT / 'skills'], self.storage), self.knowledge, self.cognition)
        self.conversation = self.storage.create_conversation('自动召回')
        self.repo = self.cognition.repo
        self.a = self.repo.save('entity', {'name': '阿七', 'entity_type': '人物', 'aliases': ['七姐']})
        self.b = self.repo.save('entity', {'name': '小朱', 'entity_type': '人物', 'aliases': []})
        self.repo.save('relation', {'subject_id': self.a['id'], 'predicate': '朋友', 'object_id': self.b['id']})
        self.repo.save('memory', {'category': '偏好', 'key': '饮料', 'content': '阿七喜欢黑咖啡'})

    async def asyncTearDown(self):
        await self.manager.close(); await self.cognition.close(); await self.memory.close(); await self.knowledge.close()
        self.storage.db.close(); self.temp.cleanup()

    async def reply(self, question, **options):
        """Capture the model input without invoking a retrieval tool."""
        inputs = []
        async def stream(_provider, messages, _schemas):
            inputs.append(messages)
            yield {'choices': [{'delta': {'content': '回答'}, 'finish_reason': 'stop'}]}
        settings = self.settings.get(); settings.connection.model = 'chat'; settings.tools_enabled = False
        with patch.object(Provider, 'stream', stream):
            view = self.manager.create(RunInput(conversation_id=self.conversation['id'], text=question, **options), settings, 'key')
            await self.manager.runs[view['id']].task
        self.assertEqual(self.manager.runs[view['id']].view['status'], 'completed')
        return json.dumps(inputs, ensure_ascii=False), self.storage.messages(self.conversation['id'])[-1]

    async def test_graph_and_memory_are_automatic_and_scoped(self):
        text, reply = await self.reply('七姐喜欢什么饮料？她和小朱是什么关系？')
        self.assertIn('黑咖啡', text)
        self.assertIn('阿七 —朋友→ 小朱', text)
        self.assertTrue(any(item['kind'] == 'graph' for item in reply['citations']))
        off, _ = await self.reply('七姐和小朱是什么关系？', use_graph=False, use_memory=False)
        self.assertNotIn('自动召回的图谱证据', off)
        self.assertNotIn('跨会话记忆（', off)
        self.storage.db.execute('UPDATE conversations SET memory_enabled=0 WHERE id=?', (self.conversation['id'],)); self.storage.db.commit()
        disabled, _ = await self.reply('七姐和小朱是什么关系？')
        self.assertNotIn('自动召回的图谱证据', disabled)

    async def test_first_turn_after_model_switch_sends_persona_history_and_recalled_graph(self):
        """Inspect the actual Chat Completions payload produced after switching models."""
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            chunk = {'choices': [{'delta': {'content': '保留先前对话的回复'}, 'finish_reason': 'stop'}]}
            return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

        def client(provider):
            return httpx.AsyncClient(base_url=provider.connection.base_url + '/', transport=httpx.MockTransport(respond))

        settings = self.settings.get()
        settings.persona.assistant_name = '审查员'
        settings.persona.instructions = '使用当前人格约定的称呼'
        settings.general_prompt = '先给出结论'
        settings.connection.model = 'model-before'
        previous = '七姐和小朱是什么关系？'
        with patch.object(Provider, 'client', client):
            first = self.manager.create(RunInput(conversation_id=self.conversation['id'], text=previous,
                                                 use_graph=False), settings, 'key')
            await self.manager.runs[first['id']].task
            settings.connection.model = 'model-after'
            for request in ('继续刚才的', '再展开一点'):
                view = self.manager.create(RunInput(conversation_id=self.conversation['id'], text=request), settings, 'key')
                await self.manager.runs[view['id']].task
        replies = [item for item in requests if item.get('stream')
                   and '使用当前人格约定的称呼' in item['messages'][0]['content']]
        self.assertEqual(len(replies), 3, [(item["model"], item["messages"][-1]["content"][:100]) for item in replies])
        before, switched, subsequent = replies
        self.assertEqual([before['model'], switched['model'], subsequent['model']], ['model-before', 'model-after', 'model-after'])
        self.assertEqual([item['content'] for item in switched['messages'][1:]], [previous, '保留先前对话的回复', '继续刚才的'])
        system = switched['messages'][0]['content']
        for excerpt in ('审查员', '使用当前人格约定的称呼', '先给出结论', '自动召回', '阿七 —朋友→ 小朱', '切换模型后的续接'):
            self.assertIn(excerpt, system)
        self.assertNotIn('切换模型后的续接', subsequent['messages'][0]['content'])

    async def test_over_budget_handoff_preserves_older_excerpts_and_recent_originals(self):
        """Keep bounded, grounded history even when a preceding reply is very large."""
        settings = self.settings.get()
        history = [
            {'role': 'user', 'status': 'completed', 'content': '早期决定：保存审查结果'},
            {'role': 'assistant', 'status': 'completed', 'content': '较长的回复开头 ' + '甲' * HISTORY_BUDGET + ' 较长的回复结论'},
            {'role': 'user', 'status': 'completed', 'content': '最近的完整问题'},
            {'role': 'assistant', 'status': 'completed', 'content': '最近的完整答案'},
            {'role': 'user', 'status': 'completed', 'content': '继续刚才的'},
        ]
        result = build_messages(settings, history, '', handoff_title='切换测试')
        self.assertLessEqual(sum(len(item['content']) for item in result), HISTORY_BUDGET)
        self.assertIn('早期决定：保存审查结果', result[0]['content'])
        self.assertIn('较长的回复结论', result[0]['content'])
        self.assertEqual([item['content'] for item in result[1:]], ['最近的完整问题', '最近的完整答案', '继续刚才的'])

    async def test_diagnostic_endpoint_excludes_private_data_and_never_writes(self):
        """Exercise real graph and memory selectors through the diagnostic route."""
        hidden = self.repo.save('entity', {'name': '私有人物', 'entity_type': '人物', 'aliases': []})
        with self.storage.db:
            self.repo.scopes.write('entity', hidden['id'], ['other-persona'])
        self.repo.save('memory', {'category': '偏好', 'key': '私有饮料', 'content': '不应返回的正文', 'persona_id': 'other-persona'})
        app = FastAPI()
        app.include_router(retrieval_debug_router(self.settings, self.cognition, self.knowledge, self.memory))
        owner = self.settings.get().default_persona_id
        before = self.storage.db.total_changes
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            async def report(domain, question):
                response = await client.post('/retrieval/test', json={'domain': domain, 'persona_id': owner, 'question': question})
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()
            graph = await report('graph', '七姐和小朱是什么关系？')
            self.assertIn('阿七 —朋友→ 小朱', [hit['title'] for hit in graph['hits']])
            self.assertEqual(graph['counts']['entity_scope'], 1)
            self.assertNotIn('私有人物', json.dumps(graph, ensure_ascii=False))
            memory = await report('memory', '阿七喜欢什么饮料？')
            self.assertTrue(any('黑咖啡' in hit['text'] for hit in memory['hits']))
            self.assertEqual(memory['counts']['memory_scope'], 1)
            self.assertNotIn('私有饮料', json.dumps(memory, ensure_ascii=False))
            knowledge = await report('knowledge', '渡鸦资料')
            self.assertIn('Embedding', knowledge['notices'][0])
        self.assertEqual(self.storage.db.total_changes, before)

    async def test_outfit_needs_evidence_and_broad_queries_keep_neighbors(self):
        """Matching the person or an item of clothing alone is insufficient."""
        def link(predicate, name, note=''):
            target = self.repo.save('entity', {'name': name, 'entity_type': '物品', 'aliases': []})
            return self.repo.save('relation', {'subject_id': self.a['id'], 'predicate': predicate, 'object_id': target['id'], 'note': note})['id']

        torn = link('撕开', '丝袜')
        coat = link('穿', '黑色风衣')
        style = link('偏好', '简约风格', '穿衣风格以简约为主')
        nodes = self.repo.all('entity')
        targeted = understand('阿七的穿搭', [], nodes)
        self.assertEqual(targeted.topics, ('穿搭',))
        self.assertEqual({item['fact']['id'] for item in graph_candidates(self.repo, targeted)}, {coat, style})
        broad = understand('阿七有哪些关系？', [], nodes)
        self.assertFalse(broad.topics)
        self.assertIn(torn, {item['fact']['id'] for item in graph_candidates(self.repo, broad)})

    async def test_graph_ranking_opt_in_and_saved_judgment(self):
        """Only eligible facts reach Embedding and saved expectations do not change results."""
        coat = self.repo.save('entity', {'name': '黑色风衣', 'entity_type': '物品', 'aliases': []})
        relation = self.repo.save('relation', {'subject_id': self.a['id'], 'predicate': '穿', 'object_id': coat['id']})
        plan = understand('阿七的穿搭', [], self.repo.all('entity'))
        owner = self.settings.get().default_persona_id
        config = {'model': 'test', 'dimension': 2, 'fingerprint': 'test'}
        with patch.object(self.knowledge, 'current_config', return_value=config), patch.object(self.knowledge, 'connection', return_value=(None, 'key')), patch('app.modules.cognition.graph_ranking.embed', return_value=[[1, 0], [1, 0]]) as provider:
            local, _ = await rank_graph(self.repo, self.knowledge, plan, owner)
            provider.assert_not_called()
            self.storage.save_document('graph_retrieval_options', {'embedding': True})
            ranked, _ = await rank_graph(self.repo, self.knowledge, plan, owner)
            self.assertGreater(ranked[0]['score'], local[0]['score'])
            self.assertEqual(len(provider.call_args.args[3]), 2)
            self.assertNotIn('朋友', str(provider.call_args.args[3]))
        self.storage.save_document('graph_retrieval_options', {'embedding': False})
        app = FastAPI()
        app.include_router(retrieval_debug_router(self.settings, self.cognition, self.knowledge, self.memory))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            example = {'persona_id': owner, 'question': plan.original, 'relation_id': relation['id'], 'expected': False}
            response = await client.put('/retrieval/graph/example', json=example)
            self.assertEqual(response.status_code, 200, response.text)
            report = await client.post('/retrieval/test', json={'domain': 'graph', 'persona_id': owner, 'question': plan.original})
            self.assertEqual(report.status_code, 200, report.text)
            self.assertEqual(report.json()['checks'][0]['returned'], True)
            self.assertEqual(report.json()['checks'][0]['expected'], False)
            mark = {**example, 'action': 'exclude'}
            response = await client.put('/retrieval/graph/mark', json=mark)
            self.assertEqual(response.status_code, 200, response.text)
            query = {'domain': 'graph', 'persona_id': owner, 'question': plan.original}
            self.assertFalse((await client.post('/retrieval/test', json=query)).json()['hits'])
            ranked, _ = await rank_graph(self.repo, self.knowledge, plan, owner)
            self.assertFalse(ranked)
            other = understand('阿七有哪些关系？', [], self.repo.all('entity'))
            self.assertIn(relation['id'], {item['fact']['id'] for item in graph_candidates(self.repo, other, persona_id=owner)})
            response = await client.put('/retrieval/graph/mark', json={**mark, 'action': 'clear'})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue((await client.post('/retrieval/test', json=query)).json()['hits'])
            unrelated = next(item for item in self.repo.all('relation') if item['predicate'] == '朋友')
            response = await client.put('/retrieval/graph/mark', json={**mark, 'relation_id': unrelated['id'], 'action': 'prefer'})
            self.assertEqual(response.status_code, 200, response.text)
            ranked, _ = await rank_graph(self.repo, self.knowledge, plan, owner)
            self.assertEqual(ranked[0]['fact']['id'], unrelated['id'])
            broad_query = '阿七有哪些关系？'
            response = await client.put('/retrieval/graph/mark', json={**mark, 'question': broad_query, 'action': 'demote'})
            self.assertEqual(response.status_code, 200, response.text)
            broad = understand(broad_query, [], self.repo.all('entity'))
            ranked, _ = await rank_graph(self.repo, self.knowledge, broad, owner)
            self.assertEqual(ranked[-1]['fact']['id'], relation['id'])

    async def test_pronouns_and_unrelated_queries(self):
        entities = self.repo.all('entity')
        plan = understand('她和小朱是什么关系？', ['我想聊聊七姐'], entities)
        self.assertEqual(set(plan.entities), {'阿七', '小朱'})
        self.assertIn('graph', plan.intents)
        self.assertEqual(len(graph_candidates(self.repo, plan)), 3)
        unrelated = understand('今天外面天气怎么样？', [], entities)
        self.assertEqual(graph_candidates(self.repo, unrelated), [])
        text = await self.memory.context('', self.conversation['id'], '今天外面天气怎么样', 'unrelated')
        self.assertEqual(text, '')
        self.assertTrue(similar('阿七 喜欢 咖啡', '阿七喜欢咖啡'))
        self.assertFalse(similar('阿七喜欢咖啡' * 20, '阿七喜欢咖啡' * 19 + '阿七不喜欢咖啡'))

    @patch('app.features.MULTI_PERSONA_DISCUSSION_ENABLED', True)
    async def test_discussion_evidence_is_bounded_and_deduplicated(self):
        """Repeated participants share a budget without repeating the same graph facts."""
        with self.storage.db:
            self.storage.db.execute('UPDATE conversations SET persona_ids=? WHERE id=?', (json.dumps(['a', 'b', 'c']), self.conversation['id']))
        view = self.storage.create_run(self.conversation['id'], '阿七和小朱是什么关系？', {})
        source = self.storage.db.execute("SELECT id FROM messages WHERE conversation_id=? AND role='user' ORDER BY rowid DESC LIMIT 1", (self.conversation['id'],)).fetchone()[0]
        plan = understand('阿七和小朱是什么关系？', [], self.repo.all('entity'))
        outputs = []
        for owner in ['a', 'b', 'c']:
            messages = [{'role': 'system', 'content': ''}]
            run = ActiveRun(view=view, conversation_id=self.conversation['id'], source_id=source, group_id='discussion')
            await self.manager.automatic_recall(run, {}, messages, [], owner, lambda _event: None, plan)
            outputs.append(messages[0]['content'])
        self.assertIn('阿七 —朋友→ 小朱', outputs[0])
        self.assertTrue(outputs[1]); self.assertTrue(outputs[2])  # Each persona receives its own bounded shared evidence.
        ledger = self.manager.recall_ledgers['discussion']
        self.assertLessEqual(ledger['spent'], 4800)
        self.assertTrue(all(amount <= 1600 for amount in ledger['owners'].values()))

