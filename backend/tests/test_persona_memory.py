"""Persona isolation, consent, portable recovery and disposable online vector generations."""
import asyncio
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from app.contracts import RunInput, PersonaProfile
from app.infrastructure.storage import Storage
from app.main import create_app
from app.modules.settings.service import SettingsService
from app.modules.cognition.service import CognitionService
from app.modules.cognition.contracts import ExtractionInput
from app.modules.knowledge.service import KnowledgeService
from app.modules.knowledge.embedding import fingerprint
from app.modules.memory.service import MemoryService, token_cost
from app.modules.memory.archives import MemoryArchives
from app.modules.memory.contracts import RestoreInput
from app.modules.providers.client import Provider
from app.modules.runs.service import RunManager
from app.modules.tools.service import ToolRegistry
from app.modules.skills.service import SkillRegistry

ROOT=Path(__file__).resolve().parents[2]


class PersonaMemoryTests(unittest.IsolatedAsyncioTestCase):
    """Use real SQLite, filesystem snapshots, LangGraph and validated ZIP interchange."""

    async def asyncSetUp(self):
        """Create independent services with two saved personas and no configured embeddings."""
        self.temp=tempfile.TemporaryDirectory()
        self.storage=Storage(Path(self.temp.name))
        self.preferences=SettingsService(self.storage)
        settings=self.preferences.get().model_copy(deep=True)
        settings.personas=[PersonaProfile(id='a',name='甲'),PersonaProfile(id='b',name='乙')]
        settings.default_persona_id='a';settings.connection.model='chat'
        self.storage.save_document('settings',settings.model_dump())
        self.storage.save_document('cognition',{'automatic_memory':False,'automatic_graph':False})
        self.knowledge=KnowledgeService(self.storage,self.preferences,lambda:{'default':'test-secret'})
        self.cognition=CognitionService(self.storage,self.preferences,lambda:{'default':'test-secret'})
        self.storage.save_document('cognition',{'automatic_memory':False,'automatic_graph':False})
        self.memory=MemoryService(self.cognition,self.knowledge)
        self.repo=self.cognition.repo
        self.manager=RunManager(self.storage,ToolRegistry(Path(self.temp.name)/'tools',ROOT/'tools/runner.py',sys.executable),SkillRegistry([ROOT/'skills'],self.storage),self.knowledge,self.cognition)
        self.conversation=self.storage.create_conversation('原对话')
        self.storage.set_conversation_persona(self.conversation['id'],'a')

    async def asyncTearDown(self):
        """Drain all owned tasks before deleting the isolated profile."""
        await self.manager.close();await self.cognition.close();await self.memory.close();await self.knowledge.close()
        self.storage.db.close();self.temp.cleanup()

    def fact(self,owner='a',content='用户喜欢黑咖啡',key='饮料'):
        """Create a real user assertion in one ownership namespace."""
        return self.repo.save('memory',{'persona_id':owner,'category':'偏好','key':key,'content':content})

    def user(self,text='我喜欢黑咖啡',owners=None,allowed=True):
        """Persist a source with acceptance-time ownership, independently of current selection."""
        view=self.storage.create_run(self.conversation['id'],text,{})
        row=self.storage.db.execute("SELECT id FROM messages WHERE role='user' ORDER BY rowid DESC LIMIT 1").fetchone()
        with self.storage.db:
            self.storage.db.execute('UPDATE messages SET memory_allowed=?,memory_personas=? WHERE id=?',(int(allowed),json.dumps(owners if owners is not None else ['a']),row[0]))
        self.storage.update_run(view['id'],'completed','已回答','')
        return row[0],view['message_id']

    async def test_scoped_recall_shared_and_no_embedding(self):
        """Same-persona recall crosses conversations without exposing another persona's private facts."""
        self.fact('a','甲喜欢黑咖啡');self.fact('b','乙喜欢秘密果汁');self.fact('','用户常住合肥',key='城市')
        target=self.storage.create_conversation('新窗口')
        with patch('app.modules.memory.service.embed',new_callable=AsyncMock) as embedding:
            text=await self.memory.context('a',target['id'],'饮料 城市','first')
        self.assertIn('黑咖啡',text);self.assertIn('合肥',text);self.assertNotIn('秘密果汁',text);embedding.assert_not_called()
        _,message=self.user()
        result=json.loads(self.memory.tool_search('a',target['id'],'tools',message,query='偏好'))
        self.assertTrue(result['results'])
        self.assertNotIn('秘密果汁',json.dumps(result,ensure_ascii=False))

    async def test_budget_is_shared_hard_cap_across_calls(self):
        """Automatic recall and repeated explicit searches share one bounded discussion allowance."""
        for index in range(12):self.fact('a','咖啡'*300,key=str(index))
        target=self.storage.create_conversation('新窗口');_,message=self.user()
        texts=[await self.memory.context('a',target['id'],'咖啡','group')]
        for _ in range(5):texts.append(self.memory.tool_search('a',target['id'],'group',message,query='咖啡',limit=12))
        texts.append(await self.memory.context('b',target['id'],'咖啡','group'))
        self.assertLessEqual(sum(token_cost(t) for t in texts),1500)
        self.assertGreaterEqual(self.memory.remaining['group'],0)

    @patch('app.features.MULTI_PERSONA_DISCUSSION_ENABLED', True)
    async def test_three_personas_have_reserved_memory_shares(self):
        """The first participant cannot exhaust the memory allowance reserved for the other two."""
        for owner in ('a','b','c'):self.fact(owner,owner+'的专属记忆'*300)
        with self.storage.db:self.storage.db.execute('UPDATE conversations SET persona_ids=? WHERE id=?',(json.dumps(['a','b','c']),self.conversation['id']))
        texts=[await self.memory.context(owner,self.conversation['id'],'专属记忆','shared') for owner in ('a','b','c')]
        self.assertTrue(all(texts));self.assertTrue(all(token_cost(text)<=500 for text in texts))
        self.assertLessEqual(sum(token_cost(text) for text in texts),1500)

    async def test_disabled_chat_retains_history_without_memory_or_extraction(self):
        """Live LangGraph receives current-window history while cross-session tools and context disappear."""
        self.fact('a','不能注入的秘密咖啡')
        with self.storage.db:self.storage.db.execute('UPDATE conversations SET memory_enabled=0 WHERE id=?',(self.conversation['id'],))
        self.user('当前窗口原话',allowed=False)
        inputs=[]
        async def stream(provider,messages,tools=None):
            inputs.append((messages,tools));yield {'choices':[{'delta':{'content':'正常回答'},'finish_reason':'stop'}]}
        with patch.object(Provider,'stream',stream):
            view=self.manager.create(RunInput(conversation_id=self.conversation['id'],text='继续聊'),self.preferences.get(),'key')
            await self.manager.runs[view['id']].task
        self.assertEqual(self.manager.runs[view['id']].view['status'],'completed')
        self.assertIn('当前窗口原话',json.dumps(inputs,ensure_ascii=False))
        self.assertNotIn('不能注入',json.dumps(inputs,ensure_ascii=False))
        names=[s['function']['name'] for s in inputs[0][1] or []]
        self.assertNotIn('memory_search',names);self.assertNotIn('graph_search',names)
        source=self.manager.runs[view['id']].source_id
        self.assertEqual(self.memory.owners(source),[])
        with self.assertRaises(ValueError):self.cognition.start(ExtractionInput(mode='memory',source_kind='message',source_id=source))
        self.assertEqual(self.cognition.jobs(),[])

    async def test_automatic_extraction_assigns_captured_members(self):
        """One extraction is published to the original selected personas and deduplicates within each owner."""
        self.storage.save_document('cognition',{'automatic_memory':True,'automatic_graph':False})
        source,message=self.user('我喜欢黑咖啡',['a','b'])
        self.storage.set_conversation_persona(self.conversation['id'],'b')
        async def stream(provider,messages,tools=None):
            yield {'choices':[{'delta':{'content':json.dumps({'memories':[{'category':'偏好','key':'饮料','content':'喜欢黑咖啡','quote':'我喜欢黑咖啡'}]},ensure_ascii=False)},'finish_reason':'stop'}]}
        with patch.object(Provider,'stream',stream):
            self.cognition.start_for_message(message,source,self.conversation['id'],Provider(self.preferences.get().connection,'key'))
            await asyncio.gather(*list(self.cognition.tasks.values()))
        facts=self.repo.all('memory')
        self.assertEqual({r['persona_id'] for r in facts},{'a','b'},self.cognition.jobs())
        self.assertEqual(len(facts),2)
        self.assertTrue(all(r['status']=='confirmed' for r in facts))
        self.repo.delete('memory',next(r['id'] for r in facts if r['persona_id']=='a'))
        self.assertIsNone(self.repo.guard('memory',next(r for r in facts if r['persona_id']=='b')))

    async def test_incremental_user_summary_threshold_and_protection(self):
        """No model is needed for source-grounded incremental synopses; disabled messages stay absent."""
        for i in range(3):
            source,_=self.user('计划事项'+str(i));self.memory.summarize(source)
        self.assertEqual(self.memory.status()['summaries'],[])
        source,_=self.user('第四项计划');self.memory.summarize(source)
        summary=self.memory.status()['summaries'][0]
        self.assertIn('第四项计划',summary['text'])
        secret,_=self.user('绝对不记录的聊天',['a'],False)
        self.memory.summarize(secret,force=True)
        self.assertNotIn('绝对不记录',self.memory.status()['summaries'][0]['text'])
        with self.storage.db:self.storage.db.execute("UPDATE memory_summaries SET text='人工更正',archived=1 WHERE id=?",(summary['id'],))
        source,_=self.user('后来新增');self.memory.summarize(source,force=True)
        self.assertEqual(self.memory.status()['summaries'][0]['text'],'人工更正')
        with self.storage.db:self.storage.db.execute('DELETE FROM memory_summaries WHERE id=?',(summary['id'],))
        self.memory.sync();self.memory.summarize(source,force=True)
        self.assertEqual(self.memory.status()['summaries'],[])
        self.assertTrue(next(r for r in self.memory.records() if r['id']==summary['id'])['deleted'])

    async def test_files_journal_deletions_and_retry(self):
        """File failure keeps canonical data and can be retried without losing deletion markers."""
        with patch('app.modules.memory.service.atomic_text',side_effect=OSError('disk')):
            fact=self.fact()
        self.assertTrue(self.memory.sync_error)
        self.assertTrue(self.memory.records())
        self.memory.sync();self.assertFalse(self.memory.sync_error)
        paths=list(self.memory.directory.rglob('memories.jsonl'))
        self.assertTrue(any(fact['id'] in p.read_text(encoding='utf-8') for p in paths))
        self.repo.delete('memory',fact['id']);self.memory.sync()
        self.assertTrue(self.memory.records()[0]['deleted'])
        self.assertIn('deleted',(self.memory.directory/'changes/changes.jsonl').read_text(encoding='utf-8'))
        self.assertTrue(list(self.memory.directory.rglob('summary.md')))

    async def test_archive_no_keys_preview_and_restore_into_mapped_owner(self):
        """Portable raw data is independent of embeddings and survives deleted original conversations."""
        fact=self.fact('a');self.fact('b','乙的饮料')
        archives=MemoryArchives(self.memory);data=archives.package(['a'])
        with zipfile.ZipFile(io.BytesIO(data)) as zipped:
            payload=zipped.read('data.json').decode()
            self.assertNotIn('test-secret',payload);self.assertNotIn('乙的饮料',payload)
        preview=archives.preview(data)
        self.assertEqual(preview['total'],1)
        result=archives.restore(RestoreInput(preview_id=preview['preview_id'],mapping={'a':'b'}))
        self.assertEqual(result['restored'],1);self.assertTrue(Path(result['backup']).is_file())
        restored=[r for r in self.repo.all('memory') if r['id']!=fact['id'] and r['content']=='用户喜欢黑咖啡'][0]
        self.assertEqual(restored['persona_id'],'b');self.assertEqual(restored['sources'][0]['kind'],'archive')
        self.repo.reconcile();self.assertIsNotNone(self.repo.find(restored['id']))

    async def test_restore_never_resurrects_local_deleted_or_equal_conflict(self):
        """Old exports cannot undo a deliberate deletion or overwrite equal/newer local revisions."""
        fact=self.fact();archives=MemoryArchives(self.memory);data=archives.package()
        self.repo.delete('memory',fact['id'])
        preview=archives.preview(data)
        result=archives.restore(RestoreInput(preview_id=preview['preview_id']))
        self.assertEqual(result['restored'],0);self.assertEqual(result['skipped'],1)
        self.assertIsNone(self.repo.find(fact['id']))
        data=archives.package();preview=archives.preview(data)
        self.assertEqual(archives.restore(RestoreInput(preview_id=preview['preview_id']))['restored'],0)

    async def test_restore_transaction_rolls_back_and_keeps_backup(self):
        """A publication failure rolls back personas/facts/journal while retaining the preflight backup."""
        self.fact();archives=MemoryArchives(self.memory);data=archives.package();preview=archives.preview(data)
        before=[r['id'] for r in self.repo.all('memory')]
        with patch.object(self.repo,'attach',side_effect=ValueError('simulated-write-error')):
            with self.assertRaises(ValueError):archives.restore(RestoreInput(preview_id=preview['preview_id'],mapping={'a':'new'},create_personas=True))
        self.assertEqual([r['id'] for r in self.repo.all('memory')],before)
        self.assertNotIn('new',[p.id for p in self.preferences.get().personas])
        self.assertTrue(list((self.memory.directory/'backups').glob('*.zip')))

    async def test_archive_corruption_and_expiry_are_non_mutating(self):
        """Refuse invalid archives before modifying any local records."""
        self.fact();archives=MemoryArchives(self.memory)
        with self.assertRaises(ValueError):archives.preview(b'not-a-zip')
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as archive:
            archive.writestr('manifest.json',json.dumps({'format':'raven-memory-archive','version':1,'sha256':'wrong'}))
            archive.writestr('data.json','{}')
        with self.assertRaises(ValueError):archives.preview(data.getvalue())
        preview=archives.preview(archives.package())
        stamp,payload=archives.previews[preview['preview_id']];archives.previews[preview['preview_id']]=(stamp-2000,payload)
        with self.assertRaises(ValueError):archives.restore(RestoreInput(preview_id=preview['preview_id']))
        self.assertEqual(len(self.repo.all('memory')),1)

    async def test_manual_vector_rebuild_model_switch_failure_and_query(self):
        """A changed online model cannot erase raw data or activate a partial new generation."""
        self.fact();profile=self.preferences.get().connection
        config={'connection_id':profile.id,'model':'embed-one','consent':True,'dimension':2,'fingerprint':fingerprint(profile,'embed-one',2)}
        self.storage.save_document('knowledge_embedding',config)
        calls=[]
        async def embedding(connection,key,model,texts,dimension=0):
            calls.append((model,texts));return [[1.,.2] for _ in texts]
        with patch('app.modules.memory.service.embed',embedding):
            self.assertEqual(calls,[]);self.memory.rebuild();await self.memory.index_task
            self.assertEqual(self.memory.status()['indexed'],1)
            await self.memory.context('a',self.conversation['id'],'咖啡','query')
            self.assertEqual(len(calls),2)
        old=self.storage.document('memory_index',{})
        changed={**config,'model':'embed-two','fingerprint':fingerprint(profile,'embed-two',2)}
        self.storage.save_document('knowledge_embedding',changed)
        self.assertFalse(self.memory.status()['index_compatible']);self.assertEqual(len(self.memory.records()),1)
        with patch('app.modules.memory.service.embed',side_effect=ValueError('upstream')):
            self.memory.rebuild();await self.memory.index_task
        self.assertEqual(self.memory.index_job['status'],'failed');self.assertEqual(self.storage.document('memory_index',{}),old)
        self.assertTrue(self.storage.db.execute('SELECT 1 FROM memory_vectors').fetchone())
        with patch('app.modules.memory.service.embed',embedding):
            self.memory.rebuild();await self.memory.index_task
        self.assertTrue(self.memory.status()['index_compatible']);self.assertEqual(self.memory.status()['indexed'],1)

    async def test_vector_cancel_and_endpoint_change(self):
        """Abort actual awaited work, keep original records, and reject late model-space changes."""
        self.fact();profile=self.preferences.get().connection
        config={'connection_id':profile.id,'model':'embed-one','consent':True,'dimension':2,'fingerprint':fingerprint(profile,'embed-one',2)}
        self.storage.save_document('knowledge_embedding',config)
        started=asyncio.Event()
        async def blocked(*args):started.set();await asyncio.Event().wait()
        with patch('app.modules.memory.service.embed',blocked):
            self.memory.rebuild();await started.wait();await self.memory.cancel_index()
        self.assertEqual(self.memory.index_job['status'],'cancelled');self.assertEqual(len(self.memory.records()),1)
        self.assertEqual(self.storage.db.execute('SELECT count(*) FROM memory_vectors').fetchone()[0],0)
        self.memory.rebuild();await self.memory.cancel_index()
        self.assertEqual(self.memory.index_job['status'],'cancelled')

    async def test_live_revocation_cancels_automatic_extraction(self):
        """Turning off a conversation closes its pending model request before any facts are published."""
        self.storage.save_document('cognition',{'automatic_memory':True,'automatic_graph':False})
        source,message=self.user()
        entered,stopped=asyncio.Event(),asyncio.Event()
        async def blocked(provider,messages,tools=None):
            entered.set()
            try:
                await asyncio.Event().wait()
                yield {}
            finally:stopped.set()
        with patch.object(Provider,'stream',blocked):
            self.cognition.start_for_message(message,source,self.conversation['id'],Provider(self.preferences.get().connection,'key'))
            await entered.wait()
            with self.storage.db:self.storage.db.execute('UPDATE conversations SET memory_enabled=0 WHERE id=?',(self.conversation['id'],))
            await self.cognition.stop_automatic(self.conversation['id'])
        self.assertTrue(stopped.is_set());self.assertEqual(self.repo.all('memory'),[])
        self.assertTrue(all(job['status']=='cancelled' for job in self.cognition.jobs()))

    async def test_restart_recovers_index_status_and_retains_legacy_shared_memory(self):
        """Interrupted staging is discarded while unscoped old records remain shared and portable."""
        fact=self.fact('')
        with self.storage.db:
            value=json.loads(self.storage.db.execute('SELECT value FROM cognition_facts WHERE id=?',(fact['id'],)).fetchone()[0]);value.pop('persona_id')
            self.storage.db.execute('UPDATE cognition_facts SET value=? WHERE id=?',(json.dumps(value),fact['id']))
            self.storage.db.execute("INSERT INTO memory_vectors VALUES ('staging',?,'1','[1,0]')",(fact['id'],))
        self.storage.save_document('memory_index_job',{'status':'running','completed':1,'total':2,'error':''})
        self.memory=MemoryService(self.cognition,self.knowledge)
        self.assertEqual(self.memory.status()['job']['status'],'interrupted')
        self.assertEqual(self.storage.db.execute('SELECT count(*) FROM memory_vectors').fetchone()[0],0)
        self.assertEqual(self.repo.get(fact['id'],'memory')['persona_id'],'')
        text=await self.memory.context('b',self.conversation['id'],'咖啡','restart')
        self.assertIn('黑咖啡',text)

    async def test_explicit_history_never_uses_disabled_messages(self):
        """Manual short-history compaction retains eligibility boundaries and deletion behavior."""
        source,_=self.user('旧对话中的项目约定')
        self.memory.summarize(source,force=True)
        self.assertEqual(len(self.memory.status()['summaries']),1)
        secret,_=self.user('禁止归档的原话',allowed=False)
        self.memory.summarize(secret,force=True)
        self.assertNotIn('禁止归档',self.memory.status()['summaries'][0]['text'])
        with self.storage.db:self.storage.db.execute('DELETE FROM messages WHERE id=?',(source,))
        self.memory.prune();self.assertEqual(self.memory.status()['summaries'],[])

    async def test_global_auto_extraction_off_does_not_generate_summaries(self):
        """Global automatic-extraction opt-out also stops the new synopsis writer."""
        with patch.object(Provider,'stream',new_callable=AsyncMock) as remote:
            for index in range(4):
                source,message=self.user('不自动提取的全局设置'+str(index))
                self.cognition.start_for_message(message,source,self.conversation['id'],Provider(self.preferences.get().connection,'key'))
        remote.assert_not_called()
        self.assertEqual(self.memory.status()['summaries'],[])
        self.assertEqual(self.cognition.jobs(),[])

    async def test_owner_move_keeps_archive_history_valid(self):
        """A changed owner keeps its historical versions exportable and remappable."""
        fact=self.fact('a')
        self.repo.save('memory',{'persona_id':'b','category':fact['category'],'key':fact['key'],'content':fact['content']},fact['id'])
        archives=MemoryArchives(self.memory)
        preview=archives.preview(archives.package(['b']))
        self.assertEqual(preview['owners'][0]['id'],'b')
        outcome=archives.restore(RestoreInput(preview_id=preview['preview_id'],mapping={'b':'recovered'},create_personas=True))
        self.assertEqual(outcome['restored'],1)
        archives.preview(archives.package(['recovered']))


class MemoryHttpTests(unittest.TestCase):
    """Verify consent persistence and authenticated portable recovery through the real API."""

    def test_consent_archive_restore_and_missing_persona(self):
        """Restore a missing persona explicitly and preserve sources across application restart."""
        with tempfile.TemporaryDirectory() as path:
            with TestClient(create_app(Path(path),'secret',ROOT,sys.executable)) as client:
                client.headers['Authorization']='Bearer secret'
                conversation=client.post('/conversations',json={'memory_enabled':False}).json()
                self.assertEqual(conversation['memory_enabled'],0)
                self.assertEqual(client.put('/conversations/'+conversation['id']+'/memory',json={'enabled':True}).json()['memory_enabled'],1)
                personas=client.get('/settings').json()['personas'];owner=personas[0]['id']
                fact=client.post('/cognition/memories',json={'persona_id':owner,'category':'偏好','key':'位置','content':'住在合肥'}).json()
                exported=client.post('/memory/export',json={});self.assertEqual(exported.status_code,200)
                self.assertEqual(client.post('/memory/restore/preview',content=b'invalid').status_code,400)
                preview=client.post('/memory/restore/preview',content=exported.content).json()
                restored=client.post('/memory/restore',json={'preview_id':preview['preview_id'],'mapping':{owner:'recovered'},'create_personas':True})
                self.assertEqual(restored.status_code,200,restored.text)
                self.assertEqual(client.get('/memory/status').json()['records'],2)
                self.assertEqual(client.put('/memory/settings',json={'token_budget':3001}).status_code,422)
                client.headers.clear();self.assertEqual(client.get('/memory/status').status_code,401)
            with TestClient(create_app(Path(path),'secret',ROOT,sys.executable)) as client:
                client.headers['Authorization']='Bearer secret'
                memories=client.get('/cognition/memories').json()['items']
                self.assertEqual(len(memories),2)
                self.assertTrue(any(m['persona_id']=='recovered' for m in memories))
                self.assertEqual(next(m for m in memories if m['id']==fact['id'])['persona_id'],owner)
