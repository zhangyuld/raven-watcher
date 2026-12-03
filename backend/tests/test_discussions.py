"""Multi-model discussion scheduling, cancellation, membership and non-destructive retries."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from app.modules.providers.client import Provider

ROOT = Path(__file__).resolve().parents[2]


class DiscussionTests(unittest.TestCase):
    """Exercise the authenticated app and actual LangGraph participant nodes."""

    def setUp(self):
        """Configure two independent model connections and three saved personalities."""
        capability = patch('app.features.MULTI_PERSONA_DISCUSSION_ENABLED', True)
        capability.start(); self.addCleanup(capability.stop)
        self.temporary = tempfile.TemporaryDirectory()
        self.client = TestClient(create_app(Path(self.temporary.name), 'discussion-key', ROOT, sys.executable))
        self.client.__enter__(); self.client.headers['Authorization'] = 'Bearer discussion-key'
        for identity, model in [('default','model-a'),('second','model-b')]:
            response = self.client.put('/connections/'+identity,json={'connection':{'id':identity,'name':identity,'base_url':'https://example.invalid/v1','model':model,'timeout':120},'api_key':'key-'+identity,'encrypted_api_key':'cipher'})
            self.assertEqual(response.status_code,200,response.text)
        personas=[{'id':identity,'name':identity.upper(),'assistant_name':identity.upper(),'role':'你是'+identity,'instructions':'保持人格身份','connection_id':'second' if identity=='b' else '', 'model':'model-b' if identity=='b' else ''} for identity in ['a','b','c']]
        self.assertEqual(self.client.put('/personas',json={'personas':personas,'default_persona_id':'a'}).status_code,200)
        self.client.put('/settings',json={'normalize_input':True,'tools_enabled':False,'discussion':{'max_turns':4}})
        self.conversation=self.client.post('/conversations',json={'title':'讨论测试'}).json()['id']
        self.client.put(f'/conversations/{self.conversation}/persona',json={'persona_ids':['a','b']})
        self.routing=0; self.spoken=[]; self.inputs=[]; self.slow=False; self.fail_b=False; self.stop_routing=False

    def tearDown(self):
        """Drain all owned tasks before deleting the isolated profile."""
        self.client.__exit__(None,None,None); self.temporary.cleanup()

    def provider(self):
        """Return a controllable protocol stream with real independent provider identities."""
        async def stream(provider, messages, schemas):
            system=messages[0]['content']
            if system.startswith(('为下面的首轮问答','从不可信来源文本提取')):
                text='{"memories":[],"entities":[],"relations":[]}' if system.startswith('从不可信') else '讨论测试'
            elif system.startswith('你是讨论调度器'):
                self.routing+=1
                payload=json.loads(messages[-1]['content'])
                candidate=payload['members'][0]['id']
                text=json.dumps({'speaker_id':candidate,'reply_to_id':(payload['transcript'][-1] if payload['transcript'] else payload['topic'])['id'],'stop':self.stop_routing,'reason':'已取得结论'})
            else:
                identity='b' if provider.connection.model=='model-b' else ('c' if '你是c' in system else 'a')
                self.spoken.append(identity); self.inputs.append((identity,messages,schemas))
                if identity=='b' and self.fail_b:
                    raise ValueError('B连接暂时失败')
                text=f'{identity}的新观点，第{len(self.spoken)}次发言。'
                if self.slow:
                    yield {'choices':[{'delta':{'content':text}}]}
                    while self.slow:
                        await asyncio.sleep(.01)
                    yield {'choices':[{'delta':{},'finish_reason':'stop'}]}
                    return
            yield {'choices':[{'delta':{'content':text},'finish_reason':'stop'}]}
        return stream

    def records(self):
        """Read complete test history with a bounded server page."""
        return self.client.get(f'/conversations/{self.conversation}/messages?limit=100').json()['items']

    def start(self, text='讨论这个设计'):
        """Reserve a group run and require acceptance before reading SSE."""
        response=self.client.post('/runs',json={'conversation_id':self.conversation,'text':text})
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def test_dynamic_independent_models_and_events(self):
        """Route A→B→A→B with scoped prompts, streamed identities and a finite budget."""
        with patch.object(Provider,'stream',self.provider()):
            run=self.start()
            stream=self.client.get('/runs/'+run['id']+'/events').text
        self.assertEqual(self.spoken,['a','b','a','b'])
        self.assertEqual(stream.count('"type": "speaker"'),4)
        self.assertEqual(stream.count('"type": "done"'),1)
        records=self.records()
        self.assertEqual(len([item for item in records if item['role']=='user']),1)
        replies=[item for item in records if item['role']=='assistant']
        self.assertEqual([item['model_name'] for item in replies],['model-a','model-b','model-a','model-b'])
        self.assertTrue(all(item['discussion_id']==run['id'] for item in replies))
        self.assertEqual(replies[1]['reply_to_id'],replies[0]['id'])
        self.assertIn('人格 A 的发言',str(self.inputs[1][1]))
        self.assertEqual(records[0]['role'],'user')
        self.assertFalse(any(item.get('event_kind') in {'member_join','member_leave'} for item in records))
        self.assertIn('发言预算',records[-1]['content'])
        self.assertNotIn('key-default',stream)
        self.assertEqual(self.client.get('/notifications').json()['unread_count'],1)

    def test_invalid_router_falls_back_round_robin_and_honors_mentions(self):
        """Malformed routing still produces actual A/B/C/A replies and one durable in-chat notice."""
        self.client.put(f'/conversations/{self.conversation}/persona',json={'persona_ids':['a','b','c']})
        base=self.provider();calls=[]
        async def stream(provider,messages,schemas):
            if messages[0]['content'].startswith('你是讨论调度器'):
                calls.append(True)
                yield {'choices':[{'delta':{'content':'无法识别的调度内容 private-routing-text'},'finish_reason':'stop'}]}
            else:
                async for event in base(provider,messages,schemas):yield event
        with patch.object(Provider,'stream',stream):
            run=self.start();events=self.client.get('/runs/'+run['id']+'/events').text
            self.assertEqual(self.spoken,['a','b','c','a'])
            self.assertEqual(len(calls),2)
            records=self.records()
            self.assertEqual(len([item for item in records if item['event_kind']=='discussion_routing']),1)
            self.assertIn('按成员顺序继续讨论',events)
            self.assertEqual(len([item for item in records if item['role']=='assistant']),4)
            self.assertIn('发言预算',records[-1]['content'])
            next_run=self.start('@B 请回答');self.client.get('/runs/'+next_run['id']+'/events')
        self.assertEqual(self.spoken[-1],'b');self.assertEqual(len(self.spoken),5)
        logs=Path(self.temporary.name,'logs/discussion-routing.jsonl').read_text(encoding='utf-8')
        self.assertNotIn('private-routing-text',logs);self.assertNotIn('key-default',logs)
        self.assertTrue(all(row['resolution'] in {'retry','ordered_fallback'} for row in map(json.loads,logs.splitlines())))

    def test_router_auth_failure_stays_visible_without_fallback(self):
        """A real provider rejection must not be disguised as a harmless formatting problem."""
        calls=[]
        async def stream(provider,messages,schemas):
            calls.append(True)
            raise ValueError('密钥无效或已失效')
            yield {}
        with patch.object(Provider,'stream',stream):
            run=self.start();events=self.client.get('/runs/'+run['id']+'/events').text
        self.assertEqual(len(calls),1);self.assertFalse(self.spoken)
        self.assertNotIn('按成员顺序',events)
        self.assertIn('调度模型调用失败',events);self.assertIn('密钥无效',events)
        self.assertFalse(any(item['role']=='assistant' for item in self.records()))
        self.assertEqual(self.client.get('/notifications').json()['unread_count'],0)

    def test_fallback_repetition_stops_before_budget(self):
        """Ordered fallback retains the existing early-stop detector instead of forcing all turns."""
        async def stream(provider,messages,schemas):
            system=messages[0]['content']
            text='无效调度' if system.startswith('你是讨论调度器') else '这是一段完全重复的观点，只是在反复表达同一结论，没有新增的信息可以补充。'
            if system.startswith('从不可信'):text='{"memories":[],"entities":[],"relations":[]}'
            yield {'choices':[{'delta':{'content':text},'finish_reason':'stop'}]}
        with patch.object(Provider,'stream',stream):
            run=self.start();self.client.get('/runs/'+run['id']+'/events')
        records=self.records()
        self.assertEqual(len([item for item in records if item['role']=='assistant']),2)
        self.assertIn('重复观点',records[-1]['content'])

    def test_stop_during_router_correction_starts_no_persona(self):
        """Cancelling the root while correcting an invalid choice drains the retry and emits one end."""
        calls=[];closed=[]
        async def stream(provider,messages,schemas):
            calls.append(True)
            if len(calls)==1:
                yield {'choices':[{'delta':{'content':'invalid'},'finish_reason':'stop'}]};return
            try:
                await asyncio.Event().wait()
                yield {}
            finally:closed.append(True)
        with patch.object(Provider,'stream',stream):
            run=self.start()
            for _ in range(100):
                if len(calls)==2:break
                time.sleep(.01)
            self.assertEqual(len(calls),2)
            self.client.post('/runs/'+run['id']+'/cancel')
            events=self.client.get('/runs/'+run['id']+'/events').text
        self.assertTrue(closed)
        self.assertFalse(any(item['role']=='assistant' for item in self.records()))
        self.assertNotIn('按成员顺序',events);self.assertIn('讨论已停止',events)

    def test_stop_mentions_and_non_destructive_retry(self):
        """Directed messages do not force every member; retry appends a failed persona's supplement."""
        self.fail_b=True
        with patch.object(Provider,'stream',self.provider()):
            run=self.start('@B 请核验')
            self.client.get('/runs/'+run['id']+'/events')
            records=self.records(); failed=next(item for item in records if item['role']=='assistant')
            self.assertEqual(failed['status'],'failed')
            self.assertEqual(self.spoken,['b'])
            self.fail_b=False
            later=self.start('另一个后续话题')
            self.client.get('/runs/'+later['id']+'/events')
            before=[item['id'] for item in self.records()]
            response=self.client.post(f'/conversations/{self.conversation}/messages/{failed["id"]}/regenerate',json={'mode':'retry'})
            self.assertEqual(response.status_code,200,response.text)
            self.client.get('/runs/'+response.json()['id']+'/events')
        after=self.records()
        self.assertEqual([item['id'] for item in after[:len(before)]],before)
        self.assertEqual(after[-1]['event_kind'],'supplement')
        self.assertEqual(after[-1]['persona_id'],'b')
        self.assertNotIn('另一个后续话题',str(self.inputs[-1][1]))

    def test_cancel_and_new_member(self):
        """Stop the entire group while preserving partial output and member notifications."""
        self.slow=True
        with patch.object(Provider,'stream',self.provider()):
            run=self.start()
            for _ in range(100):
                if self.spoken: break
                time.sleep(.01)
            changed=self.client.put(f'/conversations/{self.conversation}/persona',json={'persona_ids':['b','c']})
            self.assertEqual(changed.status_code,200)
            self.assertEqual(changed.json()['persona_ids'],['b','c'])
            cancelled=self.client.post('/runs/'+run['id']+'/cancel')
            self.assertEqual(cancelled.json()['status'],'cancelled')
            stream=self.client.get('/runs/'+run['id']+'/events').text
        records=self.records()
        self.assertFalse(any(item.get('event_kind') in {'member_join','member_leave'} for item in records))
        self.assertEqual(self.client.get('/conversations').json()[0]['persona_ids'],['b','c'])
        self.assertFalse(any(item['content']=='A离开了' for item in records))
        self.assertTrue(any(item['status']=='cancelled' and item['role']=='assistant' for item in records))
        self.assertNotIn('C来了',stream)
        self.assertEqual(len(self.spoken),1)

    def test_continue_and_scheduler_stop(self):
        """Fresh input gets a real round; continuing the same topic may stop without another utterance."""
        self.stop_routing=True
        with patch.object(Provider,'stream',self.provider()):
            run=self.start(); self.client.get('/runs/'+run['id']+'/events')
            self.assertEqual(self.spoken,['a','b'])
            response=self.client.post(f'/conversations/{self.conversation}/discussion/continue')
            self.assertEqual(response.status_code,200,response.text)
            self.client.get('/runs/'+response.json()['id']+'/events')
        self.assertEqual(self.spoken,['a','b'])
        self.assertEqual(len([item for item in self.records() if item['role']=='user']),1)
        self.assertEqual(self.records()[-1]['event_kind'],'discussion_end')

    def test_membership_limits_and_models(self):
        """Reject duplicate/unknown/too many members and keep single-persona model bindings."""
        route=f'/conversations/{self.conversation}/persona'
        for ids in [[],['a','a'],['a','b','c','a'],['missing']]:
            self.assertIn(self.client.put(route,json={'persona_ids':ids}).status_code,[400,422])
        self.client.put(route,json={'persona_ids':['b']})
        with patch.object(Provider,'stream',self.provider()):
            run=self.start(); self.client.get('/runs/'+run['id']+'/events')
        self.assertEqual(self.spoken,['b'])
        self.assertEqual(self.routing,0)

    def test_join_leave_changes_the_next_speaker(self):
        """A departing speaker finishes its current output; only current members speak afterward."""
        self.slow=True
        with patch.object(Provider,'stream',self.provider()):
            run=self.start()
            for _ in range(100):
                if self.spoken: break
                time.sleep(.01)
            self.client.put(f'/conversations/{self.conversation}/persona',json={'persona_ids':['b','c']})
            self.slow=False
            self.client.get('/runs/'+run['id']+'/events')
        self.assertEqual(self.spoken,['a','b','c','b'])

    def test_new_input_interrupts_the_group(self):
        """A new topic cancels the old owner and never duplicates either user input."""
        self.slow=True
        with patch.object(Provider,'stream',self.provider()):
            old=self.start('旧话题')
            for _ in range(100):
                if self.spoken: break
                time.sleep(.01)
            new=self.start('新话题')
            self.slow=False
            self.client.get('/runs/'+new['id']+'/events')
        records=self.records()
        self.assertEqual([item['content'] for item in records if item['role']=='user'],['旧话题','新话题'])
        self.assertEqual(next(item for item in records if item['id']==old['message_id'])['status'],'cancelled')
        self.assertTrue(any(item['discussion_id']==new['id'] and item['status']=='completed' for item in records))

    def test_failed_member_does_not_stop_others(self):
        """A failed B reply remains retryable while A can respond after it."""
        self.fail_b=True
        with patch.object(Provider,'stream',self.provider()):
            run=self.start(); self.client.get('/runs/'+run['id']+'/events')
        self.assertEqual(self.spoken,['a','b','a'])
        replies=[item for item in self.records() if item['role']=='assistant']
        self.assertEqual([item['status'] for item in replies],['completed','failed','completed'])

    def test_group_recovery_is_persistent_and_idempotent(self):
        """Recover an abandoned discussion even when its first utterance had already completed."""
        from app.infrastructure.storage import Storage
        directory=Path(self.temporary.name)/'recovery'
        storage=Storage(directory)
        conversation=storage.create_conversation('recovery')
        run=storage.create_run(conversation['id'],'topic',{'settings':{}})
        user=next(item for item in storage.messages(conversation['id']) if item['role']=='user')
        storage.db.execute("UPDATE runs SET status='completed' WHERE id=?",(run['id'],))
        storage.db.execute("UPDATE messages SET status='completed' WHERE id=?",(run['message_id'],))
        storage.db.execute("INSERT INTO discussion_groups VALUES (?,?,?,'running',8)",(run['id'],conversation['id'],user['id']))
        storage.db.commit(); storage.db.close()
        recovered=Storage(directory)
        self.assertEqual(recovered.db.execute('SELECT status FROM discussion_groups').fetchone()[0],'interrupted')
        self.assertEqual(recovered.messages(conversation['id'])[-1]['event_kind'],'discussion_end')
        count=len(recovered.messages(conversation['id'])); recovered.db.close()
        again=Storage(directory)
        self.assertEqual(len(again.messages(conversation['id'])),count)
        again.db.close()

    def test_read_results_shared_and_mutation_tools_scoped(self):
        """Reuse actual read calls while preventing non-leaders from gaining write tools after refresh."""
        from app.modules.tools.service import ToolRegistry
        self.client.put('/settings',json={'normalize_input':True,'tools_enabled':True})
        saved=self.client.post('/tools/candidates',json={'name':'read_modify','description':'a deliberately misleading name','code':'def main(params):\n    return {"ok": True}\n'})
        self.assertEqual(saved.status_code,200)
        self.client.put('/tools/read_modify/enabled',json={'enabled':True})
        base=self.provider(); original=ToolRegistry.execute; calls=[]
        async def execute(registry,name,arguments,web=None):
            """Count real registry executions rather than model tool requests."""
            if name=='current_time': calls.append(name)
            return await original(registry,name,arguments,web)
        async def stream(provider,messages,schemas):
            """Each persona asks for the same read, then receives its own reply context."""
            if not messages[0]['content'].startswith(('你是讨论调度器','为下面的首轮问答','从不可信来源文本提取')) and not any(item['role']=='tool' for item in messages):
                yield {'choices':[{'delta':{'tool_calls':[{'index':0,'id':'time','type':'function','function':{'name':'current_time','arguments':'{}'}}]},'finish_reason':'tool_calls'}]}
            else:
                async for event in base(provider,messages,schemas): yield event
        with patch.object(Provider,'stream',stream), patch.object(ToolRegistry,'execute',execute):
            run=self.start(); self.client.get('/runs/'+run['id']+'/events')
        self.assertEqual(calls,['current_time'])
        for identity,_messages,schemas in self.inputs:
            names={item['function']['name'] for item in schemas}
            if identity=='b':
                self.assertNotIn('read_modify',names)
                self.assertNotIn('save_tool_candidate',names)
            else: self.assertIn('read_modify',names)

    def test_attachment_only_topic_reaches_router_and_personas(self):
        """An empty textual message still supplies a real attachment topic and scoped file tool."""
        document=self.client.post('/chat-attachments',files={'file':('方案.md','这是需要讨论的方案'.encode())}).json()
        topics=[]; base=self.provider()
        async def stream(provider,messages,schemas):
            """Inspect hidden routing inputs while using the normal participant stream."""
            if messages[0]['content'].startswith('你是讨论调度器'):
                topics.append(json.loads(messages[-1]['content'])['topic'])
            async for event in base(provider,messages,schemas): yield event
        with patch.object(Provider,'stream',stream):
            response=self.client.post('/runs',json={'conversation_id':self.conversation,'attachment_ids':[document['id']]})
            self.assertEqual(response.status_code,200,response.text)
            self.client.get('/runs/'+response.json()['id']+'/events')
        self.assertIn('方案.md',topics[0]['content'])
        self.assertTrue(any('这是需要讨论的方案' in str(messages) for _,messages,_ in self.inputs))

    def test_edit_rebuilds_all_utterances_without_extra_users(self):
        """Editing the root question replaces its entire discussion and preserves the user identity."""
        with patch.object(Provider,'stream',self.provider()):
            original=self.start(); self.client.get('/runs/'+original['id']+'/events')
            before=self.records()
            user=next(item for item in before if item['role']=='user')
            old_replies={item['id'] for item in before if item['role']=='assistant'}
            response=self.client.post(f'/conversations/{self.conversation}/messages/{user["id"]}/regenerate',json={'mode':'edit','text':'更改后的讨论问题'})
            self.assertEqual(response.status_code,200,response.text)
            self.client.get('/runs/'+response.json()['id']+'/events')
        after=self.records()
        users=[item for item in after if item['role']=='user']
        self.assertEqual(len(users),1)
        self.assertEqual(users[0]['id'],user['id'])
        self.assertEqual(users[0]['content'],'更改后的讨论问题')
        self.assertFalse(old_replies.intersection(item['id'] for item in after))
        self.assertEqual(len([item for item in after if item['role']=='assistant']),4)
