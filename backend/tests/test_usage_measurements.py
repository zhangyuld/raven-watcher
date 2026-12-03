"""Reported versus estimated compatible-stream usage, without logging prompts or changing API payloads."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import httpx
from app.contracts import Connection
from app.modules.providers.client import Provider
from app.modules.providers.usage import summarize_usage, usage_scope, RequestMeasurement


class UsageTests(unittest.IsolatedAsyncioTestCase):
    """Use the actual Provider SSE parser against a private in-process HTTP transport."""

    async def test_reply_usage_aggregates_calls_and_falls_back_for_incompatible_providers(self):
        """Cache counts are subsets of input and a rejected optional flag does not add another charge."""
        requests = []

        def handler(request):
            payload = json.loads(request.content)
            requests.append(payload)
            if len(requests) == 2:
                return httpx.Response(400)
            frames = [
                {'prompt_tokens': 10, 'completion_tokens': 2, 'prompt_tokens_details': {'cached_tokens': 0, 'uncached_tokens': 10}, 'prompt_cache_hit_tokens': 9},
                {'prompt_tokens': 20, 'completion_tokens': 4, 'total_tokens': 24, 'prompt_cache_hit_tokens': 5, 'prompt_cache_miss_tokens': 15},
            ]
            usage = frames[0] if len(requests) == 1 else frames[1]
            return httpx.Response(200, text='data: ' + json.dumps({'choices': [], 'usage': usage}) + '\n\ndata: [DONE]\n\n')

        with tempfile.TemporaryDirectory() as directory:
            provider = Provider(Connection(base_url='https://unit.invalid', model='model'), 'key')
            calls = []
            with patch.object(Provider, 'client', lambda _: httpx.AsyncClient(base_url='https://unit.invalid/', transport=httpx.MockTransport(handler))):
                with usage_scope(Path(directory), 'reply', 'reply', calls.append):
                    for _ in range(2):
                        _ = [event async for event in provider.stream([], [])]
            self.assertEqual(requests[0]['stream_options'], {'include_usage': True})
            self.assertNotIn('stream_options', requests[-1])
            self.assertEqual(calls[0]['cached_tokens'], 0)
            self.assertEqual(summarize_usage(calls), {
                'prompt_tokens': 30, 'completion_tokens': 6, 'total_tokens': 36,
                'cached_tokens': 5, 'prompt_cache_miss_tokens': 25,
            })
            self.assertTrue(summarize_usage([*calls, {}])['partial'])

    async def test_actual_usage_frame_is_recorded_without_extra_parameters(self):
        """Provider-reported counts take precedence and neither raw text nor credentials enter the log."""
        async def handler(request):
            payload=json.loads(request.content)
            self.assertEqual(set(payload),{'model','messages','stream'})
            frames=[{'choices':[{'delta':{'content':'私密回复'},'finish_reason':'stop'}]},{'choices':[],'usage':{'prompt_tokens':123,'completion_tokens':45,'total_tokens':168,'private_key':'must-not-store'}}]
            return httpx.Response(200,text=''.join('data: '+json.dumps(frame,ensure_ascii=False)+'\n\n' for frame in frames)+'data: [DONE]\n\n')
        with tempfile.TemporaryDirectory() as path:
            provider=Provider(Connection(base_url='https://unit.invalid/v1',model='model'),'private-key')
            with patch.object(Provider,'client',lambda _self:httpx.AsyncClient(base_url='https://unit.invalid/v1/',transport=httpx.MockTransport(handler))):
                with usage_scope(Path(path),'run-id','reply'):
                    events=[event async for event in provider.stream([{'role':'user','content':'私密问题'}],[])]
            self.assertEqual(len(events),2)
            text=(Path(path)/'logs/model-usage.jsonl').read_text(encoding='utf-8')
            row=json.loads(text)
            self.assertEqual(row['token_source'],'reported');self.assertEqual(row['reported_usage'],{'prompt_tokens':123,'completion_tokens':45,'total_tokens':168})
            self.assertEqual(row['stage'],'reply');self.assertGreater(row['estimated_input_tokens'],0)
            self.assertEqual(row['status'],'completed')
            for secret in ('私密问题','私密回复','private-key','must-not-store'):self.assertNotIn(secret,text)

    async def test_missing_usage_is_labeled_estimated_and_stages_are_local(self):
        """Nested title scopes restore the surrounding reply scope; estimates are never reported as bills."""
        def handler(request):
            frame={'choices':[{'delta':{'reasoning_content':'思考','content':'正文'},'finish_reason':'stop'}],'usage':{'prompt_tokens':True,'total_tokens':-2}}
            return httpx.Response(200,text='data: '+json.dumps(frame,ensure_ascii=False)+'\n\ndata: [DONE]\n\n')
        with tempfile.TemporaryDirectory() as path:
            provider=Provider(Connection(base_url='https://unit.invalid',model='model'),'key')
            with patch.object(Provider,'client',lambda _self:httpx.AsyncClient(base_url='https://unit.invalid/',transport=httpx.MockTransport(handler))):
                with usage_scope(Path(path),'group','reply'):
                    with usage_scope(Path(path),'title','title'):
                        async for _ in provider.stream([{'role':'user','content':'x'}],[]):pass
                    async for _ in provider.stream([{'role':'user','content':'y'}],[]):pass
            rows=[json.loads(line) for line in (Path(path)/'logs/model-usage.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual([r['stage'] for r in rows],['title','reply'])
            self.assertTrue(all(r['token_source']=='estimated' and r['reported_usage']=={} for r in rows))
            self.assertTrue(all(r['output_chars']==4 and r['estimated_output_tokens']==12 for r in rows))

    async def test_upstream_failure_is_recorded_without_raw_errors(self):
        """Rejected requests remain failures and produce metadata only."""
        with tempfile.TemporaryDirectory() as path:
            provider=Provider(Connection(base_url='https://unit.invalid',model='model'),'private-key')
            with patch.object(Provider,'client',lambda _self:httpx.AsyncClient(base_url='https://unit.invalid/',transport=httpx.MockTransport(lambda request:httpx.Response(401,text='secret-upstream-body')))):
                with usage_scope(Path(path),'route','routing'):
                    with self.assertRaises(ValueError):
                        async for _ in provider.stream([{'role':'user','content':'private-content'}],[]):pass
            text=(Path(path)/'logs/model-usage.jsonl').read_text(encoding='utf-8')
            self.assertEqual(json.loads(text)['status'],'failed')
            self.assertNotIn('private-content',text);self.assertNotIn('secret-upstream-body',text)

    async def test_image_payload_is_not_duplicated_for_text_estimates(self):
        """Image counts stay separate; measurement does not copy megabytes of base64 or mutate requests."""
        payload={'model':'vision','messages':[{'role':'user','content':[{'type':'text','text':'请查看图片'},{'type':'image_url','image_url':{'url':'data:image/png;base64,'+'x'*1000000}}]}],'stream':True}
        measurement=RequestMeasurement(payload)
        self.assertEqual(measurement.values['image_count'],1)
        self.assertLess(measurement.values['input_chars'],1000)
        self.assertGreater(len(payload['messages'][0]['content'][1]['image_url']['url']),1000000)
