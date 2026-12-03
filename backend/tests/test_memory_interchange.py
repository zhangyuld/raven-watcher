"""Retention, spreadsheet publication and portable archive preservation without online models."""
import io
import json
import unittest
from unittest.mock import patch
from openpyxl import load_workbook
from app.modules.cognition.memory_interchange import MemoryInterchange
from app.modules.cognition.retention import GraphRetention
from app.modules.cognition.operations import FactBatchOperations
from app.modules.cognition.contracts import FactBatchInput
from app.modules.memory.archives import MemoryArchives
from app.modules.memory.contracts import RestoreInput
import test_persona_memory as fixtures


class MemoryInterchangeTests(unittest.IsolatedAsyncioTestCase):
    """Use real persona namespaces, SQLite, versioned memory files and ZIP backups."""

    asyncSetUp = fixtures.PersonaMemoryTests.asyncSetUp
    asyncTearDown = fixtures.PersonaMemoryTests.asyncTearDown

    def workbook(self, rows):
        """Populate the actual downloadable template rather than an invented workbook shape."""
        book = load_workbook(io.BytesIO(MemoryInterchange(self.cognition).template()))
        for row in rows: book['记忆'].append(row)
        output = io.BytesIO(); book.save(output)
        return output.getvalue()

    def sourced_memory(self, *, expires_at=''):
        """Create an automatically admitted user-source fact without independent manual evidence."""
        self.storage.create_run(self.conversation['id'], '用户喜欢黑咖啡。', {})
        identity = self.storage.db.execute("SELECT id FROM messages WHERE role='user' ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        fact = self.repo.save('memory', {'persona_id':'a','category':'偏好','key':'饮料','content':'黑咖啡','expires_at':expires_at}, source=self.repo.source('message',identity))
        with self.repo.transaction(): self.repo.set_status(fact['id'],'confirmed')
        return self.repo.get(fact['id'],'memory')

    async def test_retention_survives_source_deletion_and_release_forgets(self):
        fact = self.sourced_memory()
        retention = GraphRetention(self.repo); retention.set('memory', fact['id'], True)
        self.storage.delete_conversation(self.conversation['id']); await self.cognition.reconcile()
        saved = self.repo.get(fact['id'],'memory')
        self.assertTrue(saved['retained']); self.assertTrue(all(item['kind']=='manual' for item in saved['sources']))
        self.assertNotIn('用户喜欢黑咖啡。', json.dumps(saved,ensure_ascii=False))
        retention.set('memory',fact['id'],False)
        self.assertIsNone(self.repo.find(fact['id']))

    async def test_expired_retained_memory_is_stored_but_not_active(self):
        fact = self.sourced_memory(expires_at='2020-01-01T00:00:00+00:00')
        result = await FactBatchOperations(self.cognition).apply(FactBatchInput(kind='memory',action='retain',identities=[fact['id']]))
        self.assertEqual(result['succeeded'],[fact['id']])
        await self.cognition.governance.maintain(True)
        saved = self.repo.get(fact['id'],'memory')
        self.assertTrue(saved['retained']); self.assertEqual(saved['status'],'expired'); self.assertFalse(self.repo.active(saved))

    async def test_preview_valid_duplicate_conflict_owner_and_expired_rows(self):
        imports = MemoryInterchange(self.cognition)
        data = self.workbook([['甲','偏好','饮料','咖啡','','是',''],['a','偏好','饮料','咖啡','','',''],['a','偏好','饮料','茶','','否','否'],['','事实','旧信息','历史内容','2020-01-01T00:00:00+00:00','',''],['不存在','偏好','键','值','','',''],['a','偏好','空内容','','','','']])
        preview = imports.preview(data)
        self.assertEqual((preview['valid'],preview['skipped'],preview['invalid']),(3,1,2))
        self.assertEqual(len(self.repo.all('memory')),0)
        result = imports.confirm(preview['preview_id'])
        self.assertEqual(result,{'memories':3,'skipped':1,'invalid':2})
        facts = self.repo.all('memory')
        coffee = next(item for item in facts if item['content']=='咖啡')
        self.assertEqual(coffee['persona_id'],'a'); self.assertTrue(coffee['retained']); self.assertTrue(coffee['quality']['pinned'])
        tea = next(item for item in facts if item['content']=='茶')
        self.assertFalse(tea['retained']); self.assertEqual(tea['status'],'confirmed')
        expired = next(item for item in facts if item['key']=='旧信息')
        self.assertEqual(expired['persona_id'],''); self.assertTrue(expired['retained']); self.assertEqual(expired['status'],'expired')
        self.assertEqual(imports.preview(data)['valid'],0)
        self.assertTrue(self.memory.records())

    async def test_revalidation_and_atomic_rollback(self):
        imports = MemoryInterchange(self.cognition)
        data = self.workbook([['a','事实','一','甲','','',''],['b','事实','二','乙','','','']])
        preview = imports.preview(data)
        original = self.repo.save
        def fail_second(kind,value,**kwargs):
            """Abort after the first real insert to verify all imported rows roll back."""
            if value['key']=='二': raise ValueError('写入失败')
            return original(kind,value,**kwargs)
        with patch.object(self.repo,'save',fail_second):
            with self.assertRaisesRegex(ValueError,'写入失败'): imports.confirm(preview['preview_id'])
        self.assertEqual(self.repo.all('memory'),[])
        settings = self.preferences.get().model_copy(deep=True); settings.personas=[profile for profile in settings.personas if profile.id!='b']
        self.storage.save_document('settings',settings.model_dump())
        with self.assertRaisesRegex(ValueError,'已变化'): imports.confirm(preview['preview_id'])

    async def test_archive_restore_keeps_retention_after_owner_remapping(self):
        fact = self.sourced_memory()
        GraphRetention(self.repo).set('memory',fact['id'],True); self.memory.sync()
        archives = MemoryArchives(self.memory)
        preview = archives.preview(archives.package(['a']))
        result = archives.restore(RestoreInput(preview_id=preview['preview_id'],mapping={'a':'recovered'},create_personas=True))
        self.assertEqual(result['restored'],1)
        restored = next(item for item in self.repo.all('memory') if item.get('persona_id')=='recovered')
        self.assertTrue(restored['retained'])
        self.assertTrue(any(source['origin_id']=='retention:'+restored['id'] for source in restored['sources']))

    async def test_formula_and_owner_ambiguity_are_rejected(self):
        imports = MemoryInterchange(self.cognition)
        with self.assertRaisesRegex(ValueError,'公式'): imports.preview(self.workbook([['a','事实','键','=SUM(1,2)','','','']]))
        settings=self.preferences.get().model_copy(deep=True)
        settings.personas[1].name=settings.personas[0].name
        self.storage.save_document('settings',settings.model_dump())
        preview=imports.preview(self.workbook([['甲','事实','键','内容','','','']]))
        self.assertEqual(preview['invalid'],1)


if __name__=='__main__':
    unittest.main()
