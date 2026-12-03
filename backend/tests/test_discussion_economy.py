"""Fresh-message guarantees and measured discussion input/call reduction on reproducible fixtures."""
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch
from app.contracts import Connection, Settings
from app.infrastructure.storage import now
from app.modules.prompts.discussion import compact_history, tool_guidance, HISTORY_BYTES
from app.modules.prompts.service import build_messages
from app.modules.providers.client import Provider
from app.modules.runs.routing import route_speaker
import test_discussions as fixtures


class ContextEconomyTests(unittest.IsolatedAsyncioTestCase):
    """Compaction changes request projections only, never saved content or custom personas."""

    async def test_question_target_persona_and_attachment_preserved(self):
        """An old referenced code block and the latest question survive verbatim despite long older history."""
        history=[{'id':str(i),'role':'user' if i%2==0 else 'assistant','status':'completed','assistant_name':'甲','content':'旧信息'*1500} for i in range(40)]
        history[3]['content']='必须保留的代码\n```python\nprint("exact")\n```'
        history.append({'id':'new','role':'user','status':'completed','content':'本次完整问题\n精确要求','attachment_ids':['file']})
        before=json.dumps(history,ensure_ascii=False)
        compact=compact_history(history,'new','3')
        self.assertEqual(next(r for r in compact if r['id']=='3')['content'],history[3]['content'])
        self.assertEqual(next(r for r in compact if r['id']=='new')['attachment_ids'],['file'])
        self.assertEqual(next(r for r in compact if r['id']=='new')['content'],history[-1]['content'])
        self.assertEqual(json.dumps(history,ensure_ascii=False),before)
        self.assertLessEqual(sum(len(r['content'].encode()) for r in compact),HISTORY_BYTES)
        settings=Settings();settings.persona.role='自定义角色'*300;settings.persona.instructions='独立人格约束'
        messages=build_messages(settings,compact,'自定义技能原文')
        self.assertIn(settings.persona.role,messages[0]['content']);self.assertIn('独立人格约束',messages[0]['content']);self.assertIn('自定义技能原文',messages[0]['content'])
        self.assertTrue(any('print("exact")' in r['content'] for r in messages))

    async def test_conditional_tool_rules_keep_actual_authority(self):
        """Read-only participants do not receive nonexistent candidate/workflow write instructions."""
        schema=lambda name:{'function':{'name':name}}
        read=tool_guidance([schema('web_search'),schema('memory_search')],True,True)
        self.assertIn('memory_search',read);self.assertIn('只读',read);self.assertNotIn('create_tool_workflow',read);self.assertNotIn('Python候选',read)
        self.assertIn('不可信',read);self.assertIn('未明确要求',read)
        write=tool_guidance([schema('create_tool_workflow'),schema('save_tool_candidate')],False,False)
        self.assertIn('create_tool_workflow',write);self.assertIn('未审核启用前不执行',write)
        self.assertNotIn('UTC日期',write);self.assertEqual(tool_guidance([],True,False),'')

    async def test_routing_payload_is_compact_and_aliases_round_trip(self):
        """The router sees the topic once, no prior-topic history, and short local message/member IDs."""
        members=[{'id':'persona-'+'a'*32,'name':'甲','role':'完整人格描述'*1000},{'id':'persona-'+'b'*32,'name':'乙','role':'其他描述'*1000}]
        transcript=[{'id':'old','role':'user','content':'旧话题不应重复','speaker':'用户'},{'id':'new','role':'user','content':'唯一当前问题标记'+('长问题'*500),'speaker':'用户'}]
        transcript.extend({'id':'long-message-id-'+str(i),'role':'assistant','content':'发言内容'*500,'speaker':'甲'} for i in range(8))
        captured=[]
        async def stream(provider,messages,tools):
            captured.append(messages);payload=json.loads(messages[-1]['content'])
            yield {'choices':[{'delta':{'content':json.dumps({'speaker_id':payload['members'][1]['id'],'reply_to_id':payload['transcript'][-1]['id'],'stop':False})},'finish_reason':'stop'}]}
        with patch.object(Provider,'stream',stream):
            result=await route_speaker(Provider(Connection(model='test'),'key'),members,transcript,8,requires_reply=True)
        self.assertEqual(result['speaker_id'],members[1]['id']);self.assertEqual(result['reply_to_id'],transcript[-1]['id'])
        raw=json.dumps(captured,ensure_ascii=False)
        self.assertEqual(raw.count('唯一当前问题标记'),1);self.assertNotIn('旧话题不应重复',raw)
        self.assertNotIn(members[0]['id'],raw);self.assertLess(len(raw.encode()),6000)
        self.assertTrue(json.loads(captured[0][-1]['content'])['needs_reply'])

    async def test_local_aliases_take_precedence_over_colliding_saved_ids(self):
        """A provider returning advertised p2 must select that candidate even if another saved ID is p2."""
        members=[{'id':'p2','name':'甲','role':''},{'id':'real-b','name':'乙','role':''}]
        async def stream(provider,messages,tools):
            yield {'choices':[{'delta':{'content':'{"speaker_id":"p2","stop":false}'},'finish_reason':'stop'}]}
        with patch.object(Provider,'stream',stream):
            result=await route_speaker(Provider(Connection(model='test'),'key'),members,[{'id':'topic','role':'user','content':'问题'}],4)
        self.assertEqual(result['speaker_id'],'real-b')


class DiscussionEconomyTests(unittest.TestCase):
    """Reuse authenticated real LangGraph fixtures while asserting new per-request behavior."""
    setUp=fixtures.DiscussionTests.setUp
    tearDown=fixtures.DiscussionTests.tearDown
    provider=fixtures.DiscussionTests.provider
    records=fixtures.DiscussionTests.records
    start=fixtures.DiscussionTests.start

    def test_identical_resend_and_edit_each_get_real_replies(self):
        """An always-stop scheduler cannot suppress new identical messages or an edited resend."""
        self.stop_routing=True
        with patch.object(Provider,'stream',self.provider()):
            for _ in range(2):
                run=self.start('相同的新请求');self.client.get('/runs/'+run['id']+'/events')
                self.assertTrue(any(r['role']=='assistant' and r['status']=='completed' and r['discussion_id']==run['id'] for r in self.records()))
            users=[r for r in self.records() if r['role']=='user']
            self.assertEqual(len(users),2);self.assertNotEqual(users[0]['id'],users[1]['id'])
            reply=self.client.post(f'/conversations/{self.conversation}/messages/{users[-1]["id"]}/regenerate',json={'mode':'edit','text':'相同的新请求'})
            self.assertEqual(reply.status_code,200,reply.text)
            self.client.get('/runs/'+reply.json()['id']+'/events')
        self.assertTrue(any(r['role']=='assistant' and r['discussion_id']==reply.json()['id'] for r in self.records()))
        self.assertTrue(all('本轮尚未回应' in inputs[0]['content'] for _identity,inputs,_tools in self.inputs[::2]))

    def test_two_person_rounds_halve_scheduler_calls(self):
        """Four actual persona utterances require two scheduling checks rather than four."""
        with patch.object(Provider,'stream',self.provider()):
            run=self.start();self.client.get('/runs/'+run['id']+'/events')
        self.assertEqual(self.spoken,['a','b','a','b']);self.assertEqual(self.routing,2)
        self.assertEqual(len([r for r in self.records() if r['role']=='assistant']),4)

    def test_single_turn_budget_and_failing_first_member(self):
        """A minimal budget still answers; a failed forced choice does not count as a successful reply."""
        self.stop_routing=True
        self.client.put('/settings',json={'normalize_input':True,'tools_enabled':False,'discussion':{'max_turns':1}})
        with patch.object(Provider,'stream',self.provider()):
            run=self.start();self.client.get('/runs/'+run['id']+'/events')
        self.assertEqual(self.spoken,['a'])
        self.client.put('/settings',json={'normalize_input':True,'tools_enabled':False,'discussion':{'max_turns':4}})
        self.client.put(f'/conversations/{self.conversation}/persona',json={'persona_ids':['b','a']});self.fail_b=True
        with patch.object(Provider,'stream',self.provider()):
            run=self.start('第一位失败后仍须回应');self.client.get('/runs/'+run['id']+'/events')
        replies=[r for r in self.records() if r['discussion_id']==run['id'] and r['role']=='assistant']
        self.assertEqual([r['status'] for r in replies],['failed','completed'])

    def test_compatible_context_measurement_against_full_history(self):
        """Compare the same synthetic long conversation and number of actual utterances, not billing claims."""
        history=[]
        connection=sqlite3.connect(Path(self.temporary.name)/'raven-watcher.sqlite3')
        for index in range(60):
            role='user' if index%2==0 else 'assistant'
            item={'id':'seed-'+str(index),'role':role,'content':'历史资料编号'+str(index)+'：'+'长对话历史资料。'*180,'status':'completed'}
            history.append(item)
            connection.execute('INSERT INTO messages(id,conversation_id,role,content,status,created_at,persona_id,assistant_name) VALUES (?,?,?,?,?,?,?,?)',(item['id'],self.conversation,role,item['content'],'completed',now(),'a' if role=='assistant' else '','A' if role=='assistant' else ''))
        connection.commit();connection.close()
        question='本次新问题：请评价方案'
        history.append({'id':'new','role':'user','status':'completed','content':question})
        settings=Settings.model_validate(self.client.get('/settings').json())
        baseline=len(json.dumps(build_messages(settings,history,''),ensure_ascii=False))
        with patch.object(Provider,'stream',self.provider()):
            run=self.start(question);self.client.get('/runs/'+run['id']+'/events')
        after=[len(json.dumps(messages,ensure_ascii=False)) for _identity,messages,_tools in self.inputs]
        self.assertEqual(len(after),4);self.assertTrue(all(value<baseline*.6 for value in after))
        self.assertTrue(all(any(question in str(r['content']) for r in messages) for _,messages,_ in self.inputs))
        report={'scenario':'60 old messages; 4 utterances; tools disabled','measurement':'input characters, synthetic fixture; not billed tokens','full_history_reply_input_chars':baseline,'optimized_reply_input_chars':after,'router_calls_before':4,'router_calls_after':self.routing}
        cache=fixtures.ROOT/'.cache';cache.mkdir(exist_ok=True)
        (cache/'discussion-economy-comparison.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
