"""Extraction compatibility, durable retries and reversible evidence-governed maintenance."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.contracts import ConnectionProfile
from app.infrastructure.storage import Storage
from app.modules.settings.service import SettingsService
from app.modules.cognition.service import CognitionService
from app.modules.cognition.contracts import ExtractionInput, BatchInput
from app.modules.cognition.parsing import parse_candidates, CandidateFormatError
from app.modules.cognition.governance import assessment
from app.modules.providers.client import Provider


class ParsingTests(unittest.TestCase):
    """Accept harmless formatting while rejecting ambiguous or fabricated schema values."""

    def test_envelopes_nulls_aliases_and_extra_fields(self):
        data = {'entities':[{'name':'渡鸦','entity_type':'项目','aliases':'Raven、渡鸦助手','quote':'渡鸦','confidence':1}], 'memories':None,'relations':None}
        for output in (json.dumps(data), '解释\n```JSON\n'+json.dumps(data)+'\n```', json.dumps({'result':data})):
            parsed = parse_candidates(output,'graph')
            self.assertEqual(parsed.entities[0].aliases,['Raven','渡鸦助手'])
            self.assertEqual(parsed.memories,[])

    def test_ambiguous_truncated_and_wrong_fields_rejected_without_echo(self):
        for text in ('{}','{"memories": [','{"memories":[]} {"memories":[]}', '{"memories":[{"content":"secret-private-value"}]}'):
            with self.subTest(text=text), self.assertRaises(CandidateFormatError) as error:
                parse_candidates(text,'memory')
            self.assertNotIn('secret-private-value',str(error.exception))

    def test_schema_limits_and_cross_mode_preserved(self):
        with self.assertRaises(CandidateFormatError): parse_candidates(json.dumps({'entities':[{'name':'x','entity_type':'x','quote':'x'}]}),'memory')
        with self.assertRaises(CandidateFormatError): parse_candidates(json.dumps({'memories':[{'category':'x','key':'x','content':'x','quote':'x'}]*21}),'memory')
        with self.assertRaises(CandidateFormatError): parse_candidates('{"memories":[{"category":"x","key":"x","content":"x","quote":null}]}','memory')

    def test_score_uses_evidence_not_model_self_assessment(self):
        value={'category':'偏好','key':'饮料','content':'喝咖啡','quote':'也许我喜欢咖啡？','confidence':1}
        self.assertLess(assessment('memory',value)['confidence'],.75)
        value['quote']='记住我一直喜欢咖啡'
        self.assertGreaterEqual(assessment('memory',value)['importance'],90)
        self.assertLess(assessment('memory',{'content':'喜欢咖啡','quote':'我不喜欢咖啡'})['confidence'],.75)
        self.assertGreaterEqual(assessment('memory',{'content':'不喜欢咖啡','quote':'我不喜欢咖啡'})['confidence'],.75)


class GovernanceTests(unittest.IsolatedAsyncioTestCase):
    """Use isolated real SQLite, source validation, worker queues and local graph records."""

    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.storage=Storage(Path(self.temp.name)); self.preferences=SettingsService(self.storage)
        self.service=CognitionService(self.storage,self.preferences,lambda:{'default':'private-key'})
        self.repo=self.service.repo
        self.conversation=self.storage.create_conversation('历史提取')
        view=self.storage.create_run(self.conversation['id'],'我喜欢咖啡。也许我喜欢茶？渡鸦使用Vue3。',{})
        self.reply=view['message_id']
        self.user=self.storage.db.execute("SELECT id FROM messages WHERE role='user'").fetchone()[0]
        self.source=self.repo.source('message',self.user)
        settings=self.preferences.get().model_dump()
        settings['connections'][0]['model']='test-model'
        self.storage.save_document('settings',settings)
        self.provider=Provider(ConnectionProfile(model='test-model'),'private-key')

    async def asyncTearDown(self):
        await self.service.close(); self.storage.db.close(); self.temp.cleanup()

    def candidate(self, uncertain=False):
        return {'memories':[{'category':'偏好','key':'饮料','content':'喜欢茶' if uncertain else '喜欢咖啡','quote':'也许我喜欢茶？' if uncertain else '我喜欢咖啡'}]}

    async def extract(self, payload):
        async def stream(_provider,messages,tools):
            yield {'choices':[{'delta':{'content':json.dumps(payload)},'finish_reason':'stop'}]}
        with patch.object(Provider,'stream',stream):
            job=self.service.start(ExtractionInput(mode='memory',source_kind='message',source_id=self.user),self.provider)
            await self.service.tasks[job['id']]
        return self.service.job(job['id'])

    async def test_one_format_repair_and_per_reply_retry_association(self):
        calls=[]
        async def stream(_provider,messages,tools):
            calls.append(messages)
            output='invalid' if len(calls)==1 else json.dumps(self.candidate())
            yield {'choices':[{'delta':{'content':output},'finish_reason':'stop'}]}
        with patch.object(Provider,'stream',stream):
            job=self.service.retry_message(self.reply,'memory'); await self.service.tasks[job['id']]
        self.assertEqual(len(calls),2)
        self.assertIn('格式校验失败',calls[1][0]['content'])
        self.assertEqual(self.service.job(job['id'])['status'],'completed')
        self.assertEqual(self.service.message_extractions(self.reply)['items'][0]['id'],job['id'])
        self.assertEqual(len(self.repo.all('memory')),1)
        self.assertIn('quality',self.repo.all('memory')[0])

    async def test_persistent_failure_details_bounded_and_raw_only_on_request(self):
        outputs = ['<think>草稿</think>\n{"memories": [', '{"memories": "private-invalid-output", "entities": []}']
        async def stream(*args):
            yield {'choices':[{'delta':{'content':outputs.pop(0)},'finish_reason':'stop'}]}
        with patch.object(Provider,'stream',stream):
            job=self.service.start(ExtractionInput(mode='memory',source_kind='message',source_id=self.user),self.provider)
            await self.service.tasks[job['id']]
        row=self.service.job(job['id'])
        self.assertEqual(row['status'],'failed')
        self.assertNotIn('private-invalid-output',json.dumps(self.service.jobs()))
        first, second = self.service.diagnostic(job['id'])['responses']
        self.assertEqual((first['number'], first['syntax']['line'], first['finish_reason']), (1, 2, 'stop'))
        self.assertEqual(first['output'], '<think>草稿</think>\n{"memories": [')
        self.assertEqual((second['number'], second['object_count']), (2, 1))
        self.assertEqual([field['status'] for field in second['fields']], ['invalid', 'empty', 'missing'])
        self.assertIn('private-invalid-output', second['fields'][0]['value'])
        self.assertEqual(len(self.repo.all('memory')),0)

    async def test_partial_response_records_finish_reason_without_local_replay(self):
        async def stream(*args):
            yield {'choices': [{'delta': {'content': '{"entities": ['}, 'finish_reason': 'length'}]}
        with patch.object(Provider, 'stream', stream):
            job = self.service.start(ExtractionInput(mode='graph', source_kind='message', source_id=self.user), self.provider)
            await self.service.tasks[job['id']]
        detail = self.service.diagnostic(job['id'])
        response, = detail['responses']
        self.assertEqual((response['output'], response['stage'], response['finish_reason']),
                         ('{"entities": [', 'request', 'length'))
        self.assertTrue(response['partial'])
        self.assertFalse(detail['can_replay'])
        with self.assertRaisesRegex(ValueError, '不完整'):
            self.service.retry(job['id'], True)

    async def test_spark_diagnostic_retains_unfiltered_body_and_parser_input(self):
        parser_input = '{"entities":false}'
        original = '<think>草稿</think>' + parser_input
        provider = Provider(ConnectionProfile(model='spark-x2.6'), 'private-key')

        async def stream(*args):
            yield {'choices': [{'delta': {'content': original}, 'finish_reason': 'stop'}]}

        with patch.object(Provider, 'stream', stream):
            job = self.service.start(ExtractionInput(mode='graph', source_kind='message', source_id=self.user), provider)
            await self.service.tasks[job['id']]
        attempt = self.service.diagnostic(job['id'])['responses'][-1]
        self.assertEqual((attempt['output'], attempt['parser_output'], attempt['object_count']),
                         (original, parser_input, 1))

    async def test_legacy_diagnostic_still_exposes_saved_output(self):
        job = await self.extract(self.candidate())
        self.storage.save_document('cognition_diagnostics', {job['id']: {
            'output': '{} {}', 'issue': '历史错误摘要', 'attempts': 2,
        }})
        response, = self.service.diagnostic(job['id'])['responses']
        self.assertEqual((response['number'], response['stage'], response['object_count']), (2, 'legacy', 2))

    async def test_low_confidence_is_candidate_not_retrievable(self):
        job=await self.extract(self.candidate(True))
        self.assertEqual(job['status'],'completed')
        self.assertEqual(job['summary']['low_confidence'],1)
        fact=self.repo.all('memory')[0]
        self.assertEqual(fact['status'],'pending')
        self.assertFalse(self.repo.active(fact))
        self.assertLess(fact['quality']['confidence'],.75)

    async def test_reparse_uses_no_key_or_model_and_checks_source_revision(self):
        job=await self.extract(self.candidate())
        self.service.save_diagnostic(job['id'],json.dumps(self.candidate()),'old parser rejected',self.source,1)
        self.service.keys=lambda:{}
        with patch.object(Provider,'stream',side_effect=AssertionError('must not generate')):
            replay=self.service.retry(job['id'],True); await self.service.tasks[replay['id']]
        self.assertEqual(self.service.job(replay['id'])['status'],'completed')
        with self.storage.db: self.storage.db.execute('UPDATE messages SET content=? WHERE id=?',('用户内容已变化',self.user))
        with self.assertRaisesRegex(ValueError,'来源已变化'): self.service.retry(job['id'],True)

    async def test_batch_progress_skip_success_force_and_recovery(self):
        async def stream(*args): yield {'choices':[{'delta':{'content':json.dumps(self.candidate())},'finish_reason':'stop'}]}
        with patch.object(Provider,'stream',stream):
            item=self.service.batches.start(BatchInput(conversation_ids=[self.conversation['id']],modes=['memory']))
            await self.service.batches.task
            self.assertEqual(self.service.batches.list()[0]['completed'],1)
            self.service.batches.start(BatchInput(conversation_ids=[self.conversation['id']],modes=['memory']))
            await self.service.batches.task
            self.assertEqual(self.service.batches.list()[0]['skipped'],1)
            self.service.batches.start(BatchInput(conversation_ids=[self.conversation['id']],modes=['memory'],force=True))
            await self.service.batches.task
            self.assertEqual(self.service.batches.list()[0]['completed'],1)
        self.assertEqual(len(self.repo.all('memory')),1)
        self.assertEqual(self.service.message_extractions(self.reply)['items'][0]['status'],'completed')

    async def test_batch_cancellation_stops_upstream(self):
        entered=asyncio.Event();closed=asyncio.Event()
        async def stream(*args):
            try:
                entered.set(); await asyncio.Event().wait()
                yield {}
            finally: closed.set()
        with patch.object(Provider,'stream',stream):
            self.service.batches.start(BatchInput(conversation_ids=[self.conversation['id']],modes=['memory']))
            await entered.wait(); await self.service.batches.close()
        self.assertTrue(closed.is_set())
        self.assertEqual(self.service.batches.list()[0]['status'],'cancelled')

    async def test_archive_restore_and_manual_pin_protection(self):
        await self.extract(self.candidate())
        fact=self.repo.all('memory')[0]
        with self.storage.db:
            self.service.governance.store(fact['id'],{**fact['quality'],'confidence':.2})
            self.storage.db.execute("UPDATE cognition_facts SET updated_at='2020-01-01T00:00:00+00:00' WHERE id=?",(fact['id'],))
        with patch.object(Provider,'stream',side_effect=AssertionError('local maintenance only')):
            result=await self.service.governance.maintain(True)
        self.assertEqual(result['archived'],1)
        self.assertFalse(self.repo.active(self.repo.get(fact['id'],'memory')))
        self.service.governance.restore(fact['id'])
        self.assertTrue(self.repo.active(self.repo.get(fact['id'],'memory')))
        self.assertEqual((await self.service.governance.maintain(True))['archived'],0)
        self.assertTrue(self.service.governance.read(fact['id'])['pinned'])
        await self.extract(self.candidate(True))
        pending=next(item for item in self.repo.all('memory') if item['status']=='pending')
        self.repo.review('memory',pending['id'],'keep')
        with self.storage.db: self.storage.db.execute("UPDATE cognition_facts SET updated_at='2020-01-01T00:00:00+00:00' WHERE id=?",(pending['id'],))
        self.assertEqual((await self.service.governance.maintain(True))['archived'],0)
        self.assertTrue(self.service.governance.read(pending['id'])['human_reviewed'])

    async def test_maintenance_interval_and_similarity_never_guesses_identity(self):
        await self.extract(self.candidate())
        self.assertIsNotNone(await self.service.governance.maintain())
        self.assertEqual(await self.service.governance.maintain(),{})
        manual=self.repo.save('memory',{'category':'偏好','key':'人工','content':'人工重要内容','expires_at':'2020-01-01T00:00:00+00:00'})
        await self.service.governance.maintain(True)
        self.assertEqual(self.repo.get(manual['id'],'memory')['status'],'expired')
        self.assertFalse(any(row['id']==manual['id'] for row in self.service.governance.overview()['archives']))

    async def test_batch_failures_retry_latest_only_and_restart_does_not_resume(self):
        async def bad(*args): yield {'choices':[{'delta':{'content':'invalid'},'finish_reason':'stop'}]}
        async def good(*args): yield {'choices':[{'delta':{'content':json.dumps(self.candidate())},'finish_reason':'stop'}]}
        await self.extract(self.candidate())
        with patch.object(Provider,'stream',bad):
            self.service.batches.start(BatchInput(conversation_ids=[self.conversation['id']],modes=['memory'],force=True))
            await self.service.batches.task
        self.assertEqual(self.service.batches.list()[0]['failed'],1)
        with patch.object(Provider,'stream',good):
            self.service.batches.start(BatchInput(modes=['memory'],retry_failed=True))
            await self.service.batches.task
        self.assertEqual(self.service.batches.list()[0]['completed'],1)
        with self.assertRaisesRegex(ValueError,'没有可处理'):
            self.service.batches.start(BatchInput(modes=['memory'],retry_failed=True))
        saved=self.service.batches.list()[0]; saved['status']='running'; self.service.batches.save(saved)
        from app.modules.cognition.batches import ExtractionBatches
        recovered=ExtractionBatches(self.service)
        self.assertEqual(recovered.list()[0]['status'],'interrupted')
        self.assertIsNone(recovered.task)

    async def test_deleted_manual_fact_is_not_recreated_as_low_confidence(self):
        await self.extract(self.candidate(True))
        fact=self.repo.all('memory')[0]
        self.repo.delete('memory',fact['id'])
        await self.extract(self.candidate(True))
        self.assertEqual(self.repo.all('memory'),[])

    async def test_exact_entity_merge_is_reversible_and_edges_restore(self):
        def entity(name):
            value=self.repo.save('entity',{'name':name,'entity_type':'项目'},source=self.source)
            self.repo.set_status(value['id'],'confirmed')
            return value
        a=entity('Raven'); b=entity('Ｒａｖｅｎ'); c=entity('Vue3')
        edge=self.repo.save('relation',{'subject_id':a['id'],'predicate':'使用','object_id':c['id']},source=self.source)
        self.repo.set_status(edge['id'],'confirmed')
        await self.service.governance.maintain(True)
        archived=[item for item in self.service.governance.overview()['archives'] if item['kind']=='entity']
        self.assertEqual(len(archived),1)
        self.assertEqual(len(self.repo.graph()['entities']),2)
        self.service.governance.restore(archived[0]['id'])
        self.assertEqual(len(self.repo.graph()['entities']),3)
        self.assertEqual(self.repo.get(edge['id'],'relation')['subject_id'],a['id'])

    async def test_quote_and_graph_endpoint_validation_remain_atomic(self):
        result=self.candidate();result['memories'][0]['quote']='来源没有这句话'
        job=await self.extract(result)
        self.assertEqual(job['status'],'failed')
        self.assertIn('引用不是来源原文',job['error'])
        self.assertEqual(self.repo.all('memory'),[])

    async def test_pin_toggle_source_removal_and_nonfactual_content(self):
        await self.extract(self.candidate())
        fact=self.repo.all('memory')[0]
        with self.storage.db:
            self.service.governance.store(fact['id'],{**fact['quality'],'pinned':True})
            self.service.governance.store(fact['id'],{**fact['quality'],'pinned':False})
            self.service.governance.store(fact['id'],{**fact['quality'],'pinned':True})
        self.assertTrue(self.service.governance.read(fact['id'])['pinned'])
        self.assertLess(assessment('memory',{'content':'用户是一名宇航员','quote':'我喜欢咖啡'})['confidence'],.75)
        job=self.service.jobs()[0]
        self.service.save_diagnostic(job['id'],'private output','bad format',self.source,2)
        self.storage.delete_conversation(self.conversation['id'])
        await self.service.reconcile()
        self.assertFalse(self.storage.document('cognition_diagnostics',{}))

    async def test_local_compression_retains_negation_and_before_snapshot(self):
        value=self.repo.save('memory',{'category':'偏好','key':'明确偏好','content':'我不喜欢茶。我喜欢咖啡。我喜欢咖啡。'},source=self.source)
        self.repo.set_status(value['id'],'confirmed')
        result=await self.service.governance.maintain(True)
        self.assertEqual(result['compressed'],1)
        current=self.repo.get(value['id'],'memory')
        self.assertIn('我不喜欢茶',current['content'])
        self.assertEqual(current['content'].count('我喜欢咖啡'),1)
        self.assertEqual(current['history'][-1]['before_value']['content'],'我不喜欢茶。我喜欢咖啡。我喜欢咖啡。')
