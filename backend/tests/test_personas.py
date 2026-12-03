"""Personality migration, immutable message identity and first-turn title behavior."""

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from app.infrastructure.storage import Storage
from app.modules.providers.client import Provider
from app.modules.settings.service import SettingsService
from app.modules.runs.titles import first_turn_title

ROOT = Path(__file__).resolve().parents[2]


class PersonalityTests(unittest.TestCase):
    """Exercise actual settings and chat boundaries without a remote model."""

    def test_new_account_uses_xiling_without_legacy_placeholder(self):
        """Seed three starter profiles even when unrelated settings already exist."""
        for raw in ({}, {"normalize_input": False}):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as folder:
                storage = Storage(Path(folder))
                try:
                    storage.save_document("settings", raw)
                    settings = SettingsService(storage).get()
                    self.assertEqual([item.id for item in settings.personas], ["xiling", "work", "life"])
                    self.assertEqual(settings.default_persona_id, "xiling")
                    self.assertEqual(settings.persona.assistant_name, "希灵使徒")
                finally:
                    storage.db.close()

    def test_existing_personas_receive_missing_xiling_once(self):
        """Upgrade populated profiles without changing their default or restoring later deletions."""
        from app.contracts import Settings, PersonaProfile, PersonaSettingsInput
        with tempfile.TemporaryDirectory() as folder:
            storage = Storage(Path(folder))
            custom = PersonaProfile(id="aqi", name="阿七", assistant_name="阿七", instructions="我的自定义偏好")
            other = PersonaProfile(id="other", name="其他人格")
            original = Settings(personas=[custom, other], default_persona_id="aqi", persona=custom)
            storage.save_document("settings", original.model_dump())
            conversation = storage.create_conversation("原有对话")
            service = SettingsService(storage)
            updated = service.get()
            self.assertEqual([item.id for item in updated.personas], ["xiling", "aqi", "other"])
            self.assertEqual(updated.default_persona_id, "aqi")
            self.assertEqual(updated.persona.assistant_name, "阿七")
            self.assertEqual(updated.personas[1].model_dump(), custom.model_dump())
            self.assertEqual(storage.conversation(conversation["id"])["title"], "原有对话")
            self.assertTrue(storage.document("xiling_persona_v1", {})["migrated"])
            service.save_personas(PersonaSettingsInput(personas=[custom, other], default_persona_id="aqi"))
            storage.db.close()
            storage = Storage(Path(folder))
            self.assertEqual([item.id for item in SettingsService(storage).get().personas], ["aqi", "other"])
            storage.db.close()

    def test_existing_xiling_edits_preserved_and_full_list_defers_upgrade(self):
        """Preserve edited built-ins and defer insertion until there is space without losing data."""
        from app.contracts import Settings, PersonaProfile
        with tempfile.TemporaryDirectory() as folder:
            storage = Storage(Path(folder))
            profiles = [PersonaProfile(id=f"custom_{index}", name=f"人格{index}") for index in range(50)]
            storage.save_document("settings", Settings(personas=profiles, default_persona_id=profiles[0].id).model_dump())
            self.assertEqual(len(SettingsService(storage).get().personas), 50)
            self.assertFalse(storage.document("xiling_persona_v1", {}).get("migrated", False))
            edited = PersonaProfile(id="xiling", name="定制使徒", instructions="保留自定义设定")
            storage.save_document("settings", Settings(personas=[profiles[0], edited], default_persona_id=profiles[0].id).model_dump())
            updated = SettingsService(storage).get()
            self.assertEqual(updated.personas[0].model_dump(), edited.model_dump())
            self.assertEqual(updated.default_persona_id, profiles[0].id)
            self.assertTrue(storage.document("xiling_persona_v1", {})["migrated"])
            storage.db.close()

    def test_legacy_migration_and_starter_deletion_persist(self):
        """Keep custom legacy style and old message identities; seed templates only once."""
        with tempfile.TemporaryDirectory() as folder:
            storage = Storage(Path(folder))
            storage.save_document("settings", {"persona": {"assistant_name": "原助手", "role": "原角色", "instructions": "原偏好"}})
            settings = SettingsService(storage)
            value = settings.get()
            legacy = next(item for item in value.personas if item.id == "default")
            self.assertEqual(legacy.assistant_name, "原助手")
            self.assertEqual(legacy.instructions, "原偏好")
            self.assertEqual(value.default_persona_id, "default")
            self.assertEqual(value.personas[0].id, "xiling")
            self.assertEqual({item.id for item in value.personas}, {"default", "work", "life", "xiling"})
            from app.contracts import PersonaSettingsInput
            settings.save_personas(PersonaSettingsInput(personas=[legacy], default_persona_id="default"))
            storage.db.close()
            storage = Storage(Path(folder))
            self.assertEqual(len(SettingsService(storage).get().personas), 1)
            storage.db.close()

    def test_fresh_default_and_stable_order_preserve_custom_default(self):
        """Fresh installs use the apostle; saving/restarting never reorders by default."""
        from app.contracts import PersonaProfile, PersonaSettingsInput
        with tempfile.TemporaryDirectory() as folder:
            storage = Storage(Path(folder))
            service = SettingsService(storage)
            saved = service.get()
            self.assertEqual(saved.default_persona_id, "xiling")
            self.assertEqual(saved.persona.assistant_name, "希灵使徒")
            apostle = next(item for item in saved.personas if item.id == "xiling")
            custom = PersonaProfile(id="aqi", name="阿七", assistant_name="阿七")
            updated = service.save_personas(PersonaSettingsInput(personas=[custom, apostle], default_persona_id="aqi"))
            self.assertEqual([item.id for item in updated.personas], ["xiling", "aqi"])
            storage.db.close()
            storage = Storage(Path(folder))
            reloaded = SettingsService(storage).get()
            self.assertEqual(reloaded.default_persona_id, "aqi")
            self.assertEqual([item.id for item in reloaded.personas], ["xiling", "aqi"])
            storage.db.close()
    def test_old_message_name_backfill_uses_run_snapshot(self):
        """Schema upgrade freezes the historical name rather than the new global name."""
        with tempfile.TemporaryDirectory() as folder:
            storage = Storage(Path(folder))
            storage.save_document("settings", {"persona": {"assistant_name": "后来改的名字"}})
            cid = storage.create_conversation("已有标题")["id"]
            run = storage.create_run(cid, "问题", {"settings": {"persona": {"assistant_name": "当时的名字"}}})
            storage.update_run(run["id"], "completed", "答案", "")
            storage.db.execute("UPDATE messages SET assistant_name=''")
            interrupted = storage.create_conversation("新对话")["id"]
            storage.create_run(interrupted, "未完成的首轮问题", {})
            storage.db.execute("PRAGMA user_version=9")
            storage.db.commit(); storage.db.close()
            storage = Storage(Path(folder))
            self.assertEqual(storage.messages(cid)[1]["assistant_name"], "当时的名字")
            self.assertEqual(storage.conversation(cid)["title"], "已有标题")
            self.assertEqual(storage.conversation(interrupted)["title_mode"], "generated")
            self.assertEqual(storage.conversation(interrupted)["title"], "未完成的首轮问题")
            storage.db.close()
    def test_per_conversation_snapshot_titles_and_deleted_fallback(self):
        """Changing styles preserves old identity, model choice, title and stored selections."""
        observed = []
        title_calls = []

        async def stream(provider, messages, tools):
            """Handle titles and normal replies as distinct real provider requests."""
            if messages[0]["content"].startswith("为下面的首轮问答"):
                title_calls.append(messages)
                yield {"choices": [{"delta": {"content": "项目排查与修复"}}]}
                return
            observed.append((provider.connection.model, messages[0]["content"]))
            yield {"choices": [{"delta": {"content": "正常回复"}, "finish_reason": "stop"}]}

        with tempfile.TemporaryDirectory() as folder:
            with TestClient(create_app(Path(folder), "test", ROOT, sys.executable)) as client, patch.object(Provider, "stream", stream):
                client.headers["Authorization"] = "Bearer test"
                settings = client.get("/settings").json()
                profile = {**settings["connections"][0], "model": "chat-only"}
                client.put("/connections/default", json={"connection": profile, "api_key": "test", "encrypted_api_key": "cipher"})
                client.put("/cognition/settings", json={"memory_enabled": True, "graph_enabled": True, "automatic_memory": False, "automatic_graph": False})
                cid = client.post("/conversations", json={}).json()["id"]
                base = f"/conversations/{cid}"
                self.assertEqual(client.put(base + "/persona", json={"persona_id": "xiling"}).status_code, 200)
                self.assertEqual(client.put(base + "/persona", json={"persona_id": "absent"}).status_code, 400)
                def turn(text):
                    """Submit and consume the actual task's SSE until terminal persistence."""
                    response = client.post("/runs", json={"conversation_id": cid, "text": text})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertIn('"completed"', client.get(f"/runs/{response.json()['id']}/events").text)
                turn("帮我排查项目问题")
                self.assertIn("指挥官", observed[0][1])
                self.assertEqual(client.get("/conversations").json()[0]["title"], "项目排查与修复")
                self.assertEqual(len(title_calls), 1)
                selected = client.get("/settings").json()
                selected["personas"] = [item for item in selected["personas"] if item["id"] != "xiling"]
                selected["default_persona_id"] = "life"
                self.assertEqual(client.put("/personas", json=selected).status_code, 200)
                # A general settings save cannot revert a separately saved default personality.
                client.put("/settings", json={"normalize_input": False, "tools_enabled": False, "welcome_message": "你好"})
                self.assertEqual(client.get("/settings").json()["default_persona_id"], "life")
                turn("今天有点累")
                self.assertIn("生活伙伴", observed[1][1])
                messages = client.get(base + "/messages").json()["items"]
                self.assertEqual([item["assistant_name"] for item in messages if item["role"] == "assistant"], ["希灵使徒", "渡鸦"])
                self.assertEqual([item[0] for item in observed], ["chat-only", "chat-only"])
                self.assertEqual(len(title_calls), 1)
                client.put(base + "/title", json={"title": "我定的标题"})
                turn("再继续")
                self.assertEqual(client.get("/conversations").json()[0]["title"], "我定的标题")
                self.assertEqual(client.put("/personas", json={"personas": [], "default_persona_id": "life"}).status_code, 422)
            storage = Storage(Path(folder))
            self.assertEqual(storage.messages(cid)[1]["assistant_name"], "希灵使徒")
            self.assertEqual(storage.conversation(cid)["title"], "我定的标题")
            storage.db.close()


class TitleTests(unittest.IsolatedAsyncioTestCase):
    """Title failure must not lose an otherwise successful answer."""

    async def test_invalid_failure_and_cancel(self):
        """Reject malformed titles, fall back on errors, and propagate explicit cancellation."""
        async def invalid(_provider, _messages, _tools):
            yield {"choices": [{"delta": {"content": "标题\n解释内容"}}]}
        with patch.object(Provider, "stream", invalid):
            self.assertEqual(await first_turn_title(Provider(None, ""), "原问题", "答案"), "原问题")
        async def failure(_provider, _messages, _tools):
            raise ValueError("不可用")
            yield
        with patch.object(Provider, "stream", failure):
            self.assertEqual(await first_turn_title(Provider(None, ""), "原问题", "答案"), "原问题")
        async def cancelled(_provider, _messages, _tools):
            raise asyncio.CancelledError()
            yield
        with patch.object(Provider, "stream", cancelled):
            with self.assertRaises(asyncio.CancelledError):
                await first_turn_title(Provider(None, ""), "原问题", "答案")
