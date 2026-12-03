"""Automatic fact admission, human priority and conservative graph maintenance."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.infrastructure.storage import Storage
from app.modules.settings.service import SettingsService
from app.modules.knowledge.service import KnowledgeService
from app.modules.cognition.service import CognitionService
from app.modules.cognition.contracts import Candidates, ExtractionInput
from app.modules.cognition.admission import Admission
from app.modules.providers.client import Provider


class AutomaticAdmissionTests(unittest.IsolatedAsyncioTestCase):
    """Use isolated SQLite records and actual evidence-backed publication."""

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp.name))
        self.preferences = SettingsService(self.storage)
        self.knowledge = KnowledgeService(self.storage, self.preferences, lambda: {})
        self.service = CognitionService(self.storage, self.preferences, lambda: {})
        self.repo = self.service.repo
        self.conversation = self.storage.create_conversation("自动维护")
        self.run = self.storage.create_run(self.conversation["id"], "我喜欢咖啡。渡鸦使用Vue3。Raven也是渡鸦。", {})
        self.user = self.storage.db.execute("SELECT id FROM messages WHERE role='user'").fetchone()[0]
        self.source = self.repo.source("message", self.user)

    async def asyncTearDown(self):
        await self.service.close()
        await self.knowledge.close()
        self.storage.db.close()
        self.temp.cleanup()

    def memory(self, content="我喜欢咖啡", **extra):
        """Build a model proposal with independently validated source quote."""
        return {"memories": [{"category": "偏好", "key": "饮料", "content": content, "quote": "我喜欢咖啡", **extra}]}

    def graph(self, name="渡鸦", aliases=None):
        """Build a small graph whose endpoints occur in the selected source."""
        return {"entities": [{"name": name, "entity_type": "项目", "aliases": aliases or [], "quote": name}, {"name": "Vue3", "entity_type": "框架", "quote": "Vue3"}], "relations": [{"subject": name, "predicate": "使用", "object": "Vue3", "quote": "渡鸦使用Vue3"}]}

    def publish(self, mode, value):
        """Exercise the atomic automatic publication boundary without an upstream request."""
        candidates = Candidates.model_validate(value)
        self.service.validate_candidates(mode, candidates, self.source["text"])
        with self.repo.transaction():
            return Admission(self.repo, self.source).publish(mode, candidates)

    async def test_defaults_confirm_graph_memory_and_deduplicate(self):
        self.assertTrue(self.service.settings()["auto_save_memory"])
        self.assertTrue(self.service.settings()["auto_save_graph"])
        _, memory = self.publish("memory", self.memory())
        _, graph = self.publish("graph", self.graph(aliases=["Raven"]))
        self.assertEqual((memory["added"], graph["added"]), (1, 3))
        self.assertEqual(self.storage.db.execute("SELECT count(*) FROM cognition_candidates").fetchone()[0], 0)
        self.assertEqual(len(self.repo.graph()["relations"]), 1)
        self.assertTrue(self.service.search("memory", self.run["message_id"], "咖啡")["results"])
        self.assertEqual(self.publish("memory", self.memory())[1]["reused"], 1)
        self.assertEqual(self.publish("graph", self.graph(name="Raven"))[1]["reused"], 3)
        self.assertEqual(len(self.repo.all("entity")), 2)
        self.assertEqual(len(self.repo.all("relation")), 1)
        self.assertEqual(len(self.repo.all("memory")[0]["history"]), 1)

    async def test_new_evidence_is_attached_and_expiry_update_preserves_identity(self):
        self.publish("memory", self.memory())
        original = self.repo.all("memory")[0]
        self.storage.create_run(self.conversation["id"], self.source["text"], {})
        user = self.storage.db.execute("SELECT id FROM messages WHERE role='user' ORDER BY rowid DESC").fetchone()[0]
        self.source = self.repo.source("message", user)
        self.publish("memory", self.memory(expires_at="2099-01-01T00:00:00Z"))
        fact = self.repo.all("memory")[0]
        self.assertEqual(fact["id"], original["id"])
        self.assertEqual(len(fact["sources"]), 2)
        self.assertEqual(fact["history"][0]["action"], "updated")

    async def test_conflicts_are_visible_without_overwriting(self):
        self.publish("memory", self.memory())
        self.publish("memory", self.memory("我只喜欢茶"))
        self.assertEqual(self.repo.list("memory", area="facts")["total"], 2)
        self.assertEqual(len(self.repo.list("memory")["items"][0]["conflicts"]), 1)
        result = self.service.search("memory", self.run["message_id"], "饮料")
        self.assertTrue(all(item["fact"]["conflicts"] for item in result["results"]))

    async def test_manual_edits_deletes_and_rejections_survive_restart(self):
        self.publish("memory", self.memory())
        fact = self.repo.all("memory")[0]
        self.repo.save("memory", {"category": "偏好", "key": "饮料", "content": "喝无糖咖啡"}, fact["id"])
        self.assertEqual(self.publish("memory", self.memory())[1]["protected"], 1)
        self.assertEqual(self.repo.get(fact["id"], "memory")["content"], "喝无糖咖啡")
        self.repo.delete("memory", fact["id"])
        self.service = CognitionService(self.storage, self.preferences, lambda: {})
        self.repo = self.service.repo
        self.assertEqual(self.publish("memory", self.memory())[1]["blocked"], 1)
        self.assertFalse(self.repo.all("memory"))
        self.publish("graph", self.graph())
        node = next(item for item in self.repo.all("entity") if item["name"] == "渡鸦")
        self.repo.save("entity", {"name": "渡鸦工程", "entity_type": "软件", "aliases": []}, node["id"])
        self.publish("graph", self.graph())
        self.assertEqual(self.repo.get(node["id"], "entity")["name"], "渡鸦工程")
        self.assertEqual(len(self.repo.all("entity")), 2)
        edge = self.repo.all("relation")[0]
        self.repo.delete("relation", edge["id"])
        self.assertEqual(self.publish("graph", self.graph())[1]["blocked"], 1)
        self.repo.delete("entity", node["id"])
        self.publish("graph", self.graph())
        self.assertEqual(len(self.repo.all("entity")), 1)
        self.assertFalse(self.repo.all("relation"))

    async def test_manual_merge_keeps_old_names_pointing_to_survivor(self):
        self.publish("graph", self.graph())
        source = next(item for item in self.repo.all("entity") if item["name"] == "渡鸦")
        target = self.repo.save("entity", {"name": "主项目", "entity_type": "项目"})
        self.repo.scopes.write('entity', target['id'], self.repo.scopes.owners('entity', source['id']))
        self.repo.merge(source["id"], target["id"])
        self.publish("graph", self.graph())
        self.assertEqual(len(self.repo.all("entity")), 2)
        self.assertEqual(self.repo.all("relation")[0]["subject_id"], target["id"])

    async def test_alias_ambiguity_is_skipped_and_batch_validation_is_atomic(self):
        self.publish("graph", self.graph(aliases=["Raven"]))
        other = self.repo.save("entity", {"name": "其他项目", "entity_type": "项目", "aliases": ["Raven"]}, source=self.source)
        self.repo.set_status(other["id"], "confirmed")
        results, summary = self.publish("graph", self.graph(name="Raven"))
        self.assertEqual(summary["skipped"], 2)
        self.assertTrue(any(item.get("reason") == "别名对应多个实体，需人工处理" for item in results))
        invalid = self.graph()
        invalid["relations"][0]["quote"] = "原文没有此句"
        count = len(self.repo.all("entity"))
        with self.assertRaises(ValueError):
            self.publish("graph", invalid)
        self.assertEqual(len(self.repo.all("entity")), count)

    async def test_pending_bulk_confirmation_skips_expired_and_rejected(self):
        self.service.publish_candidates("memory", Candidates.model_validate(self.memory()), self.source, self.source["text"])
        self.service.publish_candidates("memory", Candidates.model_validate(self.memory("过期", expires_at="2000-01-01")), self.source, self.source["text"])
        self.service.publish_candidates("memory", Candidates.model_validate(self.memory("拒绝")), self.source, self.source["text"])
        rejected = next(item for item in self.repo.all("memory") if item["content"] == "拒绝")
        self.repo.review("memory", rejected["id"], "reject")
        outcome = self.service.review_all("memory")
        self.assertEqual((outcome["reviewed"], outcome["skipped"]), (1, 1))
        self.assertEqual(self.repo.get(rejected["id"], "memory")["status"], "rejected")
        self.assertEqual(self.publish("memory", self.memory("拒绝"))[1]["blocked"], 1)
        self.service.publish_candidates("graph", Candidates.model_validate(self.graph()), self.source, self.source["text"])
        self.assertEqual(self.service.review_all("graph")["reviewed"], 3)
        self.assertEqual(len(self.repo.graph()["relations"]), 1)

    async def test_failed_batch_rolls_back_and_source_removal_prunes_history(self):
        original = self.repo.save
        def fail_relation(kind, *args, **kwargs):
            """Simulate a late validation failure after both endpoints have been written."""
            if kind == "relation":
                raise ValueError("关系写入失败")
            return original(kind, *args, **kwargs)
        with patch.object(self.repo, "save", fail_relation), self.assertRaises(ValueError):
            self.publish("graph", self.graph())
        self.assertFalse(self.repo.all("entity"))
        self.assertEqual(self.storage.db.execute("SELECT count(*) FROM cognition_changes").fetchone()[0], 0)
        self.publish("memory", self.memory())
        self.assertTrue(self.repo.all("memory")[0]["history"])
        self.storage.db.execute("DELETE FROM messages WHERE id=?", (self.user,))
        self.repo.reconcile()
        self.assertFalse(self.repo.all("memory"))
        self.assertEqual(self.storage.db.execute("SELECT count(*) FROM cognition_changes").fetchone()[0], 0)

    async def test_current_admission_policy_applies_to_running_job_and_snapshots(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def stream(_provider, _messages, _schemas):
            entered.set()
            await release.wait()
            yield {"choices": [{"delta": {"content": json.dumps(self.memory())}, "finish_reason": "stop"}]}
        provider = Provider(self.preferences.get().connection, "key")
        with patch.object(Provider, "stream", stream):
            job = self.service.start(ExtractionInput(mode="memory", source_kind="message", source_id=self.user), provider)
            await asyncio.wait_for(entered.wait(), 2)
            self.storage.save_document("cognition", {"auto_save_memory": False})
            release.set()
            await self.service.tasks[job["id"]]
            self.assertEqual(self.service.job(job["id"])["admission"], "review")
            self.assertEqual(self.repo.all("memory")[0]["status"], "pending")
            self.storage.save_document("cognition", {"auto_save_memory": True})
            job = self.service.start(ExtractionInput(mode="memory", source_kind="message", source_id=self.user), provider)
            await self.service.tasks[job["id"]]
        completed = self.service.job(job["id"])
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["admission"], "automatic")
        self.assertEqual(completed["summary"]["updated"], 1)
        self.assertEqual(completed["result"][0]["record_id"], self.repo.all("memory")[0]["id"])
        self.assertEqual(self.repo.all("memory")[0]["status"], "confirmed")
