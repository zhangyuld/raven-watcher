"""Single-persona defaults preserve archived discussions without running their scheduler."""
import unittest
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch
from app import features
from app.modules.providers.client import Provider
import test_discussions as fixtures


class SinglePersonaTests(unittest.TestCase):
    """Use legacy membership with an isolated real API and provider stream."""

    tearDown = fixtures.DiscussionTests.tearDown
    provider = fixtures.DiscussionTests.provider
    records = fixtures.DiscussionTests.records
    start = fixtures.DiscussionTests.start

    def setUp(self):
        """Seed archived multi-member configuration, then use the shipped capability mode."""
        fixtures.DiscussionTests.setUp(self)
        capability = patch('app.features.MULTI_PERSONA_DISCUSSION_ENABLED', False)
        capability.start(); self.addCleanup(capability.stop)

    def test_single_selection_and_disabled_continuation(self):
        """Reject multi-member writes and archived continuation, but permit a single replacement."""
        route = f'/conversations/{self.conversation}'
        response = self.client.put(route+'/persona', json={'persona_ids':['a','b']})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self.client.post(route+'/discussion/continue').status_code, 400)
        response = self.client.put(route+'/persona', json={'persona_ids':['b']})
        self.assertEqual(response.status_code, 200, response.text)
        with patch.object(Provider, 'stream', self.provider()):
            run = self.start(); self.client.get('/runs/'+run['id']+'/events')
        self.assertEqual(self.spoken, ['b']); self.assertEqual(self.routing, 0)
        self.assertFalse(run.get('discussion', False))

    def test_legacy_membership_uses_first_only_without_second_credentials(self):
        """A nonactive archived member cannot block a new turn or receive its memories."""
        self.client.app.state.api_keys.pop('second')
        with patch.object(Provider, 'stream', self.provider()):
            run = self.start(); self.client.get('/runs/'+run['id']+'/events')
        self.assertEqual(self.spoken, ['a']); self.assertEqual(self.routing, 0)
        self.assertFalse(run.get('discussion', False))
        records = self.records()
        self.assertEqual([row['role'] for row in records], ['user','assistant'])
        with sqlite3.connect(Path(self.temporary.name)/'raven-watcher.sqlite3') as database:
            owners = database.execute('SELECT memory_personas FROM messages WHERE id=?', (records[0]['id'],)).fetchone()[0]
        database.close()
        self.assertEqual(json.loads(owners), ['a'])
        conversations = self.client.get('/conversations').json()
        self.assertEqual(next(row for row in conversations if row['id']==self.conversation)['persona_ids'], ['a','b'])

    def test_deleted_member_resolution(self):
        """Pick the first existing legacy member or the default without rewriting history."""
        saved = {'persona_ids':['removed','b','a']}
        self.assertEqual(features.conversation_personas(saved, {'a','b'}, 'a'), ['b'])
        self.assertEqual(saved['persona_ids'], ['removed','b','a'])
        self.assertEqual(features.conversation_personas(saved, set(), 'a'), ['a'])

    def test_new_single_turn_preserves_archived_discussion(self):
        """Opening an old discussion never deletes its participants' saved responses."""
        with patch.object(Provider, 'stream', self.provider()):
            with patch('app.features.MULTI_PERSONA_DISCUSSION_ENABLED', True):
                old = self.start(); self.client.get('/runs/'+old['id']+'/events')
            archived = [(row['id'], row['content']) for row in self.records()]
            self.spoken.clear(); self.routing = 0
            run = self.start('现在只由一个人格回复'); self.client.get('/runs/'+run['id']+'/events')
        self.assertEqual(self.spoken, ['a']); self.assertEqual(self.routing, 0)
        self.assertEqual([(row['id'], row['content']) for row in self.records()[:len(archived)]], archived)


if __name__ == '__main__':
    unittest.main()
