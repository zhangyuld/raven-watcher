"""Versioned SQLite persistence for settings, messages and task recovery."""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from app.modules.providers.content_boundary import clean_spark_content, spark_boundary_enabled


def now() -> str:
    """Return an ISO timestamp suitable for stable ordering."""
    return datetime.now(timezone.utc).isoformat()


class Storage:
    """Single event-loop repository; all writes use short transactions."""

    def __init__(self, directory: Path) -> None:
        """Initialize schema and recover tasks abandoned by a previous process."""
        directory.mkdir(parents=True, exist_ok=True)
        self.directory = directory
        self.db = sqlite3.connect(directory / "raven-watcher.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
                role TEXT NOT NULL, content TEXT NOT NULL DEFAULT '', reasoning TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
                message_id TEXT NOT NULL REFERENCES messages(id), status TEXT NOT NULL, snapshot TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id);
            CREATE TABLE IF NOT EXISTS model_input_requests (
                id INTEGER PRIMARY KEY, message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                input TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_model_input_message ON model_input_requests(message_id);
            CREATE TABLE IF NOT EXISTS conversation_context_checkpoints (
                conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
                source_ids TEXT NOT NULL, fingerprint TEXT NOT NULL, summary TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS context_source_deleted AFTER DELETE ON messages
            BEGIN
                DELETE FROM conversation_context_checkpoints WHERE conversation_id=OLD.conversation_id
                    AND EXISTS(SELECT 1 FROM json_each(source_ids) WHERE value=OLD.id);
            END;
            CREATE TRIGGER IF NOT EXISTS context_source_edited AFTER UPDATE OF content ON messages
                WHEN OLD.content<>NEW.content
            BEGIN
                DELETE FROM conversation_context_checkpoints WHERE conversation_id=OLD.conversation_id
                    AND EXISTS(SELECT 1 FROM json_each(source_ids) WHERE value=OLD.id);
            END;
            CREATE TABLE IF NOT EXISTS chat_submission_receipts (
                -- Track one mobile submission without saving another copy of its text.
                request_id TEXT PRIMARY KEY, digest TEXT NOT NULL, conversation_id TEXT NOT NULL DEFAULT '',
                receipt TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS knowledge_citations (
                id TEXT PRIMARY KEY, message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                chunk_id TEXT NOT NULL, document_id TEXT NOT NULL, label TEXT NOT NULL, name TEXT NOT NULL, locator TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS task_notifications (
                run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL, is_read INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS cognition_citations (
                id TEXT PRIMARY KEY, message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                fact_id TEXT NOT NULL, revision TEXT NOT NULL, kind TEXT NOT NULL,
                label TEXT NOT NULL, name TEXT NOT NULL, locator TEXT NOT NULL
            );
        """)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(conversations)")}
        if 'raw_content' not in {row[1] for row in self.db.execute('PRAGMA table_info(messages)')}:
            self.db.execute("ALTER TABLE messages ADD COLUMN raw_content TEXT NOT NULL DEFAULT ''")
        for column in ("connection_id", "model", "persona_id", "model_mode"):
            if column not in columns:
                self.db.execute(f"ALTER TABLE conversations ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        if "memory_auto" not in columns:
            self.db.execute("ALTER TABLE conversations ADD COLUMN memory_auto INTEGER NOT NULL DEFAULT 0")
        if "memory_enabled" not in columns:
            self.db.execute("ALTER TABLE conversations ADD COLUMN memory_enabled INTEGER NOT NULL DEFAULT 1")
        if "title_mode" not in columns:
            self.db.execute("ALTER TABLE conversations ADD COLUMN title_mode TEXT NOT NULL DEFAULT 'manual'")
        if "is_pinned" not in columns:
            self.db.execute("ALTER TABLE conversations ADD COLUMN is_pinned INTEGER NOT NULL DEFAULT 0")
        if "archived_at" not in columns:
            self.db.execute("ALTER TABLE conversations ADD COLUMN archived_at TEXT NOT NULL DEFAULT ''")
        if "persona_ids" not in columns:
            self.db.execute("ALTER TABLE conversations ADD COLUMN persona_ids TEXT NOT NULL DEFAULT '[]'")
            self.db.execute("UPDATE conversations SET persona_ids=json_array(persona_id) WHERE persona_id<>''")
        if "activities" not in {row[1] for row in self.db.execute("PRAGMA table_info(messages)")}:
            self.db.execute("ALTER TABLE messages ADD COLUMN activities TEXT NOT NULL DEFAULT '[]'")
        if "web_sources" not in {row[1] for row in self.db.execute("PRAGMA table_info(messages)")}:
            self.db.execute("ALTER TABLE messages ADD COLUMN web_sources TEXT NOT NULL DEFAULT '[]'")
        message_columns = {row[1] for row in self.db.execute("PRAGMA table_info(messages)")}
        if "memory_allowed" not in message_columns:
            self.db.execute("ALTER TABLE messages ADD COLUMN memory_allowed INTEGER NOT NULL DEFAULT 1")
        if "memory_personas" not in message_columns:
            self.db.execute("ALTER TABLE messages ADD COLUMN memory_personas TEXT NOT NULL DEFAULT '[]'")
        for column in ("discussion_id", "reply_to_id", "event_kind", "model_name", "connection_name"):
            if column not in message_columns:
                self.db.execute(f"ALTER TABLE messages ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        if "attachments" not in message_columns:
            self.db.execute("ALTER TABLE messages ADD COLUMN attachments TEXT NOT NULL DEFAULT '[]'")
        self.db.execute("CREATE TABLE IF NOT EXISTS chat_attachments (id TEXT PRIMARY KEY, metadata TEXT NOT NULL, created_at TEXT NOT NULL)")
        for column in ("started_at", "finished_at", "sent_at"):
            if column not in message_columns:
                self.db.execute(f"ALTER TABLE messages ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        if "duration_ms" not in message_columns:
            self.db.execute("ALTER TABLE messages ADD COLUMN duration_ms INTEGER")
        if "token_usage" not in message_columns:
            self.db.execute("ALTER TABLE messages ADD COLUMN token_usage TEXT")
        if "capability_references" not in {row[1] for row in self.db.execute("PRAGMA table_info(messages)")}:
            self.db.execute("ALTER TABLE messages ADD COLUMN capability_references TEXT")
        if "workspace_path" not in {row[1] for row in self.db.execute("PRAGMA table_info(conversations)")}:
            self.db.execute("ALTER TABLE conversations ADD COLUMN workspace_path TEXT NOT NULL DEFAULT ''")
        if "workspace_paused" not in {row[1] for row in self.db.execute("PRAGMA table_info(conversations)")}:
            self.db.execute("ALTER TABLE conversations ADD COLUMN workspace_paused INTEGER NOT NULL DEFAULT 0")
        for column in ("assistant_name", "persona_id"):
            if column not in message_columns:
                self.db.execute(f"ALTER TABLE messages ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        if self.db.execute("PRAGMA user_version").fetchone()[0] < 10:
            legacy_name = self.document("settings", {}).get("persona", {}).get("assistant_name", "渡鸦")
            for row in self.db.execute("SELECT message_id,snapshot FROM runs").fetchall():
                snapshot = json.loads(row["snapshot"]).get("settings", {})
                name = snapshot.get("persona", {}).get("assistant_name", legacy_name)
                self.db.execute("UPDATE messages SET assistant_name=? WHERE id=? AND assistant_name=''", (name, row["message_id"]))
            self.db.execute("UPDATE messages SET assistant_name=? WHERE role='assistant' AND assistant_name=''", (legacy_name,))
            self.db.execute("UPDATE conversations SET title_mode='pending' WHERE title='新对话' AND id NOT IN (SELECT conversation_id FROM messages)")
            self.db.execute("PRAGMA user_version=10")
        if self.db.execute("PRAGMA user_version").fetchone()[0] < 19:
            self.db.execute("PRAGMA user_version=19")
        self.db.execute("CREATE TABLE IF NOT EXISTS discussion_groups (id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, source_user_id TEXT NOT NULL, status TEXT NOT NULL, budget INTEGER NOT NULL)")
        abandoned = self.db.execute("SELECT id,conversation_id FROM discussion_groups WHERE status='running'").fetchall()
        for group in abandoned:
            identity = uuid4().hex
            self.db.execute("UPDATE messages SET content='发言安排已中断',status='completed',event_kind='discussion_start',discussion_id=? WHERE event_kind='discussion_pending' AND id=(SELECT message_id FROM runs WHERE id=?)", (group['id'], group['id']))
            self.db.execute("INSERT INTO messages(id,conversation_id,role,content,status,created_at,event_kind,discussion_id) VALUES (?,?,'event','讨论已中断，可继续讨论','completed',?,'discussion_end',?)", (identity, group['conversation_id'], now(), group['id']))
        self.db.execute("UPDATE discussion_groups SET status='interrupted' WHERE status='running'")
        self.db.execute("UPDATE messages SET status='interrupted' WHERE status IN ('pending','running')")
        self.db.execute("UPDATE runs SET status='interrupted' WHERE status IN ('pending','running')")
        self.db.execute("""UPDATE conversations SET title_mode='generated' WHERE title_mode='pending'
            AND id IN (SELECT conversation_id FROM messages WHERE role='assistant' AND status='interrupted')""")
        self.db.commit()

    def document(self, key: str, default: dict) -> dict:
        """Load a module document or its default value."""
        row = self.db.execute("SELECT value FROM documents WHERE id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def save_document(self, key: str, value: dict) -> None:
        """Atomically persist a module document."""
        self.save_documents({key: value})

    def save_documents(self, values: dict[str, dict], *, removed_connection_id: str = "") -> None:
        """Commit settings and clear an optionally removed connection's conversation overrides."""
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO documents VALUES (?,?)", [(key, json.dumps(value, ensure_ascii=False)) for key, value in values.items()])
            if removed_connection_id:
                self.db.execute("UPDATE conversations SET connection_id='', model='', model_mode='' WHERE connection_id=?", (removed_connection_id,))

    def conversations(self, archived: bool | None = None) -> list[dict]:
        """Filter the sidebar or archive without excluding sources from internal lookups."""
        if archived is True:
            query = "SELECT * FROM conversations WHERE archived_at != '' ORDER BY archived_at DESC,rowid DESC"
        else:
            scope = " WHERE archived_at = ''" if archived is False else ""
            query = f"SELECT * FROM conversations{scope} ORDER BY is_pinned DESC,updated_at DESC,rowid DESC"
        return [{**dict(row), "is_pinned": bool(row["is_pinned"]), "persona_ids": json.loads(row["persona_ids"])} for row in self.db.execute(query)]

    def set_conversation_archived(self, conversation_id: str, archived: bool) -> dict | None:
        """Archive or restore without mutating conversation history, sources or recency."""
        with self.db:
            if archived:
                self.db.execute("UPDATE conversations SET archived_at=? WHERE id=? AND archived_at=''", (now(), conversation_id))
            else:
                self.db.execute("UPDATE conversations SET archived_at='' WHERE id=?", (conversation_id,))
        return self.conversation(conversation_id)

    def set_conversation_pinned(self, conversation_id: str, pinned: bool) -> dict | None:
        """Change only pin metadata, preserving message history and recency."""
        with self.db:
            self.db.execute("UPDATE conversations SET is_pinned=? WHERE id=?", (int(pinned), conversation_id))
        return self.conversation(conversation_id)

    def create_conversation(self, title: str, memory_enabled: bool = True) -> dict:
        """Create an empty persisted conversation."""
        value = {"id": uuid4().hex, "title": title, "updated_at": now()}
        with self.db:
            self.db.execute("INSERT INTO conversations (id,title,updated_at,title_mode,memory_enabled) VALUES (:id,:title,:updated_at,:title_mode,:memory_enabled)", {**value, "title_mode": "pending" if title == "新对话" else "manual", "memory_enabled": int(memory_enabled)})
        return self.conversation(value["id"])

    def set_conversation_persona(self, conversation_id: str, persona_id: str) -> dict:
        """Save a style override for subsequent turns only."""
        with self.db:
            self.db.execute("UPDATE conversations SET persona_id=?,persona_ids=? WHERE id=?", (persona_id, json.dumps([persona_id] if persona_id else []), conversation_id))
        return self.conversation(conversation_id)

    def conversation_event(self, conversation_id: str, text: str, kind: str, discussion_id: str = "") -> dict:
        """Store membership and discussion boundaries outside assistant content."""
        identity = uuid4().hex
        with self.db:
            self.db.execute("INSERT INTO messages(id,conversation_id,role,content,status,created_at,event_kind,discussion_id) VALUES (?,?,'event',?,'completed',?,?,?)", (identity, conversation_id, text, now(), kind, discussion_id))
        return self.message_record(self.db.execute("SELECT * FROM messages WHERE id=?", (identity,)).fetchone())

    def append_discussion_reply(self, conversation_id: str, snapshot: dict) -> dict:
        """Reserve another utterance without duplicating user input."""
        run_id, message_id = uuid4().hex, uuid4().hex
        with self.db:
            self.db.execute("INSERT INTO messages(id,conversation_id,role,status,created_at,started_at,duration_ms) VALUES (?,?,'assistant','pending',?,?,0)", (message_id, conversation_id, now(), now()))
            self.db.execute("INSERT INTO runs VALUES (?,?,?,?,?)", (run_id, conversation_id, message_id, "pending", json.dumps(snapshot, ensure_ascii=False)))
        return {"id": run_id, "message_id": message_id, "status": "pending"}

    def summarize_title(self, conversation_id: str, title: str) -> None:
        """Commit one automatic title without overwriting a manually chosen name."""
        with self.db:
            self.db.execute("UPDATE conversations SET title=?,title_mode='generated' WHERE id=? AND title_mode='pending'", (title, conversation_id))

    def conversation(self, conversation_id: str) -> dict | None:
        """Find a persisted conversation and its optional model preference."""
        row = self.db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        return {**dict(row), "is_pinned": bool(row["is_pinned"]), "persona_ids": json.loads(row["persona_ids"])} if row else None

    def conversation_memory_enabled(self, conversation: dict | None) -> bool:
        """Use the account preference when saved and preserve legacy consent until then."""
        if not conversation:
            return False
        enabled = self.document("settings", {}).get("cross_session_memory_enabled")
        return bool(conversation.get("memory_enabled", 1)) if enabled is None else enabled is True

    def set_conversation_model(self, conversation_id: str, connection_id: str, model: str, model_mode: str = "") -> dict:
        """Persist a model choice without changing the global active connection."""
        with self.db:
            self.db.execute("UPDATE conversations SET connection_id=?,model=?,model_mode=? WHERE id=?", (connection_id, model, model_mode, conversation_id))
        return self.conversation(conversation_id)

    def set_conversation_workspace(self, conversation_id: str, path: str, paused: bool = False) -> dict | None:
        """Change the boundary only for subsequent turns."""
        with self.db:
            self.db.execute("UPDATE conversations SET workspace_path=?,workspace_paused=? WHERE id=?", (path, int(paused), conversation_id))
        return self.conversation(conversation_id)

    def set_workspace_active(self, conversation_id: str, enabled: bool) -> dict | None:
        """Toggle a saved folder without allowing callers to change its path."""
        with self.db:
            changed = self.db.execute(
                "UPDATE conversations SET workspace_paused=? WHERE id=? AND workspace_path<>'' AND archived_at=''",
                (int(not enabled), conversation_id),
            ).rowcount
        return self.conversation(conversation_id) if changed else None

    def delete_conversation(self, conversation_id: str) -> None:
        """Delete task records, messages and conversation preferences in one transaction."""
        with self.db:
            self.db.execute("DELETE FROM runs WHERE conversation_id=?", (conversation_id,))
            self.db.execute("DELETE FROM messages WHERE conversation_id=?", (conversation_id,))
            self.db.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))

    def rename_conversation(self, conversation_id: str, title: str) -> dict | None:
        """Rename a conversation without changing message history or recency."""
        with self.db:
            self.db.execute("UPDATE conversations SET title=?,title_mode='manual' WHERE id=?", (title, conversation_id))
        return self.conversation(conversation_id)

    def messages(self, conversation_id: str) -> list[dict]:
        """Load messages in insertion order."""
        return [self.message_record(row) for row in self.db.execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY rowid", (conversation_id,))]

    def message_record(self, row: sqlite3.Row) -> dict:
        """Decode persisted execution records alongside historical message fields."""
        value = dict(row)
        references = value.pop("capability_references", None)
        if value["role"] == "user":
            value["capability_references"] = json.loads(references) if references is not None else self.legacy_capabilities(value["conversation_id"], value["id"])
        value.pop('raw_content', None)
        usage = value.pop('token_usage', None)
        if usage:
            value['token_usage'] = json.loads(usage)
        if value["role"] == "assistant":
            value["model_request_count"] = self.model_input_count(value["id"])
        if value.get('role') == 'assistant' and spark_boundary_enabled(value.get('model_name', '')):
            value['content'] = clean_spark_content(value['content'])
        anchor = self.db.execute("SELECT id FROM messages WHERE conversation_id=? AND role='user' AND rowid<=(SELECT rowid FROM messages WHERE id=?) ORDER BY rowid DESC LIMIT 1", (value['conversation_id'], value['id'])).fetchone()
        if value['role'] != 'user':
            owned = self.db.execute("""SELECT id FROM messages WHERE conversation_id=? AND role='user' AND id=COALESCE(
                NULLIF((SELECT json_extract(snapshot,'$.source_user_id') FROM runs WHERE message_id=?),''),
                (SELECT source_user_id FROM discussion_groups WHERE id=?))""", (value['conversation_id'], value['id'], value.get('discussion_id', ''))).fetchone()
            anchor = owned or anchor
        value['turn_user_id'] = anchor[0] if anchor else ''
        value["activities"] = json.loads(value["activities"])
        value["web_sources"] = json.loads(value["web_sources"])
        identities = json.loads(value["attachments"])
        value["attachment_ids"] = identities
        value["attachments"] = [json.loads(item[0]) for identity in identities if (item := self.db.execute("SELECT metadata FROM chat_attachments WHERE id=?", (identity,)).fetchone())]
        has_extractions = self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='message_extractions'").fetchone()
        value["extraction_available"] = bool(has_extractions and self.db.execute("SELECT 1 FROM message_extractions WHERE message_id=?", (value["id"],)).fetchone())
        value["citations"] = [dict(item) for item in self.db.execute("SELECT id,label,document_id,name,locator FROM knowledge_citations WHERE message_id=? ORDER BY rowid", (value["id"],))]
        value["citations"] += [dict(item) for item in self.db.execute("SELECT id,label,fact_id AS document_id,name,locator,kind FROM cognition_citations WHERE message_id=? ORDER BY rowid", (value["id"],))]
        value.pop('memory_allowed', None)
        value.pop('memory_personas', None)
        return value

    def notifications(self) -> dict:
        """Return the latest five reminders while counting all unread records."""
        items = [dict(row) for row in self.db.execute("""
            SELECT n.run_id AS id, r.conversation_id, c.title, n.created_at, n.is_read
            FROM task_notifications n JOIN runs r ON r.id=n.run_id
            JOIN conversations c ON c.id=r.conversation_id
            ORDER BY n.rowid DESC LIMIT 5
        """)]
        count = self.db.execute("SELECT count(*) FROM task_notifications WHERE is_read=0").fetchone()[0]
        return {"items": items, "unread_count": count}

    def read_conversation_notifications(self, conversation_id: str, through: str) -> None:
        """Read only completed reminders at or before the message the user actually viewed."""
        with self.db:
            self.db.execute("""UPDATE task_notifications SET is_read=1 WHERE run_id IN (
                SELECT r.id FROM runs r JOIN messages m ON m.id=r.message_id
                WHERE r.conversation_id=? AND m.rowid <= (SELECT rowid FROM messages WHERE id=? AND conversation_id=?)
            )""", (conversation_id, through, conversation_id))

    def read_notification(self, notification_id: str) -> bool:
        """Mark one reminder as read without changing its task or conversation."""
        with self.db:
            return self.db.execute("UPDATE task_notifications SET is_read=1 WHERE run_id=?", (notification_id,)).rowcount > 0

    def read_all_notifications(self) -> None:
        """Clear unread indicators, including reminders beyond the visible page."""
        with self.db:
            self.db.execute("UPDATE task_notifications SET is_read=1 WHERE is_read=0")

    def add_model_input(self, message_id: str, request: str) -> None:
        """Save one invocation alongside the assistant reply that owns it."""
        with self.db:
            self.db.execute("""INSERT INTO model_input_requests(message_id,input)
                SELECT id,? FROM messages WHERE id=? AND role='assistant'""", (request, message_id))

    def model_input_count(self, message_id: str) -> int:
        """Read the number of captured calls without reading prompt text."""
        return self.db.execute("SELECT count(*) FROM model_input_requests WHERE message_id=?", (message_id,)).fetchone()[0]

    def model_inputs(self, message_id: str) -> list[dict]:
        """Read one reply's saved model inputs in dispatch order."""
        return [json.loads(row[0]) for row in self.db.execute(
            "SELECT input FROM model_input_requests WHERE message_id=? ORDER BY id", (message_id,)
        )]

    def messages_page(self, conversation_id: str, limit: int = 10, before: str | None = None) -> dict:
        """Read recent or older messages by stable row order without offset pagination."""
        parameters: list[str | int] = [conversation_id]
        boundary = ""
        if before is not None:
            cursor = self.db.execute("SELECT rowid FROM messages WHERE id=? AND conversation_id=?", (before, conversation_id)).fetchone()
            if not cursor:
                raise ValueError("分页游标无效，请重新加载会话")
            boundary = " AND rowid < ?"
            parameters.append(cursor[0])
        parameters.append(limit + 1)
        rows = self.db.execute(f"SELECT * FROM messages WHERE conversation_id=? AND event_kind NOT IN ('member_join','member_leave'){boundary} ORDER BY rowid DESC LIMIT ?", parameters).fetchall()
        has_more = len(rows) > limit
        items = [self.message_record(row) for row in reversed(rows[:limit])]
        return {"items": items, "next_cursor": items[0]["id"] if has_more and items else None, "has_more": has_more}

    def message_window(self, conversation_id: str, anchor: str, limit: int, after: bool = False) -> dict | None:
        """Read around a saved target or continue forward from a loaded message."""
        target = self.db.execute("""SELECT rowid AS position,* FROM messages
            WHERE id=? AND conversation_id=? AND event_kind NOT IN ('member_join','member_leave')""",
                                 (anchor, conversation_id)).fetchone()
        if target is None:
            return None
        newer = self.db.execute("""SELECT * FROM messages
            WHERE conversation_id=? AND rowid>? AND event_kind NOT IN ('member_join','member_leave')
            ORDER BY rowid LIMIT ?""", (conversation_id, target["position"], limit + 1)).fetchall()
        if after:
            page = {"items": [], "next_cursor": None, "has_more": False}
        elif limit:
            page = self.messages_page(conversation_id, limit, anchor)
        else:
            page = {"items": [], "next_cursor": None, "has_more": False}
        if not after:
            page["items"].append(self.message_record(target))
        page["items"].extend(self.message_record(row) for row in newer[:limit])
        page["newer_cursor"] = newer[limit - 1]["id"] if limit and len(newer) > limit else None
        return page

    def legacy_capabilities(self, conversation_id: str, message_id: str) -> list[dict]:
        """Recover selections recorded by the original run of this user turn."""
        row = self.db.execute("""SELECT runs.snapshot FROM messages AS reply
            JOIN runs ON runs.message_id = reply.id
            JOIN messages AS source ON source.id = ?
            WHERE reply.conversation_id = ? AND reply.rowid > source.rowid
              AND NOT EXISTS (SELECT 1 FROM messages AS newer WHERE newer.conversation_id = reply.conversation_id
                AND newer.role = 'user' AND newer.rowid > source.rowid AND newer.rowid < reply.rowid)
            ORDER BY reply.rowid LIMIT 1""", (message_id, conversation_id)).fetchone()
        snapshot = json.loads(row[0]) if row else {}
        return [{"kind": kind, "id": identity, "name": identity} for kind, key in (("tool", "tool_names"), ("skill", "skill_ids"))
                for identity in dict.fromkeys(snapshot.get(key) or []) if isinstance(identity, str) and 0 < len(identity) <= 200]

    def create_run(self, conversation_id: str, text: str, snapshot: dict, replace_user_id: str = "") -> dict:
        """Atomically append user/assistant messages and create their task."""
        run_id, message_id = uuid4().hex, uuid4().hex
        started_at = now()
        capabilities = json.dumps(snapshot.get("capability_references", []), ensure_ascii=False)
        with self.db:
            if replace_user_id:
                target = self.db.execute("SELECT rowid FROM messages WHERE id=? AND conversation_id=? AND role='user'", (replace_user_id, conversation_id)).fetchone()
                if not target:
                    raise ValueError("待编辑的用户消息不存在")
                self.db.execute("DELETE FROM runs WHERE message_id IN (SELECT id FROM messages WHERE conversation_id=? AND rowid>?)", (conversation_id, target[0]))
                self.db.execute("DELETE FROM messages WHERE conversation_id=? AND rowid>?", (conversation_id, target[0]))
                self.db.execute("UPDATE messages SET content=?,sent_at=?,attachments=?,capability_references=? WHERE id=?", (text, started_at, json.dumps(snapshot.get("attachment_ids", [])), capabilities, replace_user_id))
            else:
                self.db.execute("INSERT INTO messages (id,conversation_id,role,content,reasoning,status,error,created_at,attachments,capability_references) VALUES (?,?,?,?,?,?,?,?,?,?)", (uuid4().hex, conversation_id, "user", text, "", "completed", "", now(), json.dumps(snapshot.get("attachment_ids", [])), capabilities))
            self.db.execute("INSERT INTO messages (id,conversation_id,role,content,reasoning,status,error,created_at) VALUES (?,?,?,?,?,?,?,?)", (message_id, conversation_id, "assistant", "", "", "pending", "", now()))
            self.db.execute("UPDATE messages SET started_at=?,duration_ms=0 WHERE id=?", (started_at, message_id))
            persona = snapshot.get("settings", {}).get("persona", {})
            self.db.execute("UPDATE messages SET assistant_name=?,persona_id=? WHERE id=?", (persona.get("assistant_name", ""), snapshot.get("settings", {}).get("default_persona_id", ""), message_id))
            self.db.execute("INSERT INTO runs VALUES (?,?,?,?,?)", (run_id, conversation_id, message_id, "pending", json.dumps(snapshot, ensure_ascii=False)))
            self.db.execute("UPDATE conversations SET updated_at=?, title=CASE WHEN title='新对话' THEN ? ELSE title END WHERE id=?", (now(), text[:30] or "附件对话", conversation_id))
        return {"id": run_id, "message_id": message_id, "status": "pending"}

    def update_run(self, run_id: str, status: str, content: str, reasoning: str, error: str = "", activities: list[dict] | None = None, duration_ms: int | None = None, raw_content: str | None = None, token_usage: dict | None = None) -> None:
        """Checkpoint a task and its partial assistant message together."""
        with self.db:
            if raw_content is not None:
                self.db.execute('UPDATE messages SET raw_content=? WHERE id=(SELECT message_id FROM runs WHERE id=?)', (raw_content, run_id))
            self.db.execute("UPDATE messages SET content=?,reasoning=?,status=?,error=? WHERE id=(SELECT message_id FROM runs WHERE id=?)", (content, reasoning, status, error, run_id))
            self.db.execute("UPDATE runs SET status=? WHERE id=?", (status, run_id))
            if duration_ms is not None:
                self.db.execute("UPDATE messages SET duration_ms=? WHERE id=(SELECT message_id FROM runs WHERE id=?)", (max(0, duration_ms), run_id))
            if status in {"completed", "failed", "cancelled", "interrupted"}:
                self.db.execute("UPDATE messages SET finished_at=?,token_usage=? WHERE id=(SELECT message_id FROM runs WHERE id=?)", (now(), json.dumps(token_usage) if token_usage else None, run_id))
            if activities is not None:
                self.db.execute("UPDATE messages SET activities=? WHERE id=(SELECT message_id FROM runs WHERE id=?)", (json.dumps(activities, ensure_ascii=False), run_id))
            if status == "completed":
                self.db.execute("INSERT OR IGNORE INTO task_notifications (run_id,created_at) SELECT id,? FROM runs WHERE id=?", (now(), run_id))
