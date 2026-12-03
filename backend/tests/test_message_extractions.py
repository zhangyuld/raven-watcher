"""Nonblocking per-reply extraction, snapshots and history replacement lifecycle."""

import asyncio
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from app.contracts import RunInput
from app.infrastructure.storage import Storage, now
from app.modules.settings.service import SettingsService
from app.modules.knowledge.service import KnowledgeService
from app.modules.cognition.service import CognitionService
from app.modules.providers.client import Provider
from app.modules.runs.service import RunManager
from app.modules.tools.service import ToolRegistry
from app.modules.skills.service import SkillRegistry

ROOT = Path(__file__).resolve().parents[2]


class BackgroundExtractionTests(unittest.IsolatedAsyncioTestCase):
    """Use real graph completion and source-backed candidate storage with controlled streams."""

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp.name))
        self.preferences = SettingsService(self.storage)
        self.knowledge = KnowledgeService(self.storage, self.preferences, lambda: {})
        self.cognition = CognitionService(self.storage, self.preferences, lambda: {})
        self.storage.save_document("cognition", {"auto_save_memory": False, "auto_save_graph": False})
        self.settings = self.preferences.get()
        self.settings.connection.model = "chat-test"
        self.conversation = self.storage.create_conversation("后台提取")
        self.manager = RunManager(self.storage, ToolRegistry(Path(self.temp.name) / "tools", ROOT / "tools/runner.py", sys.executable), SkillRegistry([ROOT / "skills"], self.storage), self.knowledge, self.cognition)

    async def asyncTearDown(self):
        await self.manager.close()
        await self.cognition.close()
        await self.knowledge.close()
        self.storage.db.close()
        self.temp.cleanup()

    async def test_answer_finishes_before_extraction_and_next_turn_keeps_its_source(self):
        """Blocked extraction must not extend timing, the stream or the next user's submission."""
        entered, release = asyncio.Event(), asyncio.Event()
        async def stream(_provider, messages, _schemas):
            instruction, text = messages[0]["content"], messages[-1]["content"]
            if instruction.startswith("从不可信来源文本提取"):
                if "本次只提取个人" in instruction:
                    if text == "甲喜欢咖啡":
                        entered.set(); await release.wait()
                    content = json.dumps({"memories": [{"category": "偏好", "key": text[0], "content": text, "quote": text}]})
                else:
                    content = '{"entities":[],"relations":[]}'
            else:
                content = "本轮正常回复"
            yield {"choices": [{"delta": {"content": content}, "finish_reason": "stop"}]}
        with patch.object(Provider, "stream", stream):
            first = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="甲喜欢咖啡"), self.settings, "key")
            await asyncio.wait_for(self.manager.runs[first["id"]].task, 1)
            await asyncio.wait_for(entered.wait(), 1)
            self.assertEqual(first["status"], "pending")  # The returned descriptor is a creation snapshot.
            message = self.storage.messages(self.conversation["id"])[-1]
            self.assertEqual(message["status"], "completed")
            self.assertEqual(message["activities"], [])
            self.assertTrue(message["extraction_available"])
            duration = message["duration_ms"]
            events = "".join([event async for event in self.manager.events(first["id"])])
            self.assertIn('"completed"', events)
            self.assertNotIn("提取", events)
            second = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="乙喜欢茶"), self.settings, "key")
            await asyncio.wait_for(self.manager.runs[second["id"]].task, 1)
            self.assertEqual(self.storage.messages(self.conversation["id"])[1]["duration_ms"], duration)
            release.set()
            await asyncio.gather(*list(self.cognition.tasks.values()))
        first_results = self.cognition.message_extractions(first["message_id"])
        second_results = self.cognition.message_extractions(second["message_id"])
        first_memory = next(job for job in first_results["items"] if job["mode"] == "memory")
        second_memory = next(job for job in second_results["items"] if job["mode"] == "memory")
        self.assertEqual(first_memory["result"][0]["content"], "甲喜欢咖啡")
        self.assertEqual(second_memory["result"][0]["content"], "乙喜欢茶")
        self.assertEqual(self.storage.db.execute("SELECT count(*) FROM cognition_facts").fetchone()[0], 0)
        self.assertEqual(self.storage.db.execute("SELECT count(*) FROM cognition_candidates").fetchone()[0], 2)
        restarted = CognitionService(self.storage, self.preferences, lambda: {})
        self.assertEqual(restarted.message_extractions(first["message_id"])["items"], first_results["items"])
        await restarted.close()

    async def test_invalid_candidate_does_not_fail_or_reopen_completed_answer(self):
        """Validation errors belong only to the extraction result, never the answer task."""
        async def stream(_provider, messages, _schemas):
            content = '{"memories":[{"category":"偏好","key":"饮料","content":"伪造","quote":"不在原文"}]}' if messages[0]["content"].startswith("从不可信来源文本提取") else "正常回答"
            yield {"choices": [{"delta": {"content": content}, "finish_reason": "stop"}]}
        with patch.object(Provider, "stream", stream):
            run = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="我喜欢咖啡"), self.settings, "key")
            await self.manager.runs[run["id"]].task
            await asyncio.gather(*list(self.cognition.tasks.values()))
        self.assertEqual(self.storage.messages(self.conversation["id"])[-1]["status"], "completed")
        self.assertEqual(self.storage.messages(self.conversation["id"])[-1]["error"], "")
        memory = next(item for item in self.cognition.message_extractions(run["message_id"])["items"] if item["mode"] == "memory")
        self.assertEqual(memory["status"], "failed")
        self.assertEqual(memory["result"], [])

    async def test_legacy_job_backfill_links_only_the_matching_user_turn(self):
        """Expose old jobs on their actual reply while leaving absent historical snapshots explicit."""
        first = self.storage.create_run(self.conversation["id"], "第一轮用户", {})
        self.storage.update_run(first["id"], "completed", "第一轮回复", "")
        first_user = self.storage.messages(self.conversation["id"])[0]["id"]
        second = self.storage.create_run(self.conversation["id"], "第二轮用户", {})
        self.storage.update_run(second["id"], "completed", "第二轮回复", "")
        second_user = self.storage.messages(self.conversation["id"])[2]["id"]
        with self.storage.db:
            for identity, source_id, mode in (("legacy-memory", first_user, "memory"), ("legacy-graph", second_user, "graph")):
                self.storage.db.execute("INSERT INTO cognition_jobs (id,mode,source_kind,source_id,title,status,count,created_at) VALUES (?,?,'message',?,'历史提取','completed',1,?)", (identity, mode, source_id, now()))
            self.storage.db.execute("INSERT INTO cognition_jobs (id,mode,source_kind,source_id,title,status,count,created_at) VALUES ('stale-before-edit','memory','message',?,'被替换前的任务','completed',1,'2000-01-01T00:00:00+00:00')", (second_user,))
        self.storage.save_document("message_extractions_v1", {})
        upgraded = CognitionService(self.storage, self.preferences, lambda: {})
        first_result = upgraded.message_extractions(first["message_id"])["items"]
        second_result = upgraded.message_extractions(second["message_id"])["items"]
        self.assertEqual([item["id"] for item in first_result], ["legacy-memory"])
        self.assertEqual([item["id"] for item in second_result], ["legacy-graph"])
        self.assertEqual(first_result[0]["result"], [])
        self.assertTrue(self.storage.messages(self.conversation["id"])[1]["extraction_available"])
        await upgraded.close()


class ExtractionHistoryTests(unittest.TestCase):
    """HTTP editing/deletion must stop extraction even after the answer stream has closed."""

    def test_edit_cancels_old_reply_extraction_and_cascades_association(self):
        entered, closed = threading.Event(), threading.Event()
        async def stream(_provider, messages, _schemas):
            extraction = messages[0]["content"].startswith("从不可信来源文本提取")
            if extraction and messages[-1]["content"] == "旧问题":
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    closed.set()
            content = '{"memories":[],"entities":[],"relations":[]}' if extraction else "完成回复"
            yield {"choices": [{"delta": {"content": content}, "finish_reason": "stop"}]}
        with tempfile.TemporaryDirectory() as folder:
            with TestClient(create_app(Path(folder), "test", ROOT, sys.executable)) as client, patch.object(Provider, "stream", stream):
                client.headers["Authorization"] = "Bearer test"
                settings = client.get("/settings").json()
                profile = {**settings["connections"][0], "model": "chat-test"}
                client.put("/connections/default", json={"connection": profile, "api_key": "key", "encrypted_api_key": "cipher"})
                cid = client.post("/conversations", json={"title": "测试"}).json()["id"]
                base = f"/conversations/{cid}"
                run = client.post("/runs", json={"conversation_id": cid, "text": "旧问题"}).json()
                self.assertIn('"completed"', client.get(f"/runs/{run['id']}/events").text)
                self.assertTrue(entered.wait(2))
                records = client.get(base + "/messages").json()["items"]
                old_endpoint = f"/cognition/messages/{run['message_id']}/extractions"
                self.assertEqual(client.get(old_endpoint).status_code, 200)
                response = client.post(base + f"/messages/{records[0]['id']}/regenerate", json={"mode": "edit", "text": "新问题"})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(closed.wait(2))
                self.assertEqual(client.get(old_endpoint).status_code, 400)
                new = response.json()
                client.get(f"/runs/{new['id']}/events")
                self.assertEqual(client.delete(base).status_code, 200)
                self.assertEqual(client.get(f"/cognition/messages/{new['message_id']}/extractions").status_code, 400)
