"""RAG regression tests with real parsers/SQLite indexes and deterministic provider boundaries."""

import asyncio
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
import httpx
from docx import Document as WordDocument
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from fastapi.testclient import TestClient
from app.main import create_app
from app.contracts import ConnectionProfile, RunInput
from app.infrastructure.storage import Storage
from app.modules.settings.service import SettingsService
from app.modules.knowledge.contracts import EmbeddingInput, LibraryInput
from app.modules.knowledge.documents import parse_document, split_sections, search_terms
from app.modules.knowledge.embedding import embed
from app.modules.knowledge.service import KnowledgeService
from app.modules.providers.client import Provider
from app.modules.tools.service import ToolRegistry
from app.modules.skills.service import SkillRegistry
from app.modules.runs.service import RunManager

ROOT = Path(__file__).resolve().parents[2]


async def vectors(_profile, _key, _model, texts, dimension=0):
    """Make unrelated source topics orthogonal for deterministic hybrid retrieval tests."""
    return [[1., 0., 0.] if '渡鸦' in text or 'Raven' in text else [0., 1., 0.] for text in texts]


class KnowledgeTests(unittest.IsolatedAsyncioTestCase):
    """Exercise durable indexing, Chinese retrieval, atomic replacement and provenance."""

    async def asyncSetUp(self):
        """Create an isolated database with an existing encrypted-connection identity."""
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp.name))
        self.preferences = SettingsService(self.storage)
        self.service = KnowledgeService(self.storage, self.preferences, lambda: {"default": "test-secret"})
        self.mock = patch('app.modules.knowledge.service.embed', vectors)
        self.mock.start()
        await self.service.save_config(EmbeddingInput(connection_id='default', model='embed-3', consent=True))
        self.library = self.service.save_library(LibraryInput(name='项目资料', is_default=True))
        self.conversation = self.storage.create_conversation('RAG 测试')
        self.message = self.storage.create_run(self.conversation['id'], '问题', {})['message_id']

    async def asyncTearDown(self):
        """Drain asynchronous work before releasing the database and temp directory."""
        await self.service.close()
        self.mock.stop()
        self.storage.db.close()
        self.temp.cleanup()

    async def imported(self, text='渡鸦项目使用 Vue3 和 LangGraph。', filename='项目.md', library=None):
        """Import and await its actual publication task."""
        result = self.service.import_file((library or self.library)['id'], filename, text.encode())
        await self.service.tasks[result['job']['id']]
        self.assertEqual(self.service.repo.job(result['job']['id'])['status'], 'completed')
        return self.service.repo.document(result['job']['document_id'])

    async def test_diagnostic_preserves_chat_ranking_without_writing_citations(self):
        from app.modules.cognition.recall import RecallTrace

        await self.imported()
        hidden = await self.imported(text='渡鸦私有正文', filename='私有资料.md')
        with self.storage.db:
            self.service.repo.scopes.write('document', hidden['id'], ['another-persona'])
        trace = RecallTrace()
        before = self.storage.db.total_changes
        report = await self.service.search('渡鸦', [self.library['id']], None, 3, trace=trace)
        self.assertEqual(self.storage.db.total_changes, before)
        self.assertEqual(trace.counts['document_scope'], 1)
        self.assertNotIn('私有资料', json.dumps(report, ensure_ascii=False))
        chat = await self.service.search('渡鸦', [self.library['id']], self.message, 3)
        self.assertTrue(report['results'])
        self.assertEqual([hit['score'] for hit in report['results']], [hit['score'] for hit in chat['results']])
        identity = report['results'][0]['id']
        self.storage.save_document('knowledge_retrieval_marks', {'items': [
            {'item_id': identity, 'persona_id': '', 'question': '渡鸦', 'action': 'exclude'},
        ]})
        excluded = await self.service.search('渡鸦', [self.library['id']], self.message, 3)
        self.assertFalse(excluded['results'])
        unrelated = await self.service.search('渡鸦', [self.library['id']], None, 3, mark_question='其他问题')
        self.assertEqual(unrelated['results'][0]['id'], identity)

    async def test_job_visibility_and_dismissal_preserve_index(self):
        """Terminal history ages by finish time, while dismissal never removes sources or vectors."""
        document = await self.imported()
        job = self.service.jobs(self.library['id'])[0]
        self.assertTrue(job['finished_at'])
        self.service.dismiss_job(job['id'])
        self.assertFalse(self.service.jobs(self.library['id']))
        self.assertEqual(self.service.repo.document(document['id'])['active_version'], document['active_version'])
        self.assertTrue(self.service.repo.preview(document['id'])['available'])
        self.assertEqual(self.service.repo.job(job['id'])['status'], 'completed')
        self.assertTrue(self.service.db.execute('SELECT embedding FROM knowledge_chunks WHERE document_id=?', (document['id'],)).fetchone()[0])

    async def test_old_active_jobs_are_not_hidden_by_terminal_history(self):
        """Keep old in-progress jobs and recently finished long jobs, exclude old terminal records."""
        document = await self.imported()
        job = self.service.jobs(self.library['id'])[0]
        self.service.db.execute("UPDATE knowledge_jobs SET created_at='2000-01-01T00:00:00+00:00' WHERE id=?", (job['id'],))
        self.assertEqual(len(self.service.jobs(self.library['id'])), 1)
        self.service.db.execute("UPDATE knowledge_jobs SET finished_at='2000-01-01T00:00:00+00:00' WHERE id=?", (job['id'],))
        self.assertFalse(self.service.jobs(self.library['id']))
        self.service.db.execute("UPDATE knowledge_jobs SET status='running' WHERE id=?", (job['id'],))
        self.assertEqual(len(self.service.jobs(self.library['id'])), 1)
        with self.assertRaises(ValueError):
            self.service.dismiss_job(job['id'])

    async def test_hybrid_scope_preview_duplicate_and_delete(self):
        """Retrieve Chinese evidence, respect scope and invalidate references after deletion."""
        document = await self.imported()
        other = self.service.save_library(LibraryInput(name='隔离资料'))
        await self.imported('渡鸦的私密隔离信息', library=other)
        duplicate = self.service.import_file(self.library['id'], '另一名字.txt', '渡鸦项目使用 Vue3 和 LangGraph。'.encode())
        self.assertTrue(duplicate['duplicate'])
        self.assertEqual(self.service.scope(None), [self.library['id']])
        self.assertEqual(self.service.scope([]), [])
        result = await self.service.search('渡鸦使用什么框架', [self.library['id']], self.message)
        self.assertEqual(len(result['results']), 1)
        citation = result['results'][0]['citation']
        self.assertIn('Vue3', result['results'][0]['text'])
        self.assertEqual(citation['label'], 'K1')
        self.assertTrue(self.service.repo.citation(citation['id'])['available'])
        self.assertIn('Vue3', self.service.repo.preview(document['id'])['sections'][0]['text'])
        again = await self.service.search('渡鸦', [self.library['id']], self.message)
        self.assertEqual(again['results'][0]['citation']['id'], citation['id'])
        self.assertEqual(len(self.storage.messages(self.conversation['id'])[-1]['citations']), 1)
        self.assertEqual((await self.service.search('Vue3', [self.library['id']], self.message))['results'][0]['citation']['document_id'], document['id'], 'Keyword retrieval works even when semantic vectors are orthogonal')
        self.assertEqual((await self.service.search('Raven', [self.library['id']], self.message))['results'][0]['citation']['document_id'], document['id'], 'Semantic retrieval works without any lexical overlap')
        await self.service.delete_document(document['id'])
        self.assertFalse(self.service.repo.citation(citation['id'])['available'])
        self.assertEqual((await self.service.search('渡鸦', [self.library['id']], self.message))['results'], [])
        self.assertEqual(self.storage.db.execute('SELECT count(*) FROM knowledge_fts').fetchone()[0], 1)
        self.storage.delete_conversation(self.conversation['id'])
        self.assertEqual(self.storage.db.execute('SELECT count(*) FROM knowledge_citations').fetchone()[0], 0)

    async def test_citation_labels_are_unique_after_evidence_filtering(self):
        """Removing a filtered citation must not cause a later query to reuse a live label."""
        await self.imported('渡鸦使用 Vue3。', filename='first.md')
        await self.imported('渡鸦使用 LangGraph。', filename='second.md')
        await self.service.search('渡鸦', [self.library['id']], self.message)
        with self.storage.db:
            self.storage.db.execute("DELETE FROM knowledge_citations WHERE message_id=? AND label='K1'", (self.message,))
        await self.service.search('渡鸦', [self.library['id']], self.message)
        labels = [row[0] for row in self.storage.db.execute('SELECT label FROM knowledge_citations WHERE message_id=?', (self.message,))]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertIn('K2', labels)
        self.assertIn('K3', labels)

    async def test_atomic_update_failure_retry_and_old_citation(self):
        """Failed replacement leaves prior evidence active; retry swaps both indexes atomically."""
        document = await self.imported()
        original = (await self.service.search('渡鸦', [self.library['id']], self.message))['results'][0]['citation']
        with patch('app.modules.knowledge.service.embed', AsyncMock(side_effect=ValueError('向量维度错误'))):
            job = self.service.import_file(self.library['id'], '更新.txt', '渡鸦现在使用新的框架。'.encode(), document['id'])['job']
            await self.service.tasks[job['id']]
        self.assertEqual(self.service.repo.job(job['id'])['status'], 'failed')
        self.assertEqual(self.service.repo.document(document['id'])['active_version'], document['active_version'])
        self.service.retry(job['id'])
        await self.service.tasks[job['id']]
        result = await self.service.search('渡鸦', [self.library['id']], self.message)
        self.assertIn('新的框架', result['results'][0]['text'])
        self.assertIn('Vue3', self.service.repo.citation(original['id'])['sections'][0]['text'])
        self.assertEqual(self.storage.db.execute('SELECT count(*) FROM knowledge_fts').fetchone()[0], 1)

    async def test_cancel_rebuild_dimension_and_restart(self):
        """Cancellation closes upstream, incompatible spaces are excluded and interrupted work is retryable."""
        document = await self.imported()
        started, stopped = asyncio.Event(), asyncio.Event()

        async def blocked(*_args):
            """Expose an in-flight embedding request with observable cancellation."""
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        with patch('app.modules.knowledge.service.embed', blocked):
            job = self.service.rebuild(document['id'])
            await asyncio.wait_for(started.wait(), 5)
            with self.assertRaises(ValueError):
                await self.service.save_config(EmbeddingInput(connection_id='default', model='other', consent=True))
            await self.service.cancel(job['id'])
        self.assertTrue(stopped.is_set())
        self.assertEqual(self.service.repo.job(job['id'])['status'], 'cancelled')
        self.assertEqual(self.service.repo.document(document['id'])['active_version'], document['active_version'])
        await self.service.save_config(EmbeddingInput(connection_id='default', model='other', consent=True))
        self.assertTrue(self.service.documents(self.library['id'])[0]['needs_rebuild'])
        self.assertEqual((await self.service.search('渡鸦', [self.library['id']], self.message))['results'], [])
        replacement = self.service.rebuild(document['id'])
        await self.service.tasks[replacement['id']]
        self.assertFalse(self.service.documents(self.library['id'])[0]['needs_rebuild'])
        with self.assertRaisesRegex(ValueError, '更新版本'):
            self.service.retry(job['id'])
        interrupted = self.service.rebuild(document['id'])
        await self.service.cancel(interrupted['id'])
        self.storage.db.execute("UPDATE knowledge_jobs SET status='running' WHERE id=?", (interrupted['id'],))
        self.storage.db.commit()
        recovered = KnowledgeService(self.storage, self.preferences, lambda: {'default': 'test'})
        self.assertEqual(recovered.repo.job(interrupted['id'])['status'], 'interrupted')
        recovered.retry(interrupted['id'])
        await recovered.tasks[interrupted['id']]
        await recovered.close()

    async def test_consent_endpoint_change_and_no_results(self):
        """Do not send source text without consent or silently reuse edited endpoint vectors."""
        with self.assertRaises(ValueError):
            await self.service.probe(EmbeddingInput(connection_id='default', model='embed', consent=False))
        await self.imported()
        self.assertEqual((await self.service.search('完全不相关天气', [self.library['id']], self.message))['results'], [])
        settings = self.preferences.get()
        settings.connection.base_url = 'https://different.example/v1'
        self.storage.save_document('settings', settings.model_dump())
        with self.assertRaisesRegex(ValueError, '变化'):
            await self.service.search('渡鸦', [self.library['id']], self.message)
        self.assertTrue(self.service.documents(self.library['id'])[0]['needs_rebuild'])

    async def test_revoke_consent_never_sends_embedding_requests(self):
        """Persist a revoked opt-in without probing or allowing subsequent source/query transmission."""
        await self.imported()
        with patch('app.modules.knowledge.service.embed', AsyncMock(side_effect=AssertionError('No network after opt-out'))) as call:
            await self.service.save_config(EmbeddingInput(connection_id='default', model='embed-3', consent=False))
            self.assertFalse(self.service.config()['consent'])
            result = await self.service.search('渡鸦', [self.library['id']], self.message)
            self.assertTrue(result['skipped'])
            self.assertEqual(result['results'], [])
            self.assertEqual(call.await_count, 0)

    async def test_live_embedding_configuration_controls_each_turn(self):
        """Skip unconfigured RAG without requests, then advertise it on the next turn after saving."""
        await self.imported()
        saved = self.service.config()
        self.storage.save_document('knowledge_embedding', {})
        manager = RunManager(self.storage, ToolRegistry(Path(self.temp.name) / 'tools', ROOT / 'tools/runner.py', sys.executable), SkillRegistry([ROOT / 'skills'], self.storage), self.service)
        settings = self.preferences.get()
        settings.tools_enabled = False
        settings.connection.model = 'chat'
        observed = []

        async def stream(_provider, _messages, schemas):
            """Inspect the real tool list selected for each new graph run."""
            observed.append([item['function']['name'] for item in schemas])
            yield {'choices': [{'delta': {'content': '回答'}, 'finish_reason': 'stop'}]}

        with patch.object(Provider, 'stream', stream), patch('app.modules.knowledge.service.embed', AsyncMock(side_effect=AssertionError('No unconfigured requests'))) as network:
            first = manager.create(RunInput(conversation_id=self.conversation['id'], text='查询资料'), settings, 'key')
            await manager.runs[first['id']].task
            self.assertTrue((await self.service.search('资料', [self.library['id']], self.message))['skipped'])
            self.assertEqual(network.await_count, 0)
            self.storage.save_document('knowledge_embedding', saved)
            second = manager.create(RunInput(conversation_id=self.conversation['id'], text='现在已配置'), settings, 'key')
            await manager.runs[second['id']].task
            self.assertEqual(observed, [[], ['knowledge_search']])
            self.assertEqual(manager.runs[first['id']].view['status'], 'completed')
            self.storage.save_document('knowledge_embedding', {**saved, 'consent': False})
            third = manager.create(RunInput(conversation_id=self.conversation['id'], text='撤回后不检索'), settings, 'key')
            await manager.runs[third['id']].task
            self.assertEqual(observed[-1], [])
        await manager.close()

    async def test_automatic_recall_and_explicit_empty_scope(self):
        """Feed indexed evidence to the model without requiring it to request a tool."""
        await self.imported()
        manager = RunManager(self.storage, ToolRegistry(Path(self.temp.name) / 'tools', ROOT / 'tools/runner.py', sys.executable), SkillRegistry([ROOT / 'skills'], self.storage), self.service)
        settings = self.preferences.get(); settings.connection.model = 'chat'; settings.tools_enabled = False
        inputs = []
        async def stream(_provider, messages, _schemas):
            inputs.append(json.dumps(messages, ensure_ascii=False))
            yield {'choices': [{'delta': {'content': '回答'}, 'finish_reason': 'stop'}]}
        with patch.object(Provider, 'stream', stream):
            first = manager.create(RunInput(conversation_id=self.conversation['id'], text='渡鸦使用什么框架'), settings, 'secret')
            await manager.runs[first['id']].task
            self.assertIn('自动召回的知识库证据', inputs[-1])
            self.assertIn('LangGraph', inputs[-1])
            self.assertTrue(self.storage.messages(self.conversation['id'])[-1]['citations'])
            settings.connection.model = 'chat-after-switch'
            switched = manager.create(RunInput(conversation_id=self.conversation['id'], text='继续刚才的'), settings, 'secret')
            await manager.runs[switched['id']].task
            self.assertIn('自动召回的知识库证据', inputs[-1])
            self.assertIn('渡鸦使用什么框架', inputs[-1])
            second = manager.create(RunInput(conversation_id=self.conversation['id'], text='渡鸦使用什么框架', knowledge_ids=[]), settings, 'secret')
            await manager.runs[second['id']].task
            self.assertNotIn('自动召回的知识库证据', inputs[-1])
        await manager.close()

    async def test_graph_native_tool_when_general_tools_disabled(self):
        """The real LangGraph keeps run-local knowledge available across tool refreshes."""
        await self.imported()
        manager = RunManager(self.storage, ToolRegistry(Path(self.temp.name) / 'tools', ROOT / 'tools/runner.py', sys.executable), SkillRegistry([ROOT / 'skills'], self.storage), self.service)
        settings = self.preferences.get()
        settings.connection.model = 'chat'
        calls = 0

        async def stream(_provider, messages, schemas):
            """Request the native tool twice to exercise schema refresh without enabling script tools."""
            nonlocal calls
            self.assertEqual([item['function']['name'] for item in schemas], ['knowledge_search'])
            calls += 1
            if calls <= 2:
                yield {'choices': [{'delta': {'tool_calls': [{'index': 0, 'id': f'call{calls}', 'type': 'function', 'function': {'name': 'knowledge_search', 'arguments': '{"query":"渡鸦框架"}'}}]}, 'finish_reason': 'tool_calls'}]}
            else:
                self.assertIn('Vue3', messages[-1]['content'])
                yield {'choices': [{'delta': {'content': '渡鸦使用 Vue3 [K1]。'}, 'finish_reason': 'stop'}]}

        with patch.object(Provider, 'stream', stream):
            run = manager.create(RunInput(conversation_id=self.conversation['id'], text='渡鸦使用什么框架'), settings, 'secret')
            events = [event async for event in manager.events(run['id'])]
        self.assertEqual(calls, 3)
        self.assertTrue(any('citations' in event for event in events))
        message = self.storage.messages(self.conversation['id'])[-1]
        self.assertEqual(message['status'], 'completed')
        self.assertEqual(len(message['citations']), 1)
        await manager.close()


class ParserAndEmbeddingTests(unittest.IsolatedAsyncioTestCase):
    """Use actual file readers and provider schema validation."""

    async def test_real_formats_and_traceable_chunks(self):
        """Keep Markdown headings, Chinese encodings, DOCX tables and PDF page locations."""
        md = parse_document(('# 架构\n\n渡鸦使用Vue3。' * 80).encode(), '.md')
        self.assertIn('架构', md[1]['locator'])
        chunks = split_sections(md)
        self.assertTrue(all(len(chunk.page_content) <= 900 and chunk.metadata['locator'] for chunk in chunks))
        self.assertIn('渡鸦', search_terms('渡鸦使用Vue3'))
        self.assertIn('中文', parse_document('中文内容'.encode('gb18030'), '.txt')[0]['text'])
        word, buffer = WordDocument(), io.BytesIO()
        word.add_paragraph('渡鸦文档')
        word.add_table(rows=1, cols=1).cell(0, 0).text = '表格内容'
        word.save(buffer)
        self.assertIn('表格内容', parse_document(buffer.getvalue(), '.docx')[1]['text'])
        pdf, buffer = PdfWriter(), io.BytesIO()
        page = pdf.add_blank_page(width=300, height=300)
        font = pdf._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')}))
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
        content = DecodedStreamObject(); content.set_data(b'BT /F1 12 Tf 30 200 Td (Raven knowledge) Tj ET')
        page[NameObject('/Contents')] = pdf._add_object(content)
        pdf.write(buffer)
        self.assertEqual(parse_document(buffer.getvalue(), '.pdf')[0]['locator'], '第 1 页')
        scanned, buffer = PdfWriter(), io.BytesIO(); scanned.add_blank_page(width=300, height=300); scanned.write(buffer)
        with self.assertRaisesRegex(ValueError, 'OCR'):
            parse_document(buffer.getvalue(), '.pdf')

    async def test_embedding_validation_and_reordered_batch(self):
        """Sort by provider index and reject NaN, zero, wrong dimensions and protocol errors."""
        response = {'data': [{'index': 1, 'embedding': [0., 1.]}, {'index': 0, 'embedding': [1., 0.]}]}

        def client(_self):
            """Inject the transport at the HTTP boundary rather than bypassing the adapter."""
            return httpx.AsyncClient(base_url='https://embed.test/v1/', transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=response)))

        with patch.object(Provider, 'client', client):
            self.assertEqual(await embed(ConnectionProfile(), 'secret', 'embed', ['a', 'b'], 2), [[1., 0.], [0., 1.]])
            for invalid in ([0., 0.], [1.], ['bad', 1.]):
                response['data'][0]['embedding'] = invalid
                with self.assertRaises(ValueError):
                    await embed(ConnectionProfile(), 'secret', 'embed', ['a', 'b'], 2)


class KnowledgeHttpTests(unittest.TestCase):
    """Verify module authentication and multipart persistence through the real API."""

    def test_api_import_and_restart(self):
        """Import a file, observe progress and preview, then recover it across application restart."""
        with tempfile.TemporaryDirectory() as temporary, patch('app.modules.knowledge.service.embed', vectors):
            directory = Path(temporary)
            with TestClient(create_app(directory, 'token', ROOT, sys.executable)) as client:
                self.assertEqual(client.get('/knowledge/libraries').status_code, 401)
                client.headers['Authorization'] = 'Bearer token'
                client.put('/session/credential', json={'connection_id': 'default', 'api_key': 'test-key'})
                config = {'connection_id': 'default', 'model': 'embed', 'consent': True}
                self.assertEqual(client.put('/knowledge/embedding', json=config).status_code, 200)
                library = client.post('/knowledge/libraries', json={'name': '本地资料'}).json()
                job = client.post(f"/knowledge/libraries/{library['id']}/documents", files={'file': ('note.md', '渡鸦资料'.encode(), 'text/markdown')}).json()['job']
                import time
                for _ in range(100):
                    current = client.get(f"/knowledge/libraries/{library['id']}/jobs").json()[0]
                    if current['status'] == 'completed': break
                    time.sleep(.02)
                self.assertEqual(current['status'], 'completed')
                self.assertIn('渡鸦', client.get(f"/knowledge/documents/{job['document_id']}/preview").text)
                self.assertEqual(client.post(f"/knowledge/libraries/{library['id']}/documents", files={'file': ('bad.exe', b'bad')}).status_code, 400)
            with TestClient(create_app(directory, 'token2', ROOT, sys.executable)) as client:
                client.headers['Authorization'] = 'Bearer token2'
                self.assertEqual(next(item for item in client.get('/knowledge/libraries').json() if item['id'] == library['id'])['document_count'], 1)
                self.assertTrue(client.get(f"/knowledge/documents/{job['document_id']}/preview").json()['available'])
