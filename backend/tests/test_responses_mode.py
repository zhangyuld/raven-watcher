"""Protect protocol selection, hosted tools and persisted output at the chat boundary."""

import base64
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.main import create_app
from app.modules.providers.client import Provider
from app.modules.providers.responses import PROBE_PNG, response_input
from app.modules.runs.image_intent import INTENT_PROMPT

ROOT = Path(__file__).resolve().parents[2]


def test_image_error_metadata():
    """Keep upstream diagnostics while suppressing raw provider messages."""
    from app.modules.providers.images import ImageUpstreamError, native_images

    async def check():
        event = {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "server_timeout"},
                 "error": {"code": "image_timeout", "message": "sensitive upstream text"}}}
        transport = httpx.MockTransport(lambda _: httpx.Response(
            200, headers={"x-request-id": "req_test"}, text=f"data: {json.dumps(event)}\n\n"))
        async with httpx.AsyncClient(base_url="https://example.invalid/v1/", transport=transport) as client:
            with unittest.TestCase().assertRaises(ImageUpstreamError) as captured:
                await native_images(client, "test", "test", str)
        assert captured.exception.diagnostics == {"event": "response.incomplete", "code": "image_timeout",
                                                   "reason": "server_timeout", "request_id": "req_test"}
        assert "sensitive" not in str(captured.exception)

    asyncio.run(check())


class ResponsesModeTests(unittest.TestCase):
    def test_upstream_error_metadata(self):
        """Verify the structured error returned by the streaming adapter."""
        test_image_error_metadata()

    def test_verified_configuration_drives_chat_and_persists_hosted_png(self):
        """Start an actual turn on Responses and download its PNG through the app."""
        requests = []
        explicit = "按照这个装扮生成图给我看看"
        description = "写实风全身穿搭照。一位高挑的成年女性站在暖灯下的穿衣镜旁"
        analysis = "给我分析一下这张图片"
        prompt_only = "只帮我写生图提示词"
        search = "联网查找今天的新闻"

        def upstream(request):
            """Accept two hosted capabilities, reject search and simulate a finished image."""
            body = json.loads(request.content)
            requests.append((request.url.path, body))
            output = [{"type": "message", "content": [{"type": "output_text", "text": "OK"}]}]
            if request.url.path.endswith("chat/completions"):
                choices = {"choices": [{"delta": {"content": "Chat"}, "finish_reason": "stop"}]}
                return httpx.Response(200, text=f"data: {json.dumps(choices)}\n\n")
            incoming = body.get("input")
            if isinstance(incoming, list) and incoming and incoming[0].get("content") == INTENT_PROMPT:
                self.assertNotIn("tools", body)
                data = json.loads(incoming[-1]["content"])
                message = data["message"]
                intent = {analysis: "analyze_image", prompt_only: "write_prompt", search: "web_search"}.get(message, "generate_image")
                if message == description:
                    self.assertTrue(any(item["content"] == explicit for item in data["recent"]))
                output[0]["content"][0]["text"] = json.dumps({"intent": intent, "use_context": message == description})
            if body.get("tool_choice") == {"type": "web_search"}:
                self.assertIn({"type": "web_search"}, body["tools"])
                return httpx.Response(400)
            if not body.get("stream") and isinstance(body["input"], list):
                output[0]["content"][0]["text"] = "White"
            if isinstance(body["input"], str) and (body["input"] == explicit or body["input"].endswith(description)):
                self.assertEqual(body["tool_choice"], {"type": "image_generation"})
                image = {"type": "image_generation_call", "result": PROBE_PNG}
                result = {"status": "completed", "output": [image, *output]}
                events = [{"type": "response.output_item.done", "item": image}, {"type": "response.completed", "response": result}]
                return httpx.Response(200, text="".join(f"data: {json.dumps(event)}\n\n" for event in events))
            result = {"status": "completed", "output": output}
            if not body.get("stream"):
                return httpx.Response(200, json=result)
            event = json.dumps({"type": "response.completed", "response": result})
            return httpx.Response(200, text=f"data: {event}\n\n")

        def mock_client(provider):
            """Route the connection through a deterministic local transport."""
            return httpx.AsyncClient(base_url=provider.connection.base_url + "/", transport=httpx.MockTransport(upstream))

        profile = {"id": "default", "name": "mixed", "base_url": "https://responses.example/v1", "model": "multimodal"}
        test_profile = {**profile, "model_mode": "responses"}
        save_profile = {**profile, "model_configurations": {
            "multimodal": {"mode": "responses", "capabilities": []},
        }}
        with tempfile.TemporaryDirectory() as directory, patch.object(Provider, "client", mock_client):
            with TestClient(create_app(Path(directory), "secret", ROOT, sys.executable), headers={"Authorization": "Bearer secret"}) as client:
                value = {"connection": save_profile, "api_key": "synthetic", "encrypted_api_key": "cipher"}
                self.assertEqual(client.put("/connections/default", json=value).status_code, 400)
                verification = client.post("/connections/test", json={"connection": test_profile, "api_key": "synthetic"})
                self.assertEqual(verification.status_code, 200, verification.text)
                self.assertEqual(verification.json()["capabilities"], [])
                self.assertEqual(len(requests), 1)
                self.assertNotIn("tools", requests[0][1])
                self.assertEqual(client.put("/connections/default", json=value).status_code, 200)
                submitted = client.post("/chat/submit", json={"text": explicit, "memory_enabled": False}).json()
                identity = submitted["conversation"]["id"]
                events = client.get(f"/runs/{submitted['run']['id']}/events").text
                self.assertIn("图片已生成", events)
                page = client.get(f"/conversations/{identity}/messages").json()
                assistant = next(item for item in page["items"] if item["role"] == "assistant")
                artifacts = [item for activity in assistant["activities"] for item in activity.get("artifacts", [])]
                self.assertEqual(len(artifacts), 1)
                artifact = artifacts[0]
                self.assertTrue(artifact["preview"])
                download = client.get(f"/tool-artifacts/{artifact['id']}")
                self.assertEqual(download.headers["content-type"], "image/png")
                self.assertEqual(download.content, base64.b64decode(PROBE_PNG))
                for message in (description, analysis, prompt_only, search):
                    turn = client.post("/chat/submit", json={"conversation_id": identity, "text": message}).json()
                    stream = client.get(f"/runs/{turn['run']['id']}/events").text
                    self.assertEqual("图片已生成" in stream, message == description)
                search_requests = [body for _, body in requests if isinstance(body.get("input"), list)
                                   and body["input"][-1].get("content") == search]
                self.assertEqual(len(search_requests), 2)
                self.assertEqual(search_requests[0]["tool_choice"], {"type": "web_search"})
                self.assertNotIn("tool_choice", search_requests[1])
                self.assertTrue(any(isinstance(body.get("input"), str) and body["input"].endswith(description)
                                    and explicit in body["input"] for _, body in requests))
                missing = client.post("/chat/submit", json={"conversation_id": identity, "text": "生成一张照片"}).json()
                missing_events = client.get(f"/runs/{missing['run']['id']}/events").text
                self.assertIn("上游没有返回图片", missing_events)
                self.assertIn('"status": "failed"', missing_events)
                self.assertTrue(any(path.endswith("/responses") and body.get("input") == "生成一张照片"
                                    and body.get("tool_choice") == {"type": "image_generation"} for path, body in requests))
                override = client.put(f"/conversations/{identity}/model", json={
                    "connection_id": "default", "model": "multimodal", "model_mode": "chat_completions",
                })
                self.assertEqual(override.json()["model_mode"], "chat_completions")
                next_turn = client.post("/chat/submit", json={"conversation_id": identity, "text": "继续"}).json()
                client.get(f"/runs/{next_turn['run']['id']}/events")
                self.assertTrue(any(path.endswith("/chat/completions") and body["messages"][-1]["content"] == "继续"
                                    for path, body in requests))

    def test_local_tool_result_continuation_keeps_the_provider_call_identity(self):
        """Keep local function outputs paired with upstream reasoning and call IDs."""
        call = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "local", "arguments": "{}"}
        reasoning = {"type": "reasoning", "id": "rs_1", "encrypted_content": "encrypted"}
        messages = [{"role": "user", "content": "help"}, {"role": "assistant", "tool_calls": [{"id": "call_1"}]},
                    {"role": "tool", "tool_call_id": "call_1", "content": "result"}]
        result = response_input(messages, {"call_1": [reasoning, call]})
        self.assertEqual(result[1:], [reasoning, call, {"type": "function_call_output", "call_id": "call_1", "output": "result"}])
