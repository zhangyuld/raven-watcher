"""Verify that model input details reflect the outbound chat requests."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.main import create_app
from app.modules.providers.client import Provider
from app.modules.providers.request_input import project_model_input

ROOT = Path(__file__).resolve().parents[2]
AUTH = {"Authorization": "Bearer test"}


class ModelInputTests(unittest.TestCase):
    def test_records_each_tool_round_and_removes_details_with_reply(self):
        """Capture actual provider input without copying it into message pages."""
        sent = []

        def respond(request):
            body = json.loads(request.content)
            sent.append(body["messages"])
            if len(sent) == 1:
                call = {"index": 0, "id": "clock", "function": {"name": "current_time", "arguments": "{}"}}
                event = {"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": "tool_calls"}]}
            else:
                event = {"choices": [{"delta": {"content": "回复"}, "finish_reason": "stop"}]}
            return httpx.Response(200, text=f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n")

        def provider_client(provider):
            return httpx.AsyncClient(base_url=provider.connection.base_url + "/", transport=httpx.MockTransport(respond))

        with tempfile.TemporaryDirectory() as directory, patch.object(Provider, "client", provider_client):
            with TestClient(create_app(Path(directory), "test", ROOT, sys.executable), headers=AUTH) as client:
                self.assertEqual(client.put("/settings", json={
                    "general_prompt": "先给出结论", "normalize_input": False, "tools_enabled": True,
                }).status_code, 200)
                self.assertEqual(client.put("/cognition/settings", json={
                    "memory_enabled": False, "graph_enabled": False, "automatic_memory": False, "automatic_graph": False,
                    "auto_save_memory": False, "auto_save_graph": False,
                }).status_code, 200)
                self.assertEqual(client.put("/connections/default", json={
                    "connection": {"id": "default", "name": "test", "base_url": "https://example.invalid/v1", "model": "test"},
                    "api_key": "provider-secret", "encrypted_api_key": "cipher",
                }).status_code, 200)
                conversation = client.post("/conversations", json={"title": "固定标题"}).json()["id"]
                response = client.post("/chat/submit", json={
                    "conversation_id": conversation, "text": "查看当前时间", "tool_names": ["current_time"],
                })
                self.assertEqual(response.status_code, 200, response.text)
                run = response.json()["run"]
                client.get(f"/runs/{run['id']}/events")
                path = f"/messages/{run['message_id']}/model-inputs"
                response = client.get(path)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                calls = response.json()
                self.assertEqual([call["stage"] for call in calls], ["reply", "tool"])
                self.assertEqual(calls[0]["entries"][0], {"role": "system", "content": sent[0][0]["content"]})
                self.assertIn("先给出结论", calls[0]["entries"][0]["content"])
                self.assertEqual(calls[1]["entries"][-1], {"role": "tool", "content": sent[1][-1]["content"]})
                self.assertNotIn("provider-secret", response.text)
                messages = client.get(f"/conversations/{conversation}/messages").json()["items"]
                self.assertEqual(messages[-1]["model_request_count"], 2)
                self.assertNotIn("entries", messages[-1])
                self.assertEqual(client.get(f"/messages/{messages[0]['id']}/model-inputs").status_code, 404)
                self.assertEqual(client.get(path, headers={"Authorization": "Bearer invalid"}).status_code, 401)
                self.assertEqual(client.delete(f"/conversations/{conversation}").status_code, 200)
                self.assertEqual(client.get(path).status_code, 404)

    def test_responses_media_and_encrypted_state_are_replaced(self):
        """Keep the actual ordered text without embedding attachment or provider data."""
        request = project_model_input({"model": "test", "input": [
            {"role": "system", "content": "提示词"},
            {"role": "user", "content": [{"type": "input_text", "text": "文件名 demo.png"},
                                         {"type": "input_image", "image_url": "data:opaque-binary"}]},
            {"type": "reasoning", "encrypted_content": "opaque-state"},
            {"type": "function_call", "name": "current_time", "arguments": "{}"},
            {"type": "function_call_output", "output": "客户端时间"},
        ]}, "reply")
        self.assertEqual(request.stage, "tool")
        self.assertEqual([entry.role for entry in request.entries], ["system", "user", "reasoning", "tool_call", "tool"])
        self.assertEqual(request.entries[1].content, "文件名 demo.png\n[图片]")
        self.assertNotIn("opaque", request.model_dump_json())

    def test_document_excerpts_keep_names_and_preserve_user_text(self):
        """Document text is represented by a placeholder in the recorded prompt."""
        header = '\n[附件 ' + 'a' * 32 + '，文件名 "笔记.txt"]\n'
        body = "分析笔记" + header + "共6字符；以下为节选，完整内容可用attachment_read分页或定位关键词。\n文件正文"
        request = project_model_input({"model": "test", "messages": [{"role": "user", "content": body}]}, "reply")
        self.assertEqual(request.entries[0].content, "分析笔记" + header + "[文档节选]\n")
