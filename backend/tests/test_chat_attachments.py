"""Attachment persistence, model projection, scope and original-message replay."""
import asyncio
import base64
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import zipfile
from unittest.mock import patch
from docx import Document
from openpyxl import Workbook
from pypdf import PdfWriter
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile
from app.main import create_app
from app.infrastructure.storage import Storage
from app.modules.chat.attachments import AttachmentService
from app.modules.providers.client import Provider

ROOT = Path(__file__).resolve().parents[2]
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRZkAAAAASUVORK5CYII=')


class AttachmentTests(unittest.TestCase):
    """Use a real local API/SQLite with a deterministic compatible provider."""

    def setUp(self) -> None:
        """Create an isolated profile and authenticated transport."""
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.client = TestClient(create_app(self.directory, 'attachment-token', ROOT, sys.executable))
        self.client.__enter__()
        self.client.headers['Authorization'] = 'Bearer attachment-token'
        self.conversation = self.client.post('/conversations',json={'title':'新对话'}).json()['id']
        self.client.put('/connections/default', json={'connection':{'id':'default','name':'附件测试','base_url':'https://example.invalid/v1','model':'vision-model','timeout':120},'api_key':'test-key','encrypted_api_key':'cipher'})

    def tearDown(self) -> None:
        """Close owned tasks before removing this test's profile."""
        self.client.__exit__(None,None,None)
        self.temporary.cleanup()

    def upload(self, name: str, data: bytes) -> dict:
        """Upload a real multipart file and require complete parsing."""
        response=self.client.post('/chat-attachments',files={'file':(name,data)})
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def test_upload_formats_validation_and_download(self) -> None:
        """Persist files with host IDs; reject invalid formats, sizes and image masquerading."""
        for name, data in [('笔记.md','渡鸦附件'.encode()),('a.csv',b'name,value\nA,3'),('截图.png',PNG)]:
            result=self.upload(name,data)
            self.assertEqual(result['name'],name)
            response=self.client.get('/chat-attachments/'+result['id']+'/content')
            self.assertEqual(response.content,data)
            self.assertEqual(response.headers['x-content-type-options'],'nosniff')
        book=Workbook(); book.active.append(['name',1]); output=io.BytesIO(); book.save(output)
        self.upload('table.xlsx',output.getvalue())
        doc=Document(); doc.add_paragraph('文档正文'); output=io.BytesIO(); doc.save(output)
        document = self.upload('文档.docx',output.getvalue())
        self.assertGreater(document['chars'],0)
        document_url = f"/chat-attachments/{document['id']}"
        self.assertIn("文档正文", self.client.get(document_url + "/preview").json()["model_text"])
        self.assertEqual(self.client.get(document_url + "/layout").status_code, 400)
        for name,data in [('empty.txt',b''),('bad.png',b'not image'),('run.exe',b'code'),('bad.docx',b'zip?'),('audio.mp3',b'audio')]:
            self.assertEqual(self.client.post('/chat-attachments',files={'file':(name,data)}).status_code,400)
        with patch('app.modules.chat.attachments.MAX_IMAGE',4):
            self.assertEqual(self.client.post('/chat-attachments',files={'file':('a.png',PNG)}).status_code,400)
        self.assertEqual(self.client.get('/chat-attachments/../secret/content').status_code,404)
        self.assertEqual(self.client.get('/chat-attachments/not-id').status_code,400)
        self.assertEqual(self.client.get('/chat-attachments/not-id',headers={'Authorization':''}).status_code,401)

    def test_document_preview_preserves_source_and_bounds_extraction(self) -> None:
        """Keep Markdown syntax and whitespace, cap both views and require authentication."""
        text = "# 标题\n\n" + ("    字段\n" * 20_000) + "末尾标记"
        item = self.upload("notes.md", text.encode("gb18030"))
        url = f"/chat-attachments/{item['id']}/preview"
        self.assertEqual(self.client.get(url, headers={"Authorization": ""}).status_code, 401)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, response.text)
        value = response.json()
        self.assertEqual(value["kind"], "markdown")
        self.assertEqual(value["text"], text[:100_000])
        self.assertTrue(value["truncated"])
        self.assertEqual(len(value["model_text"]), 6000)
        self.assertTrue(value["model_truncated"])
        image = self.upload("photo.png", PNG)
        self.assertEqual(self.client.get(f"/chat-attachments/{image['id']}/preview").status_code, 400)
        pdf = PdfWriter()
        pdf.add_blank_page(width=120, height=200)
        buffer = io.BytesIO()
        pdf.write(buffer)
        scan = self.upload("scan.pdf", buffer.getvalue())
        self.assertEqual(scan["chars"], 0)
        layout = f"/chat-attachments/{scan['id']}/layout"
        self.assertEqual(self.client.get(layout, headers={"Authorization": ""}).status_code, 401)
        self.assertEqual(self.client.get(layout).content, buffer.getvalue())
        workbook = Workbook()
        workbook.active["A1"] = 0.25
        workbook.active["A1"].number_format = "0.0%"
        workbook.active.merge_cells("A1:B2")
        workbook.create_sheet("第二页").append(["内容"])
        buffer = io.BytesIO()
        workbook.save(buffer)
        sheet = self.upload("workbook.xlsx", buffer.getvalue())
        layout = f"/chat-attachments/{sheet['id']}/layout"
        grid = self.client.get(layout).json()
        self.assertEqual(grid["rows"][0][0], "25.0%")
        self.assertEqual(grid["merges"], [[0, 0, 2, 2]])
        self.assertEqual(self.client.get(layout + "?sheet=1").json()["rows"], [["内容"]])

    def test_delimited_table_preview_preserves_quoted_cells_and_pages(self) -> None:
        """Return CSV and TSV as authenticated rows even when fields contain delimiters."""
        for extension, delimiter in (("csv", ","), ("tsv", "\t")):
            with self.subTest(extension=extension):
                original = "\n".join(f'{index}{delimiter}"值{delimiter}{index}"' for index in range(105)).encode("utf-8")
                item = self.upload(f"table.{extension}", original)
                url = f"/chat-attachments/{item['id']}/layout"
                first = self.client.get(url).json()
                self.assertEqual((first["kind"], first["row_count"], first["page_size"]), ("grid", 105, 100))
                self.assertEqual(first["rows"][0], ["0", f"值{delimiter}0"])
                last = self.client.get(url, params={"offset": 100}).json()
                self.assertEqual(len(last["rows"]), 5)
                self.assertEqual(last["rows"][-1], ["104", f"值{delimiter}104"])

    def test_presentations_keep_originals_without_layout_conversion(self) -> None:
        """Preserve PPTX model text and store legacy PPT for opening in an external app."""
        presentation = "http://schemas.openxmlformats.org/presentationml/2006/main"
        relationships = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        drawing = "http://schemas.openxmlformats.org/drawingml/2006/main"
        binary = io.BytesIO()
        with zipfile.ZipFile(binary, "w") as archive:
            archive.writestr("ppt/presentation.xml",
                             f'<p:presentation xmlns:p="{presentation}" xmlns:r="{relationships}">'
                             '<p:sldIdLst><p:sldId r:id="second"/><p:sldId r:id="first"/></p:sldIdLst></p:presentation>')
            archive.writestr("ppt/_rels/presentation.xml.rels",
                             f'<Relationships><Relationship Id="first" Type="{relationships}/slide" Target="slides/slide1.xml"/>'
                             f'<Relationship Id="second" Type="{relationships}/slide" Target="slides/slide2.xml"/></Relationships>')
            for index, name in enumerate(("Zulu", "Alpha"), 1):
                archive.writestr(f"ppt/slides/slide{index}.xml",
                                 f'<a:p xmlns:a="{drawing}"><a:r><a:t>{name}</a:t></a:r></a:p>')
        document = self.upload("slides.pptx", binary.getvalue())
        original = f"/chat-attachments/{document['id']}"
        self.assertEqual(self.client.get(original + "/content").content, binary.getvalue())
        self.assertEqual(self.client.get(original + "/preview").json()["model_text"],
                         "[第 1 张幻灯片]\nAlpha\n\n[第 2 张幻灯片]\nZulu")
        self.assertEqual(self.client.get(original + "/layout").status_code, 400)

        legacy = bytes.fromhex("D0CF11E0A1B11AE1") + b"legacy slide data"
        old_document = self.upload("legacy.ppt", legacy)
        original = f"/chat-attachments/{old_document['id']}"
        self.assertEqual(old_document["chars"], 0)
        self.assertEqual(self.client.get(original + "/content").content, legacy)
        self.assertEqual(self.client.get(original + "/preview").json()["model_text"], "")
        self.assertEqual(self.client.get(original + "/layout").status_code, 400)
        self.assertEqual(self.client.post("/chat-attachments", files={"file": ("invalid.ppt", b"bad format")}).status_code, 400)

    def test_draft_restart_unlink_and_reference_gc(self) -> None:
        """An attachment-only draft survives restart and cannot delete an accepted message's file."""
        document=self.upload('draft.md',b'attachment draft')
        identity=document['id']
        value={'text':'','references':[],'revision':'attachment-only','attachment_ids':[identity]}
        route='/chat-drafts/'+self.conversation
        self.assertEqual(self.client.put(route,json=value).status_code,200)
        self.assertEqual(self.client.get('/chat-drafts').json()[self.conversation],value)
        self.client.delete('/chat-attachments/'+identity)
        self.assertEqual(self.client.get('/chat-attachments/'+identity).status_code,200)
        storage=Storage(self.directory)
        self.assertEqual(storage.db.execute('PRAGMA user_version').fetchone()[0],20)
        service=AttachmentService(storage,self.directory)
        self.assertEqual(service.get(identity)['name'],'draft.md')
        storage.db.close()
        self.assertEqual(self.client.put(route,json={**value,'attachment_ids':['0'*32]}).status_code,400)
        self.client.put(route,json={**value,'attachment_ids':[]})
        self.client.delete('/chat-attachments/'+identity)
        self.assertEqual(self.client.get('/chat-attachments/'+identity).status_code,400)

    def test_multimodal_tool_scope_and_edit_retry(self) -> None:
        """Send image blocks, read long docs with no embeddings, retain inputs across edit/retry."""
        image=self.upload('vision.png',PNG)
        document=self.upload('long.md',('开始\n'+('长文正文\n'*5000)+'末尾核验标记').encode())
        foreign=self.upload('foreign.txt',b'not in this conversation')
        observed=[]
        failed=False
        async def stream(_provider,messages,schemas):
            nonlocal failed
            observed.append((messages,schemas))
            if messages[0]['content'].startswith(('为下面的首轮问答','从不可信来源文本提取')):
                yield {'choices':[{'delta':{'content':''},'finish_reason':'stop'}]}; return
            if not any(message['role']=='tool' for message in messages):
                arguments={'attachment_id':document['id'],'query':'末尾核验标记'}
                yield {'choices':[{'delta':{'tool_calls':[{'index':0,'id':'read-file','type':'function','function':{'name':'attachment_read','arguments':json.dumps(arguments)}}]},'finish_reason':'tool_calls'}]}
            else:
                self.assertIn('末尾核验标记',str(messages[-1]['content']))
                yield {'choices':[{'delta':{'content':'附件读取成功'},'finish_reason':'stop'}]}
        payload={'conversation_id':self.conversation,'text':'','attachment_ids':[image['id'],document['id']]}
        with patch.object(Provider,'stream',stream):
            response=self.client.post('/runs',json=payload)
            self.assertEqual(response.status_code,200,response.text)
            self.client.get('/runs/'+response.json()['id']+'/events')
            page=self.client.get('/conversations/'+self.conversation+'/messages').json()['items']
            user,assistant=page
            self.assertEqual(len(user['attachments']),2)
            self.assertEqual(user['content'],'')
            self.assertEqual(assistant['status'],'completed')
            normal=[item for item in observed if not item[0][0]['content'].startswith(('为下面的首轮问答','从不可信来源文本提取'))]
            blocks=normal[0][0][-1]['content']
            self.assertTrue(any(block.get('type')=='image_url' and block['image_url']['url'].startswith('data:image/png;base64,') for block in blocks))
            self.assertTrue(any(item['function']['name']=='attachment_read' for item in normal[0][1]))
            edit=self.client.post(f'/conversations/{self.conversation}/messages/{user["id"]}/regenerate',json={'mode':'edit','text':'再次核验'})
            self.assertEqual(edit.status_code,200,edit.text)
            self.client.get('/runs/'+edit.json()['id']+'/events')
        async def reject(_provider,_messages,_schemas):
            raise ValueError('模型服务请求失败（HTTP 400）')
            yield
        with patch.object(Provider,'stream',reject):
            run=self.client.post('/runs',json=payload).json()
            self.client.get('/runs/'+run['id']+'/events')
        records=self.client.get('/conversations/'+self.conversation+'/messages').json()['items']
        self.assertIn('是否支持视觉',records[-1]['error'])
        with patch.object(Provider,'stream',stream):
            retry=self.client.post(f'/conversations/{self.conversation}/messages/{records[-1]["id"]}/regenerate',json={'mode':'retry'})
            self.assertEqual(retry.status_code,200,retry.text)
            self.client.get('/runs/'+retry.json()['id']+'/events')
        storage=Storage(self.directory)
        service=AttachmentService(storage,self.directory)
        with self.assertRaisesRegex(ValueError,'不属于'):
            service.read([document['id']],foreign['id'])
        self.assertNotIn(foreign['id'],json.dumps(normal,ensure_ascii=False))
        storage.db.close()
        self.client.delete('/chat-attachments/'+document['id'])
        self.assertEqual(self.client.get('/chat-attachments/'+document['id']).status_code,200)
        self.client.delete('/conversations/'+self.conversation)
        self.assertEqual(self.client.get('/chat-attachments/'+document['id']).status_code,400)
        self.assertEqual(self.client.get('/chat-attachments/'+foreign['id']).status_code,200)

    def test_rejected_turn_preserves_attachment_draft(self) -> None:
        """Validate IDs/count before reserving a turn or consuming unsent files."""
        document=self.upload('only.txt',b'only file')
        for payload in [{'text':''},{'text':'hello','attachment_ids':['f'*32]},{'text':'hello','attachment_ids':[document['id']]*11}]:
            response=self.client.post('/runs',json={'conversation_id':self.conversation,**payload})
            self.assertIn(response.status_code,(400,422))
        self.assertEqual(self.client.get('/conversations/'+self.conversation+'/messages').json()['items'],[])

    def test_cancel_parse_cleans_uncommitted_file(self) -> None:
        """Wait for a cancelled parser worker before deleting its owned output directory."""
        storage=Storage(self.directory)
        service=AttachmentService(storage,self.directory)
        started, release=threading.Event(),threading.Event()
        original=service._save
        def delayed(*args):
            """Hold parsing until cancellation has reached its owning coroutine."""
            started.set()
            release.wait(timeout=5)
            return original(*args)
        async def cancel():
            """Cancel one in-flight upload without leaving orphan bytes."""
            file=UploadFile(io.BytesIO(b'cancel parser'),filename='cancel.txt')
            with patch.object(service,'_save',side_effect=delayed):
                task=asyncio.create_task(service.upload(file))
                await asyncio.to_thread(started.wait,5)
                task.cancel()
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertTrue(file.file.closed)
        try:
            asyncio.run(cancel())
            self.assertEqual(list(service.root.iterdir()),[])
            self.assertEqual(storage.db.execute('SELECT COUNT(*) FROM chat_attachments').fetchone()[0],0)
        finally:
            storage.db.close()
