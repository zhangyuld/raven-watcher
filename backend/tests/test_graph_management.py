"""Human graph retention, deletion privacy and staged workbook publication."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from openpyxl import load_workbook
from app.infrastructure.storage import Storage
from app.modules.settings.service import SettingsService
from app.modules.cognition.service import CognitionService
from app.modules.cognition.retention import GraphRetention
from app.modules.cognition.interchange import GraphInterchange


class GraphManagementTests(unittest.IsolatedAsyncioTestCase):
    """Use real SQLite evidence and real workbooks in a disposable account."""

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp.name))
        self.service = CognitionService(self.storage, SettingsService(self.storage), lambda: {})
        self.repo = self.service.repo
        self.retention = GraphRetention(self.repo)
        self.imports = GraphInterchange(self.repo)
        self.chat = self.storage.create_conversation('测试')
        self.storage.create_run(self.chat['id'], '阿七和小朱是朋友。仅用于删除测试的用户原文。', {})
        self.user = self.storage.db.execute("SELECT id FROM messages WHERE role='user'").fetchone()[0]
        source = self.repo.source('message', self.user)
        self.entities = []
        for name in ('阿七', '小朱'):
            item = self.repo.save('entity', {'name': name, 'entity_type': '人物', 'aliases': []}, source=source)
            self.repo.review('entity', item['id'], 'confirm')
            self.entities.append(self.repo.get(item['id'], 'entity'))
        item = self.repo.save('relation', {'subject_id': self.entities[0]['id'], 'predicate': '朋友', 'object_id': self.entities[1]['id']}, source=source)
        self.repo.review('relation', item['id'], 'confirm')
        self.edge = self.repo.get(item['id'], 'relation')
        with self.repo.transaction():
            self.repo.audit(item['id'], 'relation', 'added', {}, {'quote': source['text']}, source)

    async def asyncTearDown(self):
        await self.service.close()
        self.storage.db.close(); self.temp.cleanup()

    async def test_retained_relation_survives_chat_with_clean_provenance(self):
        self.retention.set('relation', self.edge['id'], True)
        self.storage.delete_conversation(self.chat['id'])
        await self.service.reconcile()
        edge = self.repo.get(self.edge['id'], 'relation')
        self.assertTrue(edge['retained'])
        self.assertTrue(all(source['kind'] == 'manual' for source in edge['sources']))
        self.assertNotIn('仅用于删除测试', json.dumps(edge, ensure_ascii=False))
        self.assertTrue(any(change['action'] == 'source_removed' for change in edge['history']))
        self.assertTrue(all(self.repo.get(item['id'], 'entity')['retained_by_relation'] for item in self.entities))
        self.retention.set('relation', edge['id'], False)
        self.assertIsNone(self.repo.find(edge['id']))
        self.assertTrue(all(self.repo.find(item['id']) is None for item in self.entities))

    async def test_independent_roots_and_editing_retained_relation(self):
        self.retention.set('entity', self.entities[0]['id'], True)
        self.retention.set('relation', self.edge['id'], True)
        value = {key: self.edge[key] for key in ('subject_id', 'predicate', 'object_id', 'note', 'valid_from', 'valid_until')}
        value['predicate'] = '同伴'
        saved = self.repo.save('relation', value, self.edge['id'])
        self.assertTrue(saved['retained'])
        self.storage.delete_conversation(self.chat['id']); await self.service.reconcile()
        self.retention.set('relation', self.edge['id'], False)
        self.assertTrue(self.repo.get(self.entities[0]['id'], 'entity')['retained'])
        self.assertIsNone(self.repo.find(self.edge['id']))  # Its unprotected second endpoint has lost every source.
        self.repo.delete('entity', self.entities[0]['id'])
        self.assertIsNone(self.repo.find(self.edge['id']))

    def workbook(self):
        """Fill the user-facing template, including valid, duplicate and invalid rows."""
        book = load_workbook(io.BytesIO(self.imports.template()))
        book['实体'].append(['新人物', '人物', '新人'])
        book['实体'].append(['阿七', '人物', '不能覆盖已有别名'])
        book['关系'].append(['阿七', '人物', '认识', '新人物', '人物', '人工导入', '', ''])
        book['关系'].append(['不存在', '人物', '认识', '阿七', '人物', '', '', ''])
        output = io.BytesIO(); book.save(output)
        return output.getvalue()

    async def test_preview_and_valid_only_atomic_import(self):
        preview = self.imports.preview(self.workbook())
        self.assertEqual((preview['valid'], preview['skipped'], preview['invalid']), (2, 1, 1))
        self.assertEqual(len(self.repo.all('entity')), 2)
        result = self.imports.confirm(preview['preview_id'])
        self.assertEqual((result['entities'], result['relations']), (1, 1))
        with self.assertRaises(ValueError): self.imports.confirm(preview['preview_id'])
        self.assertEqual(self.repo.get(self.entities[0]['id'], 'entity')['aliases'], [])
        self.storage.delete_conversation(self.chat['id']); await self.service.reconcile()
        imported = [item for item in self.repo.all('entity') if item['name'] == '新人物']
        self.assertEqual(len(imported), 1)
        self.assertTrue(any(item['predicate'] == '认识' for item in self.repo.all('relation')))

    async def test_live_changes_require_new_preview_and_formulas_rejected(self):
        preview = self.imports.preview(self.workbook())
        self.repo.save('entity', {'name': '新人物', 'entity_type': '人物', 'aliases': []})
        with self.assertRaisesRegex(ValueError, '变化'): self.imports.confirm(preview['preview_id'])
        book = load_workbook(io.BytesIO(self.imports.template())); book['实体'].append(['=1+1', '人物', ''])
        data = io.BytesIO(); book.save(data)
        with self.assertRaisesRegex(ValueError, '公式'): self.imports.preview(data.getvalue())

    async def test_import_failure_rolls_back_all_valid_rows(self):
        preview = self.imports.preview(self.workbook())
        save = self.repo.save
        def interrupted(kind, *args, **kwargs):
            if kind == 'relation': raise ValueError('模拟保存失败')
            return save(kind, *args, **kwargs)
        with patch.object(self.repo, 'save', interrupted), self.assertRaisesRegex(ValueError, '模拟'):
            self.imports.confirm(preview['preview_id'])
        self.assertEqual(len(self.repo.all('entity')), 2)
        self.assertEqual(len(self.repo.all('relation')), 1)
        self.assertEqual(self.imports.confirm(preview['preview_id'])['relations'], 1)

    async def test_multiple_relations_and_merge_preserve_independent_protection(self):
        second = self.repo.save('relation', {'subject_id': self.entities[1]['id'], 'predicate': '同伴', 'object_id': self.entities[0]['id']}, source=self.repo.source('message', self.user))
        self.repo.review('relation', second['id'], 'confirm')
        self.retention.set('relation', self.edge['id'], True)
        self.retention.set('relation', second['id'], True)
        self.storage.delete_conversation(self.chat['id']); await self.service.reconcile()
        self.retention.set('relation', self.edge['id'], False)
        self.assertIsNotNone(self.repo.find(second['id']))
        self.assertTrue(all(self.repo.find(item['id']) for item in self.entities))
        target = self.repo.save('entity', {'name': '合并目标', 'entity_type': '人物', 'aliases': []})
        self.retention.set('entity', self.entities[0]['id'], True)
        self.repo.scopes.write('entity', self.entities[0]['id'], [])
        self.repo.merge(self.entities[0]['id'], target['id'])
        self.assertTrue(self.repo.get(target['id'], 'entity')['retained'])
        self.assertEqual(self.repo.get(second['id'], 'relation')['object_id'], target['id'])
