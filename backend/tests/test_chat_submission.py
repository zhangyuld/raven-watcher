"""One-round-trip submission, draft CAS and targeted regeneration contracts."""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from app.modules.providers.client import Provider
from app.modules.chat.moderation import ModerationRejected, ModerationUnavailable

ROOT = Path(__file__).resolve().parents[2]


class ModeratedSubmissionTests(unittest.TestCase):
    def test_blocked_output_is_never_streamed_or_saved_and_policy_is_live(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            registry = directory / 'accounts.json'
            registry.write_text(json.dumps({'accounts': [{'id': 'guest', 'admin': False}]}), encoding='utf-8')
            env = {'RAVEN_ACCOUNT_REGISTRY': str(registry), 'RAVEN_ACCOUNT_ID': 'guest'}

            async def classify(text, images=None):
                if 'service-offline' in text:
                    raise ModerationUnavailable()
                if 'deny-input' in text or text == 'hidden answer':
                    raise ModerationRejected()

            async def stream(_provider, _messages, _tools):
                yield {'choices': [{'delta': {'content': 'hidden '}}]}
                yield {'choices': [{'delta': {'content': 'answer'}, 'finish_reason': 'stop'}]}

            with patch.dict(os.environ, env), patch('app.modules.runs.service.check_content', classify), patch.object(Provider, 'stream', stream):
                with TestClient(create_app(directory, 'test', ROOT, sys.executable), headers={'Authorization': 'Bearer test'}) as client:
                    profile = next(item for item in client.get('/settings').json()['connections'] if item['id'] == 'default')
                    profile['model'] = 'test-model'
                    self.assertEqual(client.put('/connections/default', json={'connection': profile, 'api_key': 'synthetic', 'encrypted_api_key': 'cipher'}).status_code, 200)
                    self.assertEqual(client.post('/chat/submit', json={'text': 'deny-input'}).status_code, 400)
                    self.assertEqual(client.post('/chat/submit', json={'text': 'service-offline'}).status_code, 503)
                    self.assertEqual(client.get('/conversations').json(), [])
                    submitted = client.post('/chat/submit', json={'text': 'allowed'})
                    self.assertEqual(submitted.status_code, 200, submitted.text)
                    data = submitted.json()
                    stream_url = f"/runs/{data['run']['id']}/events"
                    self.assertNotIn('hidden', client.get(stream_url).text)
                    route = f"/conversations/{data['conversation']['id']}/messages"
                    messages = client.get(route).json()['items']
                    self.assertEqual((messages[-1]['status'], messages[-1]['content']), ('failed', ''))
                    rejected = client.post(f"{route}/{messages[0]['id']}/regenerate", json={'mode': 'edit', 'text': 'deny-input'})
                    self.assertEqual(rejected.status_code, 400)
                    self.assertEqual(client.get(route).json()['items'][0]['content'], 'allowed')
                    registry.write_text(json.dumps({'accounts': [{'id': 'guest', 'admin': False, 'moderationEnabled': False}]}), encoding='utf-8')
                    retry = client.post(f"{route}/{messages[-1]['id']}/regenerate", json={'mode': 'retry'})
                    self.assertEqual(retry.status_code, 200, retry.text)
                    self.assertIn('hidden ', client.get(f"/runs/{retry.json()['id']}/events").text)


class SubmissionTests(unittest.TestCase):
    """Avoid sacrificing draft or history integrity to reduce remote round trips."""
    def setUp(self):
        """Start an isolated real application with deterministic model output."""
        self.temp = tempfile.TemporaryDirectory()
        self.client = TestClient(create_app(Path(self.temp.name), 'test', ROOT, sys.executable), headers={'Authorization': 'Bearer test'})
        self.client.__enter__()
        self.client.put('/cognition/settings', json={key: False for key in ['memory_enabled', 'graph_enabled', 'automatic_memory', 'automatic_graph', 'auto_save_memory', 'auto_save_graph']})
        async def stream(_provider, _messages, _tools):
            """Provide valid answer deltas without an external model request."""
            yield {'choices': [{'delta': {'content': 'answer'}}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'stop'}]}
        self.provider = patch.object(Provider, 'stream', stream); self.provider.start()

    def tearDown(self):
        """Drain application tasks before releasing the fixture."""
        self.client.__exit__(None, None, None); self.provider.stop(); self.temp.cleanup()

    def configure(self):
        """Enable only the synthetic default connection."""
        self.client.put('/connections/default', json={'connection': {'id': 'default', 'name': 'test', 'base_url': 'https://example.invalid/v1', 'model': 'test', 'timeout': 120}, 'api_key': 'synthetic', 'encrypted_api_key': 'cipher'})

    def test_failed_initial_submit_preserves_draft_and_removes_empty_conversation(self):
        """A rejected model configuration must not consume scratch input or leave an orphan."""
        draft = {'text': 'keep me', 'references': [], 'revision': 'saved'}
        self.client.put('/chat-drafts/__new__', json=draft)
        response = self.client.post('/chat/submit', json={'text': draft['text'], 'draft_revision': 'new', 'draft_base_revision': 'saved'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get('/chat-drafts').json()['']['text'], 'keep me')
        self.assertEqual(self.client.get('/conversations').json(), [])

    def test_rejected_unsaved_snapshot_is_durable_before_response(self):
        """A quick send followed by immediate reload cannot lose the last unsaved input."""
        response = self.client.post('/chat/submit', json={'text': 'not yet autosaved', 'draft_revision': 'latest', 'draft_references': [{'kind': 'tool', 'id': 'current_time', 'name': '时间', 'description': '查询时间'}]})
        self.assertEqual(response.status_code, 400)
        draft = self.client.get('/chat-drafts').json()['']
        self.assertEqual(draft['text'], 'not yet autosaved')
        self.assertEqual(draft['revision'], 'latest')
        self.assertEqual(draft['references'][0]['id'], 'current_time')

    def test_first_submit_returns_pair_and_consumes_only_known_scratch_revision(self):
        """Bootstrap settings and accepted messages need no separate client writes or reads."""
        self.configure()
        self.client.put('/chat-drafts/__new__', json={'text': 'old autosave', 'references': [], 'revision': 'saved'})
        persona = self.client.get('/settings').json()['default_persona_id']
        response = self.client.post('/chat/submit', json={'text': 'new text', 'draft_revision': 'submitted', 'draft_base_revision': 'saved', 'memory_enabled': False, 'initial_persona_id': persona, 'initial_connection_id': 'default', 'initial_model': 'test'})
        self.assertEqual(response.status_code, 200, response.text)
        value = response.json()
        self.assertEqual([item['role'] for item in value['messages']['items']], ['user', 'assistant'])
        self.assertEqual(value['messages']['items'][0]['content'], 'new text')
        self.assertEqual(value['conversation']['persona_id'], persona)
        self.assertFalse(value['conversation']['memory_enabled'])
        self.assertNotIn('', self.client.get('/chat-drafts').json())

    def test_native_retry_and_lookup_reuse_the_accepted_turn(self):
        """Concurrent retries and a later lookup do not generate a second conversation or run."""
        self.configure()
        payload = {'text': 'one native send', 'client_request_id': 'native-send-1'}
        route = '/chat/submissions/native-send-1'
        self.assertEqual(self.client.get(route).status_code, 404)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: self.client.post('/chat/submit', json=payload), range(2)))
        self.assertEqual([reply.status_code for reply in replies], [200, 200], [reply.text for reply in replies])
        first, replay = (reply.json() for reply in replies)
        self.assertEqual(first['run']['id'], replay['run']['id'])
        self.assertEqual(first['conversation']['id'], replay['conversation']['id'])
        self.assertEqual(len(self.client.get('/conversations').json()), 1)
        self.assertEqual([item['content'] for item in self.client.get(route).json()['messages']['items']][:1], [payload['text']])
        self.assertEqual(self.client.post('/chat/submit', json={**payload, 'text': 'different'}).status_code, 409)
        self.assertEqual(self.client.get(route, headers={'Authorization': ''}).status_code, 401)

    def test_automatic_approval_is_off_by_default_and_only_local_setting_can_change_it(self):
        """Keep local consent when older clients omit it or remote callers send another value."""
        key = "auto_approve_safe_operations"
        defaults = {"normalize_input": True, "tools_enabled": True}
        self.assertIs(self.client.get("/settings").json()[key], False)
        self.assertIs(self.client.put("/settings", json={**defaults, key: True}).json()[key], True)
        self.assertIs(self.client.put("/settings", json=defaults).json()[key], True)
        self.assertIs(self.client.put("/settings", json={**defaults, key: False},
                                      headers={"X-Raven-Upstream-Remote": "1"}).json()[key], True)
        self.assertIs(self.client.put("/settings", json={**defaults, key: False}).json()[key], False)

    def test_global_memory_controls_existing_and_new_turns_without_backfilling(self):
        """Apply account consent to future turns while keeping an earlier disabled message ineligible."""
        self.configure()
        existing = self.client.post('/conversations', json={'title': '旧会话', 'memory_enabled': False}).json()['id']

        def change(enabled: bool) -> None:
            result = self.client.put('/settings', json={
                'normalize_input': True, 'tools_enabled': False, 'cross_session_memory_enabled': enabled,
            })
            self.assertEqual(result.status_code, 200, result.text)
            self.assertIs(self.client.get('/settings').json()['cross_session_memory_enabled'], enabled)

        def submit(text: str, conversation_id: str = '') -> dict:
            result = self.client.post('/chat/submit', json={'conversation_id': conversation_id, 'text': text})
            self.assertEqual(result.status_code, 200, result.text)
            accepted = result.json()
            self.client.get(f"/runs/{accepted['run']['id']}/events")
            return accepted

        change(False)
        disabled_existing = submit('关闭期间的旧会话', existing)
        disabled_new = submit('关闭期间的新会话')
        new_id = disabled_new['conversation']['id']
        change(True)
        enabled_existing = submit('开启后的旧会话', existing)
        source = disabled_new['messages']['items'][0]
        edited = self.client.post(f"/conversations/{new_id}/messages/{source['id']}/regenerate", json={
            'mode': 'edit', 'text': source['content'],
        })
        self.assertEqual(edited.status_code, 200, edited.text)
        self.client.get(f"/runs/{edited.json()['id']}/events")

        database = sqlite3.connect(Path(self.temp.name) / 'raven-watcher.sqlite3')
        try:
            for accepted, allowed in [(disabled_existing, 0), (disabled_new, 0), (enabled_existing, 1)]:
                source = [item for item in accepted['messages']['items'] if item['role'] == 'user'][-1]
                row = database.execute('SELECT memory_allowed FROM messages WHERE id=?', (source['id'],)).fetchone()
                self.assertEqual(row, (allowed,), source['content'])
            snapshot = database.execute('SELECT snapshot FROM runs WHERE id=?', (enabled_existing['run']['id'],)).fetchone()
            self.assertIs(json.loads(snapshot[0])['cross_session_memory_allowed'], True)
        finally:
            database.close()

    def test_native_choices_are_per_conversation_and_affect_the_next_turn(self):
        """Changing persona and model while generating preserves the accepted run's snapshot."""
        self.configure()
        settings = self.client.get('/settings').json()
        other = {**settings['personas'][0], 'id': 'native-secondary', 'name': '工作人格',
                 'assistant_name': '工作助理'}
        self.assertEqual(self.client.put('/personas', json={
            'personas': [*settings['personas'], other], 'default_persona_id': settings['default_persona_id'],
        }).status_code, 200)
        gate = Event()

        async def wait_to_finish(_provider, _messages, _tools):
            while not gate.is_set():
                await asyncio.sleep(.01)
            yield {'choices': [{'delta': {'content': 'answer'}, 'finish_reason': 'stop'}]}

        with patch.object(Provider, 'stream', wait_to_finish):
            try:
                first = self.client.post('/chat/submit', json={'text': 'first', 'client_request_id': 'native-first'}).json()
                identity = first['conversation']['id']
                route = f'/conversations/{identity}'
                self.assertEqual(self.client.get(route + '/active-run').json()['id'], first['run']['id'])
                self.assertEqual(self.client.put(route + '/persona', json={'persona_id': other['id']}).status_code, 200)
                self.assertEqual(self.client.put(route + '/model', json={
                    'connection_id': 'default', 'model': 'next-model',
                }).status_code, 200)
                self.assertEqual(self.client.put(route + '/memory', json={'enabled': False}).status_code, 200)
                observed = self.client.get(route + '/active-run').json()
                self.assertEqual(observed['model'], first['run']['model'])
                self.assertEqual(first['messages']['items'][-1]['assistant_name'], settings['personas'][0]['assistant_name'])
            finally:
                gate.set()
            self.client.get(f"/runs/{first['run']['id']}/observe")
            next_response = self.client.post('/chat/submit', json={
                'conversation_id': identity, 'text': 'next', 'client_request_id': 'native-second',
            })
            self.assertEqual(next_response.status_code, 200, next_response.text)
            next_turn = next_response.json()
            self.assertEqual(next_turn['run']['model'], 'next-model')
            self.assertEqual(next_turn['conversation']['persona_id'], other['id'])
            self.assertFalse(next_turn['conversation']['memory_enabled'])
            self.assertEqual(next_turn['messages']['items'][-1]['assistant_name'], other['assistant_name'])

    def test_unrelated_newer_draft_is_not_consumed(self):
        """An autosave from another window cannot be erased by a stale submission snapshot."""
        self.configure()
        identity = self.client.post('/conversations', json={'title': 'test'}).json()['id']
        self.client.put('/chat-drafts/'+identity, json={'text': 'newer input', 'references': [], 'revision': 'other-window'})
        response = self.client.post('/chat/submit', json={'conversation_id': identity, 'text': 'submitted text', 'draft_revision': 'submitted', 'draft_base_revision': 'older'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.get('/chat-drafts').json()[identity]['revision'], 'other-window')

    def test_regeneration_returns_target_pair_and_stable_user_identity(self):
        """The mobile client can replace one turn without clearing and refetching its history."""
        self.configure()
        first = self.client.post('/chat/submit', json={'text': 'before'}).json()
        self.client.get('/runs/'+first['run']['id']+'/events')
        user = first['messages']['items'][0]['id']
        response = self.client.post('/conversations/'+first['conversation']['id']+'/messages/'+user+'/regenerate?include_messages=true', json={'mode': 'edit', 'text': 'after'})
        self.assertEqual(response.status_code, 200, response.text)
        value = response.json()
        self.assertEqual(value['replace_user_id'], user)
        self.assertEqual(value['messages']['items'][0]['id'], user)
        self.assertEqual(value['messages']['items'][0]['content'], 'after')
        self.assertNotEqual(value['run']['message_id'], first['run']['message_id'])

    def test_user_message_capabilities_survive_reload_and_can_be_removed_on_edit(self):
        """Store the validated tool name and UTF-16 position without changing the text."""
        self.configure()
        self.assertEqual(self.client.put('/settings', json={'tools_enabled': True, 'normalize_input': True}).status_code, 200)
        response = self.client.post('/chat/submit', json={
            'text': '🕒 用它查看时间', 'tool_names': ['current_time'],
            'capability_references': [
                {'kind': 'tool', 'id': 'current_time', 'name': 'untrusted label', 'position': 2},
                {'kind': 'tool', 'id': 'not_selected', 'position': 3},
            ],
        })
        self.assertEqual(response.status_code, 200, response.text)
        turn = response.json()
        expected = [{'kind': 'tool', 'id': 'current_time', 'name': 'current_time', 'position': 2}]
        user = turn['messages']['items'][0]
        self.assertEqual(user['capability_references'], expected)
        self.assertEqual(user['content'], '🕒 用它查看时间')
        self.client.get('/runs/' + turn['run']['id'] + '/events')
        route = '/conversations/' + turn['conversation']['id'] + '/messages'
        self.assertEqual(self.client.get(route).json()['items'][0]['capability_references'], expected)
        edited = self.client.post(f"{route}/{user['id']}/regenerate?include_messages=true",
                                  json={'mode': 'edit', 'text': '查看时间', 'capability_references': []})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()['messages']['items'][0]['capability_references'], [])

    def test_workspace_is_saved_on_first_turn_and_remote_cannot_change_or_approve(self):
        """Keep the work folder in the conversation and reject remote administration."""
        self.configure()
        folder = str(Path(self.temp.name).resolve())
        response = self.client.post('/chat/submit', json={'text': '工作任务', 'initial_workspace': folder})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result['conversation']['workspace_path'], folder)
        remote = {'X-Raven-Upstream-Remote': '1'}
        base = f"/conversations/{result['conversation']['id']}/workspace"
        self.assertEqual(self.client.put(base, json={'path': ''}, headers=remote).status_code, 403)
        self.assertEqual(self.client.post(f"/runs/{result['run']['id']}/workspace-approval/fake", json={'mode': 'deny'}, headers=remote).status_code, 403)
        self.assertEqual(self.client.get('/tools/workspace-approvals', headers=remote).status_code, 403)
        active = base + '-active'
        paused = self.client.put(active, json={'enabled': False}, headers=remote)
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertTrue(paused.json()['workspace_paused'])
        self.assertEqual(paused.json()['workspace_path'], folder)
        restored = self.client.put(active, json={'enabled': True}, headers=remote)
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertFalse(restored.json()['workspace_paused'])
        self.assertEqual(restored.json()['workspace_path'], folder)
        self.assertEqual(self.client.put(base, json={'path': ''}).json()['workspace_path'], '')

    def test_telemetry_rejects_text_and_requires_authentication(self):
        """Interaction diagnostics accept only bounded numeric phases and identifiers."""
        data = {'action': 'send', 'request_id': 'test-request', 'run_id': '', 'outcome': 'failed', 'finished_ms': 30}
        self.assertEqual(self.client.post('/chat/telemetry', json={**data, 'text': 'private'}).status_code, 422)
        self.assertEqual(self.client.post('/chat/telemetry', json=data).status_code, 200)
        self.assertEqual(self.client.post('/chat/submit', json={'text': 'test'}, headers={'Authorization': ''}).status_code, 401)
