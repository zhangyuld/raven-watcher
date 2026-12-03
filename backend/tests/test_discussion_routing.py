"""Scheduler format compatibility without masking transport failures or leaking private output."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import httpx
from app.contracts import Connection
from app.modules.providers.client import Provider
from app.modules.runs.routing import RoutingFormatError, parse_decision, route_speaker, record_diagnostic


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    """Exercise the actual compatible-stream consumer and bounded correction path."""

    def setUp(self):
        """Use distinct opaque IDs so persona-name mapping cannot accidentally pass as an ID."""
        self.members=[{'id':'id-a','name':'甲','role':'助理'},{'id':'id-b','name':'乙','role':'工程师'}]
        self.transcript=[{'id':'topic','role':'user','content':'请核验设计','speaker':'用户'},{'id':'reply','role':'assistant','content':'甲的观点','speaker':'甲'},{'id':'notice','role':'event','content':'乙来了','speaker':'系统'}]
        self.provider=Provider(Connection(model='chat-model'),'private-key')
        self.calls=[];self.events=[]

    def stream(self, outputs: list[str | BaseException]):
        """Return fragmented model content or raise an actual transport exception."""
        async def response(provider,messages,tools):
            self.calls.append(messages)
            entry=outputs[min(len(self.calls)-1,len(outputs)-1)]
            if isinstance(entry,BaseException):raise entry
            for index in range(0,len(entry),7):
                yield {'choices':[{'delta':{'content':entry[index:index+7]}}]}
            yield {'choices':[{'delta':{},'finish_reason':'stop'}]}
        return response

    async def test_prose_fences_aliases_names_and_stop_variants(self):
        """Normalize explicit common formats, without selecting a name by fuzzy similarity."""
        samples=[
            '说明：\n```JSON\n{"speaker_id":"甲","stop":"false"}\n```\n请继续。',
            '{"speaker_name":"甲","should_stop":0}',
            '{"decision":{"next_speaker":"甲","reply_to_id":"topic"}}',
            '{"speaker_id":"id-a","stop":false}',
            '先分析。{"other":"irrelevant"} 决定：{"speaker":"甲","stop":false}',
        ]
        for text in samples:
            with self.subTest(text=text):
                decision,_=parse_decision(text,self.members,self.transcript)
                self.assertEqual(decision['speaker_id'],'id-a');self.assertFalse(decision['stop'])
        decision,_=parse_decision('{"stop":"true","reason":"无需补充"}',self.members,self.transcript)
        self.assertTrue(decision['stop']);self.assertEqual(decision['speaker_id'],'')

    async def test_invalid_reply_target_repaired_without_retry(self):
        """Unknown IDs and membership notices default to the most recent real utterance."""
        for target in ('unknown','notice',45,[],None):
            with self.subTest(target=target):
                decision,changes=parse_decision(json.dumps({'speaker_id':'id-b','stop':False,'reply_to_id':target}),self.members,self.transcript)
                self.assertEqual(decision['reply_to_id'],'reply')
        with patch.object(Provider,'stream',self.stream(['{"speaker_id":"乙","stop":false,"reply_to_id":"bad"}'])):
            decision=await route_speaker(self.provider,self.members,self.transcript,8,self.events.append)
        self.assertEqual(len(self.calls),1);self.assertEqual(decision['reply_to_id'],'reply')
        self.assertIn('repaired_reply_target',{e['code'] for e in self.events})

    async def test_ambiguous_names_contradictory_objects_and_invalid_fields(self):
        """Ambiguity triggers bounded correction instead of inventing a participant."""
        duplicate=[{**member,'name':'同名'} for member in self.members]
        with self.assertRaises(RoutingFormatError) as caught:parse_decision('{"speaker_id":"同名","stop":false}',duplicate,self.transcript)
        self.assertEqual(caught.exception.code,'ambiguous_member')
        for text in ('{"speaker_id":"other","stop":false}','{"speaker_id":"id-a","stop":"maybe"}', '{"speaker_id":"id-a","stop":false}{"speaker_id":"id-b","stop":false}','{"stop":null}'):
            with self.subTest(text=text),self.assertRaises(RoutingFormatError):parse_decision(text,self.members,self.transcript)
        decision,_=parse_decision('{"speaker_id":"id-a","stop":false}',duplicate,self.transcript)
        self.assertEqual(decision['speaker_id'],'id-a')

    async def test_reasoning_excluded_and_valid_object_after_invalid_example(self):
        """Inline reasoning or sample placeholders cannot override the final explicit valid decision."""
        text='<think>{"speaker_id":"id-b","stop":false}</think>例子{"speaker_id":"候选ID","stop":false}最终{"speaker_id":"id-a","stop":false}'
        decision,_=parse_decision(text,self.members,self.transcript)
        self.assertEqual(decision['speaker_id'],'id-a')
        with self.assertRaises(RoutingFormatError):parse_decision('<think>未结束{"speaker_id":"id-a","stop":false}',self.members,self.transcript)

    async def test_single_correction_succeeds_without_replaying_bad_text(self):
        """One clean corrective request reuses bounded original data and never echoes malformed output."""
        with patch.object(Provider,'stream',self.stream(['不兼容的私密输出','{"speaker_id":"id-b","stop":false}'])):
            decision=await route_speaker(self.provider,self.members,self.transcript,7,self.events.append)
        self.assertEqual(len(self.calls),2);self.assertEqual(decision['speaker_id'],'id-b');self.assertFalse(decision['fallback'])
        self.assertNotIn('不兼容的私密输出',json.dumps(self.calls[1],ensure_ascii=False))
        self.assertEqual(self.calls[0][1],self.calls[1][1])
        self.assertIn('retry_succeeded',{e['code'] for e in self.events})

    async def test_invalid_twice_falls_back_with_no_third_request(self):
        """A generic chat model may ignore routing JSON; the selected member still gets a real turn."""
        with patch.object(Provider,'stream',self.stream(['我建议你们讨论一下。'])):
            decision=await route_speaker(self.provider,self.members,self.transcript,8,self.events.append)
        self.assertEqual(len(self.calls),2);self.assertEqual(decision['speaker_id'],'id-a')
        self.assertEqual(decision['reply_to_id'],'reply');self.assertTrue(decision['fallback'])
        self.assertEqual([e['resolution'] for e in self.events],['retry','ordered_fallback'])

    async def test_valid_stop_is_honored_without_forced_reply(self):
        """A valid convergence/clarification decision remains authoritative and incurs no retry."""
        with patch.object(Provider,'stream',self.stream(['{"stop":true,"reason":"需要用户说明范围"}'])):
            decision=await route_speaker(self.provider,self.members,self.transcript,8,self.events.append)
        self.assertTrue(decision['stop']);self.assertFalse(decision['fallback']);self.assertEqual(len(self.calls),1)

    async def test_upstream_and_network_errors_do_not_fallback(self):
        """Authentication, rate limiting, timeouts, protocol and connection failures stay visible."""
        for failure,word in ((ValueError('密钥无效或已失效'),'密钥'),(ValueError('请求限流或额度不足'),'限流'),(httpx.ReadTimeout('private-url'),'超时'),(httpx.ConnectError('private-url'),'网络'),(json.JSONDecodeError('private-body','x',0),'协议')):
            self.calls.clear();self.events.clear()
            with self.subTest(failure=failure),patch.object(Provider,'stream',self.stream([failure])):
                with self.assertRaisesRegex(ValueError,word):await route_speaker(self.provider,self.members,self.transcript,8,self.events.append)
            self.assertEqual(len(self.calls),1);self.assertEqual(self.events[-1]['resolution'],'stopped')
            self.assertNotIn('private',str(self.events))
        self.calls.clear()
        with patch.object(Provider,'stream',self.stream(['invalid',httpx.ConnectError('failed')])):
            with self.assertRaisesRegex(ValueError,'网络'):await route_speaker(self.provider,self.members,self.transcript,8)
        self.assertEqual(len(self.calls),2)

    async def test_oversized_and_reasoning_only_responses_close_streams(self):
        """Both attempts release their request before fallback, including output truncated at the cap."""
        closed=[]
        async def response(provider,messages,tools):
            try:
                yield {'choices':[{'delta':{'content':'x'*16001}}]}
                await asyncio.Event().wait()
            finally:closed.append(True)
        with patch.object(Provider,'stream',response):
            result=await route_speaker(self.provider,self.members,self.transcript,8,self.events.append)
        self.assertTrue(result['fallback']);self.assertEqual(len(closed),2)
        self.assertTrue(all(e['code']=='output_too_long' for e in self.events))
        async def reasoning(provider,messages,tools):
            yield {'choices':[{'delta':{'reasoning_content':'private-reasoning'},'finish_reason':'stop'}]}
        self.events.clear()
        with patch.object(Provider,'stream',reasoning):
            result=await route_speaker(self.provider,self.members,self.transcript,8,self.events.append)
        self.assertTrue(result['fallback']);self.assertNotIn('private',str(self.events))

    async def test_cancellation_during_correction_never_schedules_fallback(self):
        """The stop button closes the retry request without starting a persona afterward."""
        entered,closed=asyncio.Event(),asyncio.Event()
        async def response(provider,messages,tools):
            self.calls.append(messages)
            if len(self.calls)==1:
                yield {'choices':[{'delta':{'content':'invalid'}}]};return
            entered.set()
            try:
                await asyncio.Event().wait()
                yield {}
            finally:closed.set()
        with patch.object(Provider,'stream',response):
            task=asyncio.create_task(route_speaker(self.provider,self.members,self.transcript,8,self.events.append))
            await entered.wait();task.cancel()
            with self.assertRaises(asyncio.CancelledError):await task
        self.assertTrue(closed.is_set());self.assertEqual(len(self.calls),2)
        self.assertFalse(any(e['resolution']=='ordered_fallback' for e in self.events))

    async def test_logs_are_bounded_metadata_only(self):
        """Diagnostics rotate without leaking raw content, reasoning, topics or configured keys."""
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)
            callback=lambda event:record_diagnostic(path,'run','provider','model',event)
            with patch.object(Provider,'stream',self.stream(['私密输出 private-key'])):
                await route_speaker(self.provider,self.members,self.transcript,8,callback)
            text=(path/'logs/discussion-routing.jsonl').read_text(encoding='utf-8')
            for secret in ('私密输出','private-key','请核验设计','甲的观点'):
                self.assertNotIn(secret,text)
            self.assertEqual(len(text.splitlines()),2)
            (path/'logs/discussion-routing.jsonl').write_text('x'*(1024*1024),encoding='utf-8')
            callback(self.events[0] if self.events else {'attempt':1,'code':'test','resolution':'retry','content_chars':0})
            self.assertTrue((path/'logs/discussion-routing.1.jsonl').is_file())
            self.assertLess((path/'logs/discussion-routing.jsonl').stat().st_size,1024)
