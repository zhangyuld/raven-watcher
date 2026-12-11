"""Server paging and full canvas regressions on an isolated, larger-than-legacy-limit graph."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.infrastructure.storage import Storage
from app.modules.cognition.repository import CognitionRepository
from app.modules.cognition.routes import cognition_router


class CognitionPaginationTests(unittest.TestCase):
    """Keep UI pages independent from complete graph data and bounded agent retrieval."""

    def test_canvas_reads_bounded_sql_and_details_remain_available(self):
        """Canvas payload excludes provenance without losing full editable fact details."""
        queries = []
        self.db.set_trace_callback(queries.append)
        try:
            graph = self.repo.canvas_graph()
        finally:
            self.db.set_trace_callback(None)
        self.assertLess(len(queries), 50)
        self.assertEqual(len(graph['entities']), 169)
        self.assertEqual(len(graph['relations']), 225)
        self.assertNotIn('sources', graph['entities'][0])
        self.assertNotIn('history', graph['relations'][0])
        detail = self.repo.get(graph['entities'][0]['id'], 'entity')
        self.assertTrue(detail['sources'])
        filtered = self.repo.canvas_graph('Old hub')
        self.assertEqual(len(filtered['relations']), 225)

    def test_canvas_notifies_memory_mirror_only_when_cleanup_changes_facts(self):
        """An unchanged graph read avoids exporting every memory; actual pruning still synchronizes."""
        callbacks = []
        self.repo.on_changed = lambda: callbacks.append(True)
        self.repo.canvas_graph()
        self.assertEqual(callbacks, [])
        with self.db:
            self.db.execute("DELETE FROM cognition_evidence WHERE owner_id='e0'")
        graph = self.repo.canvas_graph()
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(graph['relations'], [])

    def setUp(self):
        """Seed durable evidence directly to avoid expensive mutation work during fixture creation."""
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp.name))
        self.repo = CognitionRepository(self.storage)
        self.db = self.storage.db
        stamp = '2026-01-01T00:00:00+00:00'
        self.db.execute('INSERT INTO cognition_sources VALUES (?,?,?,?,?,?,?)', ('fixture', 'manual', 'fixture', 'Synthetic fixture', '', '', stamp))
        for i in range(169):
            self.seed(f'e{i}', 'entity', {'name': f'Entity {i:03}', 'entity_type': '测试', 'aliases': ['Old hub'] if i == 0 else []})
        for i in range(225):
            self.seed(f'r{i}', 'relation', {'subject_id': 'e0', 'object_id': f'e{i % 168 + 1}', 'predicate': f'edge {i}', 'note': '', 'valid_from': '', 'valid_until': ''})
        for i in range(201):
            self.seed(f'm{i}', 'memory', {'category': '测试', 'key': f'key{i}', 'content': f'Memory {i:03}', 'expires_at': '', 'persona_id': 'p1' if i % 2 else ''})
        self.db.commit()
        app = FastAPI()
        app.include_router(cognition_router(SimpleNamespace(repo=self.repo)))
        self.client = TestClient(app)

    def tearDown(self):
        """Close only the disposable fixture database."""
        self.client.close()
        self.db.close()
        self.temp.cleanup()

    def seed(self, identity, kind, value, status='confirmed'):
        """Give every synthetic assertion stable manual provenance and creation ordering."""
        table = 'cognition_candidates' if status in {'pending', 'rejected'} else 'cognition_facts'
        evidence = 'cognition_candidate_evidence' if table == 'cognition_candidates' else 'cognition_evidence'
        stamp = '2026-01-01T00:00:00+00:00'
        self.db.execute(f'INSERT INTO {table} VALUES (?,?,?,?,?,?)', (identity, kind, json.dumps(value), status, stamp, stamp))
        self.db.execute(f'INSERT INTO {evidence} VALUES (?,?)', (identity, 'fixture'))

    def test_graph_ownership_filters_before_pagination(self):
        """Show stored ownership and count matching rows before slicing either graph list."""
        for kind, prefix, domain, total in [('entity', 'e', 'entities', 169), ('relation', 'r', 'relations', 225)]:
            with self.db:
                self.repo.scopes.write(kind, f'{prefix}0', [])
                self.repo.scopes.write(kind, f'{prefix}1', ['p1', 'p2'])
                self.repo.scopes.write(kind, f'{prefix}2', ['p1'])
                self.repo.scopes.write(kind, f'{prefix}3', None)
            path = f'/cognition/{domain}'
            page = self.client.get(path, params={'owner_scope': 'persona:p1', 'page_size': 1, 'page': 2}).json()
            self.assertEqual((page['total'], page['page']), (2, 2))
            self.assertEqual(page['items'][0]['scope_owners'], ['p1', 'p2'])
            shared = self.client.get(path, params={'owner_scope': 'shared'}).json()
            self.assertEqual([(item['id'], item['scope_owners']) for item in shared['items']], [(f'{prefix}0', [])])
            unknown = self.client.get(path, params={'owner_scope': 'unassigned', 'page_size': 200}).json()
            self.assertEqual(unknown['total'], total - 3)
            self.assertTrue(all(item['scope_owners'] is None for item in unknown['items']))

    def test_memory_page_reads_conflict_candidates_once(self):
        """Keep conflicts outside the current filter while excluding inactive or unrelated assertions."""
        shared = {'category': 'Project', 'key': 'Location', 'content': 'selected', 'expires_at': ''}
        with self.db:
            self.seed('selected', 'memory', shared, 'pending')
            self.seed('another-page', 'memory', {**shared, 'category': 'PROJECT', 'key': 'location', 'content': 'different'})
            self.seed('same-content', 'memory', shared)
            self.seed('other-owner', 'memory', {**shared, 'content': 'different', 'persona_id': 'p2'})
            self.seed('expired', 'memory', {**shared, 'content': 'different', 'expires_at': '2020-01-01T00:00:00+00:00'})
            self.seed('other-pending', 'memory', {**shared, 'content': 'different'}, 'pending')
        with patch.object(self.repo, 'summaries', wraps=self.repo.summaries) as summaries:
            response = self.client.get('/cognition/memories', params={'status': 'pending'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(sum(call.args == ('memory', 'facts') for call in summaries.call_args_list), 1)
        items = {item['id']: item['conflicts'] for item in response.json()['items']}
        self.assertEqual(items['selected'], [{'id': 'another-page', 'content': 'different'}])
        self.assertEqual(items['other-pending'], [{'id': 'same-content', 'content': 'selected'}])

    def test_graph_list_batches_page_details(self):
        """Keep full evidence, latest history and endpoint ownership within a fixed SQL budget."""
        notifications = []
        self.repo.on_changed = lambda: notifications.append(True)
        with self.db:
            self.repo.scopes.write('entity', 'e0', ['p1'])
            stamp = '2026-01-01T00:00:00+00:00'
            self.db.execute('INSERT INTO cognition_sources VALUES (?,?,?,?,?,?,?)',
                            ('retained', 'manual', 'retention:r0', 'Retained', '', '', stamp))
            self.db.executemany('INSERT INTO cognition_evidence VALUES (?,?)',
                                [('r0', 'retained'), ('e0', 'retained')])
            for revision in range(12):
                self.repo.audit('r0', 'relation', 'edited', {'revision': revision}, {}, {'kind': 'manual', 'origin_id': ''})
        for kind, domain, identity in [('entity', 'entities', 'e0'), ('relation', 'relations', 'r0')]:
            with self.subTest(kind=kind):
                expected = self.repo.get(identity, kind)
                queries = []
                self.db.set_trace_callback(queries.append)
                try:
                    response = self.client.get(f'/cognition/{domain}', params={'page_size': 200})
                finally:
                    self.db.set_trace_callback(None)
                self.assertEqual(response.status_code, 200)
                self.assertLess(len(queries), 50)
                # A relation page of 200 excludes the oldest seeded relations.
                search = self.client.get(f'/cognition/{domain}', params={'query': identity, 'page_size': 200}).json()
                self.assertEqual(next(item for item in search['items'] if item['id'] == identity), expected)
        self.assertEqual(notifications, [])
        with self.db:
            self.db.execute("DELETE FROM cognition_evidence WHERE owner_id='e1'")
        self.assertEqual(self.client.get('/cognition/entities').status_code, 200)
        self.assertEqual(notifications, [True])

    def test_pages_cover_all_three_domains_and_clamp_deleted_tail(self):
        """Fifty-row pages preserve order/count and can reach records beyond the old 200-row cut."""
        for domain, total in [('memories', 201), ('entities', 169), ('relations', 225)]:
            first = self.client.get(f'/cognition/{domain}').json()
            second = self.client.get(f'/cognition/{domain}?page=2').json()
            self.assertEqual((len(first['items']), first['total'], first['page_size']), (50, total, 50))
            self.assertFalse({item['id'] for item in first['items']} & {item['id'] for item in second['items']})
            all_ids = []
            for page in range(1, (total + 49) // 50 + 1):
                all_ids += [item['id'] for item in self.client.get(f'/cognition/{domain}?page={page}').json()['items']]
            self.assertEqual(len(set(all_ids)), total)
        self.assertEqual(self.repo.list('memory', page=5)['items'][0]['id'], 'm0')
        self.repo.delete('memory', 'm0')
        last = self.repo.list('memory', page=5)
        self.assertEqual((last['page'], last['total'], len(last['items'])), (4, 200, 50))

    def test_filters_picker_lookup_and_page_validation(self):
        """Filter before counting, find an old endpoint, and reject unbounded/invalid page sizes."""
        filtered = self.client.get('/cognition/memories?persona_id=p1&page=2&page_size=20').json()
        self.assertEqual((filtered['total'], filtered['page'], len(filtered['items'])), (100, 2, 20))
        results = self.client.get('/cognition/entities?query=Old%20hub&eligible=true&status=confirmed').json()
        self.assertEqual([item['id'] for item in results['items']], ['e0'])
        self.assertEqual(self.client.get('/cognition/entities/e0').json()['name'], 'Entity 000')
        self.assertEqual(self.client.get('/cognition/entities?eligible=true&exclude_id=e0').json()['total'], 168)
        self.seed('pending-node', 'entity', {'name': 'Pending node', 'entity_type': '测试', 'aliases': []}, 'pending')
        self.seed('rejected-node', 'entity', {'name': 'Rejected node', 'entity_type': '测试', 'aliases': []}, 'rejected')
        self.seed('expired-memory', 'memory', {'category': '测试', 'key': 'expired', 'content': 'Past fact', 'expires_at': '2000-01-01T00:00:00+00:00', 'persona_id': ''})
        self.assertEqual(self.client.get('/cognition/entities?area=candidates').json()['total'], 2)
        self.assertEqual(self.client.get('/cognition/entities?eligible=true').json()['total'], 170)
        self.assertEqual(self.client.get('/cognition/memories?status=expired').json()['total'], 1)
        self.assertEqual(len(self.client.get('/cognition/graph').json()['entities']), 169)
        for query in ['page=0', 'page_size=0', 'page_size=201']:
            self.assertEqual(self.client.get('/cognition/entities?' + query).status_code, 422)
        with self.assertRaisesRegex(ValueError, '相同方向'):
            self.repo.save('relation', {'subject_id': 'e0', 'object_id': 'e1', 'predicate': 'edge 0'})

    def test_full_canvas_keeps_old_hub_and_all_edges_agent_stays_bounded(self):
        """The complete canvas includes an old hub while the model's default graph remains bounded."""
        complete = self.client.get('/cognition/graph').json()
        self.assertEqual((len(complete['entities']), len(complete['relations']), complete['truncated']), (169, 225, False))
        self.assertIn('e0', {item['id'] for item in complete['entities']})
        self.assertEqual(sum(item['subject_id'] == 'e0' for item in complete['relations']), 225)
        bounded = self.repo.graph()
        self.assertLessEqual(len(bounded['entities']), 100)
        self.assertLessEqual(len(bounded['relations']), 200)
        self.assertTrue(bounded['truncated'])
        self.client.get('/cognition/entities?page=3&page_size=20')
        self.assertEqual(len(self.client.get('/cognition/graph').json()['relations']), 225)
