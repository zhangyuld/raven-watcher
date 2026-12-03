"""Explicit selection, partial outcomes and source-aware batch lifecycle regression."""
import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from app.modules.cognition.contracts import FactBatchInput
from app.modules.cognition.operations import FactBatchOperations
import test_graph_management as fixtures


class FactBatchTests(unittest.IsolatedAsyncioTestCase):
    """Reuse real source-backed facts in an isolated profile without a model provider."""

    asyncSetUp = fixtures.GraphManagementTests.asyncSetUp
    asyncTearDown = fixtures.GraphManagementTests.asyncTearDown

    async def apply(self, kind, action, identities):
        """Send exactly the chosen facts through the production batch implementation."""
        return await FactBatchOperations(self.service).apply(FactBatchInput(kind=kind, action=action, identities=identities))

    async def test_delete_only_selected_and_cascade_connected_relation(self):
        target, other = [item['id'] for item in self.entities]
        result = await self.apply('entity', 'delete', [target])
        self.assertEqual(result['succeeded'], [target]); self.assertFalse(result['failed'])
        self.assertIsNone(self.repo.find(target)); self.assertIsNone(self.repo.find(self.edge['id']))
        self.assertIsNotNone(self.repo.find(other))

    async def test_relation_retention_and_release_protect_endpoints(self):
        identity = self.edge['id']
        self.assertEqual((await self.apply('relation', 'retain', [identity]))['succeeded'], [identity])
        self.storage.delete_conversation(self.chat['id']); await self.service.reconcile()
        self.assertTrue(self.repo.get(identity, 'relation')['retained'])
        self.assertTrue(all(self.repo.get(row['id'], 'entity')['retained_by_relation'] for row in self.entities))
        result = await self.apply('relation', 'release', [identity])
        self.assertEqual(result['succeeded'], [identity]); self.assertIsNone(self.repo.find(identity))

    async def test_pin_type_validation_and_per_record_rollback(self):
        first, second = [item['id'] for item in self.entities]
        original = self.service.governance.store
        def fail_second(identity, quality):
            """Fail after the actual SQL write to verify the record savepoint rolls back."""
            original(identity, quality)
            if identity == second: raise ValueError('模拟单项失败')
        with patch.object(self.service.governance, 'store', fail_second):
            result = await self.apply('entity', 'pin', [first, second, self.edge['id']])
        self.assertEqual(result['succeeded'], [first]); self.assertEqual(len(result['failed']), 2)
        self.assertTrue(self.service.governance.read(first)['pinned'])
        self.assertFalse(self.service.governance.read(second).get('pinned', False))
        self.assertTrue(any(item['action'] == 'pin' for item in self.repo.get(first, 'entity')['history']))
        await self.apply('entity', 'unpin', [first])
        self.assertFalse(self.service.governance.read(first)['pinned'])

    async def test_confirm_conflicting_memories_keeps_parallel_facts(self):
        source = self.repo.source('message', self.user)
        old = self.repo.save('memory', {'category':'偏好', 'key':'颜色', 'content':'蓝色', 'expires_at':''}, source=source)
        self.repo.review('memory', old['id'], 'confirm')
        new = self.repo.save('memory', {'category':'偏好', 'key':'颜色', 'content':'黑色', 'expires_at':''}, source=source)
        result = await self.apply('memory', 'confirm', [old['id'], new['id']])
        self.assertEqual(result['succeeded'], [new['id']]); self.assertEqual(len(result['skipped']), 1)
        self.assertTrue(all(self.repo.get(row['id'], 'memory')['status']=='confirmed' for row in [old,new]))

    async def test_reject_and_confirm_relation_candidates(self):
        source = self.repo.source('message', self.user)
        candidate = self.repo.save('entity', {'name':'新候选', 'entity_type':'人物', 'aliases':[]}, source=source)
        edge = self.repo.save('relation', {'subject_id':self.entities[0]['id'], 'predicate':'认识', 'object_id':candidate['id']}, source=source)
        await self.apply('relation', 'confirm', [edge['id']])
        self.assertEqual(self.repo.get(candidate['id'], 'entity')['status'], 'confirmed')
        rejected = self.repo.save('entity', {'name':'拒绝候选', 'entity_type':'人物', 'aliases':[]}, source=source)
        result = await self.apply('entity', 'reject', [rejected['id'], candidate['id']])
        self.assertEqual(result['succeeded'], [rejected['id']]); self.assertEqual(len(result['skipped']), 1)
        self.assertEqual(self.repo.get(rejected['id'], 'entity')['status'], 'rejected')


class FactBatchApiTests(unittest.TestCase):
    """Batch writes stay behind the existing account-local authorization boundary."""

    def test_authenticated_explicit_ids_and_bounded_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            with TestClient(create_app(Path(directory), 'batch-secret', Path(__file__).resolve().parents[2], sys.executable)) as client:
                payload = {'kind':'memory', 'action':'delete', 'identities':['missing']}
                self.assertEqual(client.post('/cognition/facts/batch', json=payload).status_code, 401)
                client.headers['Authorization'] = 'Bearer batch-secret'
                memory = client.post('/cognition/memories', json={'category':'测试','key':'键','content':'内容'}).json()
                payload['identities'] = [memory['id']]
                response = client.post('/cognition/facts/batch', json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['succeeded'], [memory['id']])
                for identities in [[], ['same','same'], [' '], [str(i) for i in range(201)]]:
                    response = client.post('/cognition/facts/batch', json={**payload, 'identities':identities})
                    self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(FactBatchInput(kind='memory', action='retain', identities=['x']).action, 'retain')


if __name__ == '__main__':
    unittest.main()
