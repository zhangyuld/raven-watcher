"""Exercise curated tools through the same subprocess boundary used by LangGraph."""
import asyncio
import importlib
import json
import os
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from jsonschema import ValidationError
from app.contracts import ToolDraftInput
from app.main import create_app
from app.modules.tools.service import ToolRegistry

ROOT = Path(__file__).resolve().parents[2]


class BundledToolTests(unittest.IsolatedAsyncioTestCase):
    """Verify registration, persistence, authoring compatibility and file outputs."""

    async def asyncSetUp(self) -> None:
        """Use isolated data and real project dependencies."""
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.registry = ToolRegistry(self.root / "tools", ROOT / "tools/runner.py", sys.executable)

    async def asyncTearDown(self) -> None:
        """Remove only this test's isolated directory."""
        self.temporary.cleanup()

    async def call(self, name: str, params: dict) -> dict:
        """Parse the real child process result."""
        return json.loads(await self.registry.execute(name, params))

    async def test_catalog_activation_and_collision(self) -> None:
        """Never duplicate web/time tools or allow saved code to shadow curated names."""
        entries = self.registry.list()
        self.assertEqual(len(entries), 29)
        self.assertEqual(len({item['name'] for item in entries}), 29)
        self.assertNotIn('fetch_url', {item['name'] for item in entries})
        for name in ('delete_file', 'run_python'):
            with self.assertRaisesRegex(ValueError, '未启用'):
                await self.call(name, {'path': 'missing'})
        self.registry.set_enabled('read_document', False)
        recreated = ToolRegistry(self.root / 'tools', ROOT / 'tools/runner.py', sys.executable)
        self.assertFalse(next(item for item in recreated.list() if item['name']=='read_document')['enabled'])
        with self.assertRaisesRegex(ValueError, '内置'):
            self.registry.save_candidate(ToolDraftInput(name='write_text',description='collision',code='def main(params):\n return {}'))
        with self.assertRaises(ValidationError):
            await self.call('read_spreadsheet', {'path':'a.csv','limit':2001})

    async def test_text_document_and_spreadsheets(self) -> None:
        """Write/read all advertised table formats, Unicode text and a real Word file."""
        text = await self.call('write_text', {'path':'笔记/a.md','text':'渡鸦\n第二行'})
        self.assertTrue(text['verified'])
        self.assertTrue((self.registry.workspace/'笔记/a.md').is_file())
        await self.call('write_text', {'path':'笔记/a.md','text':'第三行','mode':'append'})
        read = await self.call('read_text_file', {'path':'笔记/a.md'})
        self.assertIn('第三行', json.dumps(read, ensure_ascii=False))
        for ext in ('csv','xlsx','xls'):
            written = await self.call('write_spreadsheet', {'path':f'table.{ext}','rows':[['类别','金额'],['A',10],['B',20]]})
            self.assertEqual(len(written['artifacts']),1)
            rows = await self.call('read_spreadsheet', {'path':f'table.{ext}','offset':1,'limit':1})
            self.assertIn('A', json.dumps(rows))
        word = await self.call('write_document', {'path':'报告.docx','text':'# 渡鸦\n审查完成'})
        self.assertTrue(word['ok'])
        document = await self.call('read_document', {'path':'报告.docx'})
        self.assertIn('审查完成', json.dumps(document, ensure_ascii=False))
        await self.call('list_dir', {'path':str(self.registry.workspace)})
        await self.call('find_files', {'path':str(self.registry.workspace),'pattern':'*.docx'})
        await self.call('file_info', {'path':'报告.docx'})
        lunar = await self.call('lunar_date', {'date':'2026-02-17'})
        self.assertEqual(lunar['lunar_month'],1)
        self.assertEqual(lunar['lunar_day'],1)

    async def test_table_transforms_and_immutable_chart(self) -> None:
        """Check actual computed values and generated file references instead of only schemas."""
        await self.call('write_spreadsheet', {'path':'sample.xlsx','rows':[['类别','区域','金额'],['A','东',10],['B','西',20],['A','东',10]]})
        total = await self.call('calc_table', {'path':'sample.xlsx','group_by':'类别','metrics':[{'column':'金额','func':'sum','as':'合计'}]})
        self.assertEqual(next(row['合计'] for row in total['rows'] if row['类别']=='A'),20)
        cases = [
            ('probe_table',{'path':'sample.xlsx'}),
            ('filter_table',{'path':'sample.xlsx','where':[{'column':'金额','op':'gt','value':10}]}),
            ('pivot_table',{'path':'sample.xlsx','row':'类别','col':'区域','value':'金额','func':'sum'}),
            ('lookup_table',{'left_path':'sample.xlsx','right_path':'sample.xlsx','left_key':'类别','right_key':'类别'}),
            ('dedupe_table',{'path':'sample.xlsx','keys':['类别','区域','金额'],'mode':'remove'}),
            ('clean_table',{'path':'sample.xlsx'}),
        ]
        for name, params in cases:
            with self.subTest(name=name):
                result = await self.call(name,params)
                self.assertTrue(result['ok'])
                if result.get('out_path'):
                    self.assertEqual(len(result['artifacts']),1)
        chart = await self.call('draw_chart', {'type':'bar','labels':['甲','乙'],'series':[{'name':'计数','values':[1,2]}],'title':'渡鸦测试'})
        self.assertNotIn('images',chart)
        self.assertLess(len(json.dumps(chart)),2000)
        path, meta = self.registry.bundled.artifact(chart['artifacts'][0]['id'])
        self.assertEqual(path.read_bytes()[:8],b'\x89PNG\r\n\x1a\n')
        self.assertTrue(meta['preview'])
        Path(chart['path']).write_bytes(b'changed')
        self.assertEqual(path.read_bytes()[:8],b'\x89PNG\r\n\x1a\n')
        with self.assertRaises(ValueError):
            self.registry.bundled.artifact('../outside')

    async def test_delete_and_python_guards(self) -> None:
        """Require activation, limit delete paths, normalize script errors and bound output."""
        self.registry.set_enabled('delete_file',True)
        self.registry.set_enabled('run_python',True)
        target = self.registry.workspace/'remove.txt'
        target.write_text('remove')
        for raw in ('../outside', str(target), '.'):
            with self.assertRaises(ValueError):
                await self.call('delete_file',{'path':raw})
        self.assertTrue((await self.call('delete_file',{'path':'remove.txt'}))['deleted'])
        source = self.registry.workspace/'script.py'
        source.write_text('print("raven")')
        result=await self.call('run_python',{'path':'script.py'})
        self.assertIn('raven',result['stdout'])
        outside=ROOT/'.cache'/f'guard-forbidden-{self.root.name}.txt'
        source.write_text(f'from pathlib import Path\nPath({str(outside)!r}).write_text("no")')
        with patch.dict(os.environ,{'XLA_RUNPY_UNRESTRICTED':'1'}):
            with self.assertRaisesRegex(ValueError,'raven_guard'):
                await self.call('run_python',{'path':'script.py'})
        self.assertFalse(outside.exists())
        source.write_text('print("x"*1000000)')
        with self.assertRaisesRegex(ValueError,'超过限制'):
            await self.call('run_python',{'path':'script.py'})

    async def test_skill_subprocess_policy_and_stdout_failure_detail(self) -> None:
        """A script's location never grants permission to start a child process."""
        self.registry.set_enabled('run_python', True)
        script = """import json, subprocess, sys
try:
    child = subprocess.run([sys.executable, '-c', 'print("child ok")'], capture_output=True, text=True, check=True)
except OSError as exc:
    print(json.dumps({"problem": str(exc)}))
    sys.exit(1)
print(child.stdout)
"""
        ordinary = self.registry.workspace / 'task.py'
        ordinary.write_text(script, encoding='utf-8')
        skill = self.registry.workspace.parent / 'skills' / 'example' / 'scripts' / 'task.py'
        skill.parent.mkdir(parents=True)
        skill.write_text(script, encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '退出码 1.*raven_guard'):
            await self.call('run_python', {'path': str(skill)})
        with self.assertRaisesRegex(ValueError, '退出码 1.*raven_guard'):
            await self.call('run_python', {'path': str(ordinary)})
        ordinary.write_text(f'import subprocess, sys\nsubprocess.run([sys.executable, {str(skill)!r}])', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'raven_guard'):
            await self.call('run_python', {'path': str(ordinary)})

    async def test_runtime_skills_are_read_only_to_bundled_tools(self) -> None:
        """Reject a skill write before opening it and keep an existing skill readable."""
        for name in ('read_text_file', 'write_text', 'run_python'):
            self.registry.set_enabled(name, True)
        folder = self.root / 'skills' / 'example'
        folder.mkdir(parents=True)
        skill = folder / 'SKILL.md'
        skill.write_text('original instruction', encoding='utf-8')
        destination = folder / 'probe.py'
        with self.assertRaisesRegex(ValueError, '技能目录只读'):
            await self.call('write_text', {'path': str(destination), 'text': 'print("new")'})
        script = self.registry.workspace / 'task.py'
        script.write_text(f'from pathlib import Path\nPath({str(skill)!r}).write_text("changed")', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '技能目录只读'):
            await self.call('run_python', {'path': str(script)})
        self.assertFalse(destination.exists())
        self.assertEqual(skill.read_text(encoding='utf-8'), 'original instruction')
        await self.call('read_text_file', {'path': str(skill)})

    async def test_native_entry_and_network_failure(self) -> None:
        """main(params) returns JSON directly; network failure cannot masquerade as success."""
        with patch.dict(os.environ,{'RAVEN_WORKSPACE':str(self.registry.workspace)}), patch.object(sys,'path',[str(ROOT/'tools'),*sys.path]):
            write=importlib.import_module('write_text')
            self.assertTrue(write.main({'path':'native.txt','text':'hello'})['ok'])
            module=importlib.import_module('query_ip')
            with patch('urllib.request.urlopen',side_effect=OSError('offline')):
                with self.assertRaises(ValueError):
                    module.main({})

    async def test_network_tools_with_recorded_shapes(self) -> None:
        """Validate parsing and honest errors without relying on changing public sites."""
        with patch.object(sys,'path',[str(ROOT/'tools'),*sys.path]):
            ip = importlib.import_module('query_ip')
            location = importlib.import_module('query_location')
            weather = importlib.import_module('query_weather')
            express = importlib.import_module('query_express')
            with patch('urllib.request.urlopen',return_value=io.BytesIO(b'{"ip":"8.8.8.8"}')):
                self.assertEqual(ip.main({})['ip'],'8.8.8.8')
            payload={'ret':200,'data':{'ip':'8.8.8.8','prov':'fixture','city':'city'}}
            with patch('urllib.request.urlopen',return_value=io.BytesIO(json.dumps(payload).encode())):
                self.assertEqual(location.main({'ip':'8.8.8.8'})['prov'],'fixture')
            html='<h1>合肥天气</h1><p class="now"><b>20</b><span><b>晴</b></span>'
            with patch.object(weather,'fetch',return_value=html):
                self.assertEqual(weather.main({'city':'hefei'})['now']['temp_c'],'20')
            with patch.object(weather,'fetch',return_value='天气网站正在维护'):
                with self.assertRaisesRegex(ValueError,'web_search'):
                    weather.main({'city':'hefei'})
            with patch.object(express,'opener',return_value=object()), patch.object(express,'request',return_value=''), patch.object(express,'detect',return_value=[{'exname':'test'}]), patch.object(express,'query_one',return_value={'success':True,'data':[{'time':'12:00','context':'已签收'}]}):
                self.assertEqual(express.main({'number':'12345678'})['events'][0]['context'],'已签收')


class ArtifactHttpTests(unittest.TestCase):
    """Keep local file access authenticated and identifier based."""
    def test_download_and_authentication(self) -> None:
        """Persisted IDs survive a backend restart without permitting path traversal."""
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            registry=ToolRegistry(root/'tools',ROOT/'tools/runner.py',sys.executable)
            result=asyncio.run(registry.execute('write_text',{'path':'hello.md','text':'raven'}))
            identity=json.loads(result)['artifacts'][0]['id']
            with TestClient(create_app(root,'secret',ROOT,sys.executable)) as client:
                self.assertEqual(client.get(f'/tool-artifacts/{identity}').status_code,401)
                response=client.get(f'/tool-artifacts/{identity}',headers={'Authorization':'Bearer secret'})
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.text,'raven')
                self.assertEqual(client.get('/tool-artifacts/invalid',headers={'Authorization':'Bearer secret'}).status_code,400)

    def test_final_versions_and_readonly_previews(self) -> None:
        """Replace same-path output while retaining distinct same-named files and safe text."""
        from app.modules.tools.artifact_preview import retain_final_artifacts
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = ToolRegistry(root/'tools', ROOT/'tools/runner.py', sys.executable)
            def write(path: str, text: str) -> dict:
                """Create a real immutable snapshot through the tool subprocess."""
                return json.loads(asyncio.run(registry.execute('write_text', {'path': path, 'text': text})))['artifacts'][0]
            first = write('甲/报告.md', '# 初稿')
            second = write('乙/报告.md', '# 另一目录')
            final = write('甲/报告.md', '# 最终稿\n\n<script>alert(1)</script>')
            self.assertEqual(first['output_key'], final['output_key'])
            self.assertNotEqual(second['output_key'], final['output_key'])
            activities = [{'artifacts': [first]}, {'artifacts': [second]}, {'artifacts': [final]}]
            retain_final_artifacts(activities)
            self.assertEqual([item['id'] for activity in activities for item in activity['artifacts']], [second['id'], final['id']])
            with TestClient(create_app(root, 'secret', ROOT, sys.executable)) as client:
                url = f"/tool-artifacts/{final['id']}/preview"
                self.assertEqual(client.get(url).status_code, 401)
                preview = client.get(url, headers={'Authorization': 'Bearer secret'})
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview.json()['kind'], 'markdown')
                self.assertIn('最终稿', preview.json()['text'])
                for extension in ('xlsx', 'xls', 'csv'):
                    table = json.loads(asyncio.run(registry.execute('write_spreadsheet', {'path': f'数据.{extension}', 'rows': [['名称', '数量'], ['渡鸦', 7]]})))['artifacts'][0]
                    response = client.get(f"/tool-artifacts/{table['id']}/preview", headers={'Authorization':'Bearer secret'})
                    self.assertEqual(response.status_code, 200)
                    self.assertIn('渡鸦', response.json()['text'])
                    layout = f"/tool-artifacts/{table['id']}/layout"
                    self.assertEqual(client.get(layout).status_code, 401)
                    grid = client.get(layout, headers={'Authorization':'Bearer secret'})
                    self.assertEqual(grid.status_code, 200, grid.text)
                    self.assertEqual(grid.json()['rows'], [['名称', '数量'], ['渡鸦', '7']])
                word = json.loads(asyncio.run(registry.execute('write_document', {'path':'报告.docx', 'text':'# 文档预览\n\n检查内容'})))['artifacts'][0]
                response = client.get(f"/tool-artifacts/{word['id']}/preview", headers={'Authorization':'Bearer secret'})
                self.assertEqual(response.status_code, 200)
                self.assertIn('检查内容', response.json()['text'])
                # A previous successful snapshot remains immutable for existing references.
                self.assertEqual(client.get(f"/tool-artifacts/{first['id']}", headers={'Authorization':'Bearer secret'}).text, '# 初稿')
