"""Memory/graph regression tests with real SQLite provenance and LangGraph tools."""

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from app.contracts import RunInput
from app.infrastructure.storage import Storage
from app.modules.settings.service import SettingsService
from app.modules.knowledge.service import KnowledgeService
from app.modules.cognition.service import CognitionService
from app.modules.cognition.repository import CognitionRepository
from app.modules.cognition.contracts import Candidates, ExtractionInput
from app.modules.providers.client import Provider
from app.modules.runs.service import RunManager
from app.modules.tools.service import ToolRegistry
from app.modules.skills.service import SkillRegistry

ROOT = Path(__file__).resolve().parents[2]


class CognitionTests(unittest.IsolatedAsyncioTestCase):
    """Exercise confirmation, privacy, source deletion and model cancellation without vectors."""

    async def test_archived_conversation_keeps_confirmed_facts_available(self):
        """The archive flag must not make the source disappear during reconciliation."""
        memory = self.repo.save("memory", {"category": "偏好", "key": "饮料", "content": "喜欢黑咖啡"}, source=self.source)
        self.repo.review("memory", memory["id"], "confirm")
        entity = self.repo.save("entity", {"name": "渡鸦", "entity_type": "项目", "aliases": []}, source=self.source)
        self.repo.review("entity", entity["id"], "confirm")
        self.storage.set_conversation_archived(self.conversation["id"], True)
        self.repo.reconcile()
        self.assertEqual(self.repo.get(memory["id"], "memory")["status"], "confirmed")
        self.assertEqual(self.repo.source("message", self.user)["text"], self.source["text"])
        self.assertIn(entity["id"], {item["id"] for item in self.repo.graph()["entities"]})

    async def asyncSetUp(self):
        """Create an isolated existing app database and eligible user message."""
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp.name))
        self.preferences = SettingsService(self.storage)
        self.knowledge = KnowledgeService(self.storage, self.preferences, lambda: {})
        self.service = CognitionService(self.storage, self.preferences, lambda: {"default": "test-key"})
        self.knowledge.on_sources_changed = self.service.reconcile
        self.storage.save_document("cognition", {"automatic_memory": False, "automatic_graph": False, "auto_save_memory": False, "auto_save_graph": False})
        self.repo = self.service.repo
        self.conversation = self.storage.create_conversation("测试来源")
        self.run = self.storage.create_run(self.conversation["id"], "我喜欢黑咖啡。渡鸦使用 Vue3。", {})
        self.user = self.storage.db.execute("SELECT id FROM messages WHERE role='user'").fetchone()[0]
        self.source = self.repo.source("message", self.user)

    async def asyncTearDown(self):
        """Drain requests before closing the live WAL database."""
        await self.service.close()
        await self.knowledge.close()
        self.storage.db.close()
        self.temp.cleanup()

    def memory(self, content="喜欢黑咖啡", **kwargs):
        """Create one manual memory with a stable conflict identity."""
        return self.repo.save("memory", {"category": "偏好", "key": "饮料", "content": content, **kwargs})

    def entity(self, name, source=None):
        """Create an entity whose provenance can be independently removed."""
        return self.repo.save("entity", {"name": name, "entity_type": "项目", "aliases": []}, source=source)

    async def test_global_default_auto_stages_both_domains_until_review(self):
        """All conversations extract to separate staging tables; editing a candidate cannot approve it."""
        self.storage.save_document('cognition', {'auto_save_memory': False, 'auto_save_graph': False})
        self.assertEqual(self.storage.conversation(self.conversation['id'])['memory_auto'], 0)
        self.assertTrue(self.service.consent(self.conversation['id'], 'memory'))
        self.assertTrue(self.service.consent(self.conversation['id'], 'graph'))
        settings = self.preferences.get()
        settings.connection.model = 'chat-only'
        settings.tools_enabled = False

        async def streaming(_provider, messages, _schemas):
            """Return exact user-supported candidates without embedding or assistant-derived facts."""
            prompt = messages[0]['content']
            if prompt.startswith('从不可信来源文本提取'):
                self.assertEqual(messages[-1]['content'], '我喜欢黑咖啡。渡鸦使用 Vue3。')
                if '本次只提取个人' in prompt:
                    content = json.dumps({'memories': [{'category': '偏好', 'key': '饮料', 'content': '喜欢黑咖啡', 'quote': '我喜欢黑咖啡'}]})
                else:
                    content = json.dumps({'entities': [{'name': '渡鸦', 'entity_type': '项目', 'quote': '渡鸦'}, {'name': 'Vue3', 'entity_type': '框架', 'quote': 'Vue3'}], 'relations': [{'subject': '渡鸦', 'predicate': '使用', 'object': 'Vue3', 'quote': '渡鸦使用 Vue3'}]})
            else:
                content = '助手喜欢绿茶，这不应成为用户事实'
            yield {'choices': [{'delta': {'content': content}, 'finish_reason': 'stop'}]}

        tools = ToolRegistry(Path(self.temp.name) / 'tools', ROOT / 'tools/runner.py', sys.executable)
        manager = RunManager(self.storage, tools, SkillRegistry([ROOT / 'skills'], self.storage), self.knowledge, self.service)
        with patch.object(Provider, 'stream', streaming), patch('app.modules.knowledge.service.embed', side_effect=AssertionError('Embedding must not run')):
            run = manager.create(RunInput(conversation_id=self.conversation['id'], text='我喜欢黑咖啡。渡鸦使用 Vue3。'), settings, 'key')
            await manager.runs[run['id']].task
            await asyncio.gather(*list(self.service.tasks.values()))
        self.assertEqual(manager.runs[run['id']].view['status'], 'completed')
        self.assertEqual({job['mode'] for job in self.service.jobs()}, {'memory', 'graph'})
        self.assertEqual(self.storage.db.execute('SELECT count(*) FROM cognition_facts').fetchone()[0], 0)
        self.assertEqual(self.storage.db.execute('SELECT count(*) FROM cognition_candidates').fetchone()[0], 4)
        self.assertEqual(self.service.schemas(), [])
        self.assertEqual(self.repo.graph()['entities'], [])
        # Maintenance adds audit columns to facts while candidates retain the base schema.
        with self.storage.db:
            self.storage.db.execute("ALTER TABLE cognition_facts ADD COLUMN created_by TEXT")
        candidate = self.repo.all('memory')[0]
        updated = self.repo.save('memory', {'category': '偏好', 'key': '饮料', 'content': '喜欢不加糖黑咖啡'}, candidate['id'])
        self.assertEqual(updated['status'], 'pending')
        self.assertEqual(self.repo.list('memory', area='facts')['total'], 0)
        self.repo.review('memory', candidate['id'], 'confirm')
        self.assertTrue(self.service.search('memory', run['message_id'], '黑咖啡')['results'])
        relation = self.repo.all('relation')[0]
        edited = self.repo.save('relation', {'subject_id': relation['subject_id'], 'object_id': relation['object_id'], 'predicate': '采用'}, relation['id'])
        self.assertEqual(edited['status'], 'pending')
        self.assertEqual(self.repo.list('relation', area='facts')['total'], 0)
        self.repo.review('relation', relation['id'], 'confirm')
        self.assertEqual(len(self.repo.graph()['relations']), 1)
        self.assertEqual(self.storage.db.execute('SELECT count(*) FROM cognition_candidates').fetchone()[0], 0)
        self.assertEqual(self.storage.db.execute('SELECT count(*) FROM cognition_facts').fetchone()[0], 4)
        await manager.close()

    async def test_legacy_candidates_and_global_preferences_migrate_once(self):
        """Preserve IDs/evidence while moving old pending rows and retain later global opt-outs."""
        confirmed = self.memory()
        candidate = self.repo.save('memory', {'category': '项目', 'key': '框架', 'content': 'Vue3'}, source=self.source)
        row = self.storage.db.execute('SELECT * FROM cognition_candidates WHERE id=?', (candidate['id'],)).fetchone()
        evidence = self.storage.db.execute('SELECT source_id FROM cognition_candidate_evidence WHERE owner_id=?', (candidate['id'],)).fetchall()
        with self.storage.db:
            self.storage.db.execute('INSERT INTO cognition_facts VALUES (?,?,?,?,?,?)', tuple(row))
            for item in evidence:
                self.storage.db.execute('INSERT INTO cognition_evidence VALUES (?,?)', (candidate['id'], item[0]))
            self.storage.db.execute('DELETE FROM cognition_candidates WHERE id=?', (candidate['id'],))
            self.storage.db.execute("DELETE FROM documents WHERE id='cognition_auto_v2'")
        migrated = CognitionService(self.storage, self.preferences, lambda: {})
        self.assertTrue(migrated.settings()['automatic_memory'])
        self.assertTrue(migrated.settings()['automatic_graph'])
        self.assertEqual(migrated.repo.get(candidate['id'], 'memory')['sources'][0]['text'], self.source['text'])
        self.assertEqual(migrated.repo.list('memory', area='facts')['items'][0]['id'], confirmed['id'])
        self.assertEqual(migrated.repo.list('memory', area='candidates')['total'], 1)
        migrated.repo.review('memory', candidate['id'], 'reject')
        self.assertEqual(migrated.repo.record_table(candidate['id']), 'cognition_candidates')
        self.storage.save_document('cognition', {'automatic_memory': False, 'automatic_graph': False})
        restarted = CognitionService(self.storage, self.preferences, lambda: {})
        self.assertFalse(restarted.settings()['automatic_memory'])
        self.assertFalse(restarted.settings()['automatic_graph'])
        await migrated.close()
        await restarted.close()

    async def test_entity_relations_are_filtered_before_pagination(self):
        """Both directions are included regardless of unrelated rows and canvas filters."""
        first = self.entity('渡鸦'); second = self.entity('希灵'); third = self.entity('小朱')
        self.repo.save('relation', {'subject_id': first['id'], 'predicate': '认识', 'object_id': second['id']})
        self.repo.save('relation', {'subject_id': third['id'], 'predicate': '朋友', 'object_id': first['id']})
        self.repo.save('relation', {'subject_id': second['id'], 'predicate': '同伴', 'object_id': third['id']})
        one = self.repo.list('relation', page=1, page_size=1, entity_id=first['id'])
        two = self.repo.list('relation', page=2, page_size=1, entity_id=first['id'])
        self.assertEqual(one['total'], 2); self.assertEqual(two['total'], 2)
        self.assertNotEqual(one['items'][0]['id'], two['items'][0]['id'])
        self.assertTrue(all(first['id'] in (item['subject_id'], item['object_id']) for item in one['items'] + two['items']))
        self.assertEqual(self.repo.list('relation', entity_id='missing')['total'], 0)

    async def test_citation_labels_remain_unique_after_filtered_results(self):
        """Discarding a citation does not reuse a surviving fact's label."""
        facts = [self.entity(name) for name in ('渡鸦', '希灵', '小朱')]
        citations = [self.service.citation(fact, self.run['message_id']) for fact in facts[:2]]
        with self.storage.db:
            self.storage.db.execute('DELETE FROM cognition_citations WHERE id=?', (citations[0]['id'],))
        last = self.service.citation(facts[2], self.run['message_id'])
        self.assertEqual(citations[1]['label'], 'G2')
        self.assertEqual(last['label'], 'G3')

    async def test_conflicts_expiration_and_revision_citations(self):
        """Require explicit conflict decisions and invalidate changed/deleted evidence."""
        first = self.memory()
        second = self.memory("喜欢绿茶")
        self.assertEqual(second["status"], "pending")
        self.assertEqual(second["conflicts"][0]["id"], first["id"])
        with self.assertRaises(ValueError):
            self.repo.review("memory", second["id"], "confirm")
        evidence = self.service.search("memory", self.run["message_id"], "黑咖啡")["results"][0]["citation"]
        self.assertTrue(self.service.preview(evidence["id"])["available"])
        self.repo.review("memory", second["id"], "replace")
        self.assertFalse(self.service.preview(evidence["id"])["available"])
        self.assertEqual(self.repo.get(first["id"], "memory")["status"], "superseded")
        expired = self.repo.save("memory", {"category": "测试", "key": "期限", "content": "过期测试", "expires_at": "2020-01-01"})
        self.assertEqual(expired["status"], "expired")
        self.assertEqual(self.service.search("memory", self.run["message_id"], "过期测试")["results"], [])
        with self.assertRaises(ValueError):
            self.repo.review("memory", expired["id"], "confirm")

    async def test_exact_quotes_candidates_and_multi_source_cascade(self):
        """Never admit invented evidence or assistant text; preserve independent confirmations."""
        with self.assertRaises(ValueError):
            self.repo.source("message", self.run["message_id"])
        invalid = Candidates.model_validate({"memories": [{"category": "偏好", "key": "饮料", "content": "喜欢黑咖啡", "quote": "虚构的原文"}]})
        with self.assertRaises(ValueError):
            self.service.publish_candidates("memory", invalid, self.source, self.source["text"])
        self.assertFalse(self.repo.all("memory"))
        valid = Candidates.model_validate({"memories": [{"category": "偏好", "key": "饮料", "content": "喜欢黑咖啡", "quote": "我喜欢黑咖啡"}]})
        self.service.publish_candidates("memory", valid, self.source, self.source["text"])
        candidate = self.repo.all("memory")[0]
        self.assertFalse(self.service.search("memory", self.run["message_id"], "黑咖啡")["results"])
        self.repo.review("memory", candidate["id"], "confirm")
        second = self.storage.create_conversation("独立来源")
        self.storage.create_run(second["id"], "我喜欢黑咖啡", {})
        user = self.storage.db.execute("SELECT id FROM messages WHERE conversation_id=? AND role='user'", (second["id"],)).fetchone()[0]
        source = self.repo.source("message", user)
        self.service.publish_candidates("memory", valid, source, source["text"])
        pending = next(item for item in self.repo.all("memory") if item["status"] == "pending")
        self.repo.review("memory", pending["id"], "confirm")
        self.assertEqual(len(self.repo.get(candidate["id"], "memory")["sources"]), 2)
        self.storage.delete_conversation(self.conversation["id"])
        await self.service.reconcile()
        self.assertEqual(len(self.repo.get(candidate["id"], "memory")["sources"]), 1)
        self.storage.delete_conversation(second["id"])
        await self.service.reconcile()
        self.assertFalse(self.repo.all("memory"))

    async def test_graph_paths_merge_and_derived_source_removal(self):
        """Traverse aliases and paths; merge preserves support and source loss prunes descendants."""
        memory = self.memory("渡鸦使用 Vue3")
        source = self.repo.source("memory", memory["id"])
        first, second, third = self.entity("渡鸦", source), self.entity("Vue3"), self.entity("TypeScript")
        self.repo.review("entity", first["id"], "confirm")
        for start, end in ((first, second), (second, third)):
            self.repo.save("relation", {"subject_id": start["id"], "predicate": "使用", "object_id": end["id"]}, source=source)
        for edge in self.repo.all("relation"):
            self.repo.review("relation", edge["id"], "confirm")
        graph = self.repo.graph("渡鸦", 2, "TypeScript")
        self.assertEqual(len(graph["relations"]), 2)
        alias = self.entity("Raven")
        self.repo.merge(first["id"], alias["id"])
        self.assertIn("渡鸦", self.repo.get(alias["id"], "entity")["aliases"])
        self.assertEqual(len(self.repo.graph("渡鸦", 2, "TypeScript")["relations"]), 2)
        self.repo.delete("memory", memory["id"])
        self.assertFalse(self.repo.all("relation"))
        self.assertTrue(self.repo.get(alias["id"], "entity"))

    async def test_pending_entity_merge_preserves_pending_relationship(self):
        """Move a candidate's source and relationship without accepting the relationship."""
        memory = self.memory("渡鸦助手使用 Vue3")
        source = self.repo.source("memory", memory["id"])
        candidate = self.entity("渡鸦助手", source)
        other = self.entity("Raven-Watcher", source)
        target = self.entity("渡鸦")
        endpoint = self.entity("Vue3")
        self.repo.scopes.write("entity", candidate["id"], self.repo.scopes.owners("entity", target["id"]))
        edge = self.repo.save("relation", {"subject_id": candidate["id"], "predicate": "使用", "object_id": endpoint["id"]}, source=source)
        loop = self.repo.save("relation", {"subject_id": candidate["id"], "predicate": "同一", "object_id": target["id"]}, source=source)
        self.assertEqual(candidate["status"], "pending")
        self.repo.scopes.write("entity", other["id"], ["private-persona"])
        preview = self.repo.merge_preview(candidate["id"], target["id"], (other["id"],))
        self.assertEqual((preview["relations"], preview["self_loops"]), (2, 1))
        self.assertTrue(preview["scope_mismatch"])
        with self.assertRaisesRegex(ValueError, "归属不同"):
            self.repo.merge(candidate["id"], target["id"], (other["id"],))
        self.assertEqual(self.repo.get(candidate["id"], "entity")["status"], "pending")
        self.assertEqual(self.repo.get(edge["id"], "relation")["subject_id"], candidate["id"])
        self.repo.merge(candidate["id"], target["id"], (other["id"],), align_scope=True)
        merged = self.repo.get(target["id"], "entity")
        self.assertIn("渡鸦助手", merged["aliases"])
        self.assertIn("Raven-Watcher", merged["aliases"])
        self.assertFalse(self.repo.find(other["id"]))
        self.assertTrue(any(item["origin_id"] == memory["id"] for item in merged["sources"]))
        relation = self.repo.get(edge["id"], "relation")
        self.assertEqual((relation["subject_id"], relation["status"]), (target["id"], "pending"))
        self.assertFalse(self.repo.find(loop["id"]))
        self.assertFalse(self.repo.find(candidate["id"]))

    async def test_extraction_cancellable_and_atomic(self):
        """Cancel actual upstream iteration and roll back an invalid graph publication."""
        entered, stopped = asyncio.Event(), asyncio.Event()

        async def blocked(_provider, _messages, _tools):
            """Represent a provider stream with deterministic cancellation observation."""
            entered.set()
            try:
                await asyncio.Event().wait()
                yield {}
            finally:
                stopped.set()

        provider = Provider(self.preferences.get().connection, "test-key")
        with patch.object(Provider, "stream", blocked):
            job = self.service.start(ExtractionInput(mode="memory", source_kind="message", source_id=self.user), provider)
            await asyncio.wait_for(entered.wait(), 3)
            await self.service.cancel(job["id"])
        self.assertTrue(stopped.is_set())
        self.assertEqual(self.service.job(job["id"])["status"], "cancelled")
        self.assertFalse(self.repo.all("memory"))
        self.entity("Vue3")
        valid = {"entities": [{"name": "渡鸦", "entity_type": "项目", "quote": "渡鸦"}, {"name": "Vue3", "entity_type": "项目", "quote": "Vue3"}], "relations": [{"subject": "渡鸦", "predicate": "使用", "object": "Vue3", "quote": "渡鸦使用 Vue3"}]}

        async def extracted(_provider, _messages, _tools):
            """Return a complete valid model JSON response using the real LangChain adapter."""
            yield {"choices": [{"delta": {"content": json.dumps(valid, ensure_ascii=False)}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", extracted):
            job = self.service.start(ExtractionInput(mode="graph", source_kind="message", source_id=self.user), provider)
            await self.service.tasks[job["id"]]
        self.assertEqual(self.service.job(job["id"])["status"], "completed")
        self.assertEqual(self.repo.all("relation")[0]["status"], "pending")

    async def test_auto_opt_in_and_real_graph_tools_no_embeddings(self):
        """Keep automatic extraction off and retain scoped read tools when general tools are disabled."""
        self.assertFalse(self.service.consent(self.conversation["id"]))
        settings = self.preferences.get()
        settings.tools_enabled = False
        settings.connection.model = "test-model"
        self.memory()
        seen = []

        async def streaming(_provider, messages, schemas):
            """Use only the provided memory tool, then cite its actually observed label."""
            seen.append([item["function"]["name"] for item in schemas])
            if messages[-1]["role"] == "tool":
                result = json.loads(messages[-1]["content"])
                self.assertEqual(result["results"][0]["citation"]["label"], "M1")
                yield {"choices": [{"delta": {"content": "你喜欢黑咖啡 [M1]"}, "finish_reason": "stop"}]}
            else:
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call-memory", "function": {"name": "memory_search", "arguments": '{"query":"黑咖啡"}'}}]}, "finish_reason": "tool_calls"}]}

        tools = ToolRegistry(Path(self.temp.name) / "tools", ROOT / "tools/runner.py", sys.executable)
        manager = RunManager(self.storage, tools, SkillRegistry([ROOT / "skills"], self.storage), self.knowledge, self.service)
        with patch.object(Provider, "stream", streaming), patch('app.modules.knowledge.service.embed', side_effect=AssertionError("No embedding requests allowed")):
            run = manager.create(RunInput(conversation_id=self.conversation["id"], text="我喜欢什么饮料"), settings, "test-key")
            await manager.runs[run["id"]].task
        self.assertEqual(manager.runs[run["id"]].view["status"], "completed")
        self.assertEqual(seen, [["memory_search"], ["memory_search"]])
        self.assertFalse(self.service.jobs())
        self.assertEqual(self.storage.messages(self.conversation["id"])[-1]["citations"][0]["kind"], "memory")
        await manager.close()

    async def test_automatic_candidates_and_revoked_consent(self):
        """Extract only the current user text, then revoke consent during a later upstream stream."""
        self.storage.save_document("cognition", {"automatic_memory": True, "automatic_graph": False, "auto_save_memory": False, "auto_save_graph": False})
        self.storage.db.execute("UPDATE conversations SET memory_auto=1 WHERE id=?", (self.conversation["id"],))
        self.storage.db.commit()
        settings = self.preferences.get()
        settings.connection.model = "test-model"
        settings.tools_enabled = False
        tools = ToolRegistry(Path(self.temp.name) / "tools", ROOT / "tools/runner.py", sys.executable)
        manager = RunManager(self.storage, tools, SkillRegistry([ROOT / "skills"], self.storage), self.knowledge, self.service)
        entered, stopped = asyncio.Event(), asyncio.Event()
        blocking = False

        async def streaming(_provider, messages, _schemas):
            """Distinguish the answer from the separate source-only extraction prompt."""
            if messages[0]["content"].startswith("从不可信来源文本提取"):
                self.assertEqual(messages[-1]["content"], "我喜欢黑咖啡")
                if blocking:
                    entered.set()
                    try:
                        await asyncio.Event().wait()
                    finally:
                        stopped.set()
                content = json.dumps({"memories": [{"category": "偏好", "key": "饮料", "content": "喜欢黑咖啡", "quote": "我喜欢黑咖啡"}]})
            else:
                content = "助手虚构的偏好：我喜欢红茶，不能将我当作用户事实"
            yield {"choices": [{"delta": {"content": content}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", streaming):
            run = manager.create(RunInput(conversation_id=self.conversation["id"], text="我喜欢黑咖啡"), settings, "key")
            await manager.runs[run["id"]].task
            await asyncio.gather(*list(self.service.tasks.values()))
            self.assertEqual(self.repo.all("memory")[0]["status"], "pending")
            self.assertNotIn("红茶", json.dumps(self.repo.all("memory"), ensure_ascii=False))
            blocking = True
            run = manager.create(RunInput(conversation_id=self.conversation["id"], text="我喜欢黑咖啡"), settings, "key")
            await asyncio.wait_for(entered.wait(), 3)
            self.storage.save_document("cognition", {"automatic_memory": False, "automatic_graph": False, "auto_save_memory": False, "auto_save_graph": False})
            await self.service.stop_automatic()
            await manager.runs[run["id"]].task
        self.assertTrue(stopped.is_set())
        self.assertEqual(manager.runs[run["id"]].view["status"], "completed", "Stopping extraction must preserve the completed answer")
        self.assertEqual(self.service.jobs()[0]["status"], "cancelled")
        self.assertEqual(len(self.repo.all("memory")), 1)
        await manager.close()

    async def test_invalid_graph_publication_rolls_back_all_candidates(self):
        """Even a late normalized-name collision cannot leave a partially extracted graph."""
        provider = Provider(self.preferences.get().connection, "key")
        payload = {"entities": [{"name": "渡鸦", "entity_type": "项目", "quote": "渡鸦"}, {"name": "渡鸦", "entity_type": "项目", "quote": "渡鸦"}, {"name": "VUE3", "entity_type": "框架", "quote": "Vue3"}, {"name": "Vue3", "entity_type": "框架", "quote": "Vue3"}], "relations": []}
        original_save = self.repo.save
        calls = 0

        def failing_save(*args, **kwargs):
            """Fail after a real first SQLite write to verify the outer savepoint."""
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ValueError("模拟写入失败")
            return original_save(*args, **kwargs)

        async def streaming(_provider, _messages, _schemas):
            """Return source-grounded candidates so the failure occurs during publication."""
            yield {"choices": [{"delta": {"content": json.dumps(payload)}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", streaming), patch.object(self.repo, "save", failing_save):
            job = self.service.start(ExtractionInput(mode="graph", source_kind="message", source_id=self.user), provider)
            await self.service.tasks[job["id"]]
        self.assertEqual(self.service.job(job["id"])["status"], "failed")
        self.assertEqual(self.repo.all("entity"), [])
        self.assertEqual(self.storage.db.execute("SELECT count(*) FROM cognition_evidence").fetchone()[0], 0)

    async def test_document_delete_cleans_only_unsupported_facts(self):
        """Remove document evidence immediately while retaining separately confirmed support."""
        with self.storage.db:
            self.storage.db.execute("INSERT INTO knowledge_libraries (id,name,is_default) VALUES ('lib','资料',0)")
            self.storage.db.execute("INSERT INTO knowledge_documents (id,library_id,name,active_version,indexed_fingerprint) VALUES ('doc','lib','文档','version','')")
            self.storage.db.execute("INSERT INTO knowledge_versions VALUES ('version','doc','hash','.txt',X'01','[]')")
            self.storage.db.execute("INSERT INTO knowledge_chunks VALUES ('chunk','doc','version','我喜欢黑咖啡','第1段',NULL)")
        source = self.repo.source("document", "chunk")
        candidate = self.repo.save("memory", {"category": "偏好", "key": "饮料", "content": "喜欢黑咖啡"}, source=source)
        self.repo.review("memory", candidate["id"], "confirm")
        dependent = self.entity("文档实体", source)
        duplicate = self.memory()
        # Explicitly confirming the identical assertion combines the two independent sources.
        self.repo.review("memory", duplicate["id"], "confirm")
        remaining = self.repo.all("memory")[0]
        self.assertEqual(len(remaining["sources"]), 2)
        await self.knowledge.delete_document("doc")
        self.assertIsNone(self.repo.find(dependent["id"]))
        self.assertEqual(len(self.repo.all("memory")[0]["sources"]), 1)
        self.assertEqual(self.repo.all("memory")[0]["sources"][0]["kind"], "manual")


class CognitionHttpTests(unittest.TestCase):
    """Verify authenticated lifecycle and additive restart persistence."""

    def test_archive_is_reversible_and_preserves_chat_sources(self):
        """Archived conversations leave the sidebar but retain their evidence across restart."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            storage = Storage(path)
            chat = storage.create_conversation("保留来源")
            storage.create_run(chat["id"], "归档后仍然保留的消息", {})
            original = storage.messages(chat["id"])
            storage.db.close()
            headers = {"Authorization": "Bearer test-token"}
            endpoint = f'/conversations/{chat["id"]}/archive'
            with TestClient(create_app(path, "test-token", ROOT, sys.executable)) as client:
                self.assertEqual(client.put(endpoint, json={"archived": True}).status_code, 401)
                self.assertEqual(client.put(endpoint, headers=headers, json={"archived": True}).status_code, 200)
                self.assertEqual(client.get('/conversations', headers=headers).json(), [])
            with TestClient(create_app(path, "test-token", ROOT, sys.executable)) as client:
                self.assertEqual(client.get('/conversations/archived', headers=headers).json()[0]['id'], chat["id"])
                messages = client.get(f'/conversations/{chat["id"]}/messages', headers=headers).json()['items']
                self.assertEqual([item['id'] for item in messages], [item['id'] for item in original])
                self.assertEqual(client.put(endpoint, headers=headers, json={"archived": False}).status_code, 200)
                self.assertEqual(client.get('/conversations/archived', headers=headers).json(), [])
                self.assertEqual(client.get('/conversations', headers=headers).json()[0]['id'], chat["id"])

    def test_crud_settings_restart_and_delete_source(self):
        """Keep existing conversation data while rejecting invalid graph edits and unauthenticated access."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            headers = {"Authorization": "Bearer test-token"}
            app = create_app(path, "test-token", ROOT, sys.executable)
            with TestClient(app) as client:
                self.assertEqual(client.get('/cognition/settings').status_code, 401)
                self.assertTrue(client.get('/cognition/settings', headers=headers).json()['automatic_memory'])
                self.assertTrue(client.get('/cognition/settings', headers=headers).json()['automatic_graph'])
                conversation = client.post('/conversations', headers=headers, json={"title": "旧数据"}).json()
                response = client.post('/cognition/memories', headers=headers, json={"category": "项目", "key": "语言", "content": "Python"})
                self.assertEqual(response.status_code, 200, response.text)
                identity = response.json()['id']
                self.assertEqual(client.post('/cognition/relations', headers=headers, json={"subject_id": "absent", "object_id": "other", "predicate": "使用"}).status_code, 400)
            with TestClient(create_app(path, "test-token", ROOT, sys.executable)) as client:
                self.assertEqual(client.get('/cognition/memories', headers=headers).json()['items'][0]['id'], identity)
                self.assertEqual(client.delete(f'/cognition/facts/memory/{identity}', headers=headers).status_code, 200)
                self.assertEqual(client.get('/cognition/memories', headers=headers).json()['total'], 0)


if __name__ == '__main__':
    unittest.main()
