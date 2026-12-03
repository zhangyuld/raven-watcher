"""Local unsent input, independent from conversation messages and model context."""

import json
from typing import Literal
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from app.infrastructure.storage import Storage, now
from app.modules.chat.attachments import AttachmentService


class DraftReference(BaseModel):
    """Display metadata is never trusted as permission to execute a capability."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["tool", "skill", "knowledge", "cognition"]
    id: str = Field(min_length=1, max_length=200)
    name: str = Field(max_length=200)
    description: str = Field(max_length=4000)
    position: int | None = Field(default=None, ge=0, le=200000, exclude_if=lambda value: value is None)


class DraftInput(BaseModel):
    """Preserve whitespace and selected references without storing any credentials."""
    model_config = ConfigDict(extra="forbid")
    text: str = Field(default="", max_length=100000)
    references: list[DraftReference] = Field(default_factory=list, max_length=128)
    attachment_ids: list[str] = Field(default_factory=list, max_length=10, exclude_if=lambda value: not value)
    revision: str = Field(min_length=1, max_length=80)


class ChatDrafts:
    """Keep one draft per conversation and one scratch draft before the first conversation."""

    def __init__(self, storage: Storage, attachments: AttachmentService | None = None) -> None:
        """Apply an additive draft table whose rows cascade with conversation deletion."""
        self.storage, self.db = storage, storage.db
        self.attachments = attachments
        self.db.execute("""CREATE TABLE IF NOT EXISTS chat_drafts (
            identity TEXT PRIMARY KEY, conversation_id TEXT UNIQUE REFERENCES conversations(id) ON DELETE CASCADE,
            value TEXT NOT NULL, revision TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        if self.db.execute("PRAGMA user_version").fetchone()[0] < 15:
            self.db.execute("PRAGMA user_version=15")
        self.db.commit()

    def all(self) -> dict:
        """Restore actual drafts without injecting their contents into model history."""
        return {row["conversation_id"] or "": json.loads(row["value"]) for row in self.db.execute("SELECT * FROM chat_drafts")}

    def save(self, identity: str, value: DraftInput) -> None:
        """Upsert a nonempty draft; an explicit empty value clears only that identity."""
        conversation_id = None if identity == "__new__" else identity
        if conversation_id and not self.storage.conversation(conversation_id):
            raise ValueError("对话不存在或已删除，草稿未保存")
        if value.attachment_ids:
            if not self.attachments:
                raise ValueError("附件模块未就绪")
            self.attachments.validate(value.attachment_ids)
        with self.db:
            if not value.text and not value.references and not value.attachment_ids:
                self.db.execute("DELETE FROM chat_drafts WHERE identity=?", (identity,))
            else:
                self.db.execute("INSERT INTO chat_drafts VALUES (?,?,?,?,?) ON CONFLICT(identity) DO UPDATE SET value=excluded.value,revision=excluded.revision,updated_at=excluded.updated_at", (identity, conversation_id, value.model_dump_json(), value.revision, now()))

    def consume(self, conversation_id: str, revision: str) -> None:
        """Only an accepted turn may consume the exact draft snapshot it submitted."""
        if revision:
            with self.db:
                self.db.execute("DELETE FROM chat_drafts WHERE conversation_id=? AND revision=?", (conversation_id, revision))


def drafts_router(drafts: ChatDrafts) -> APIRouter:
    """Use the application's existing local authentication boundary."""
    router = APIRouter(prefix="/chat-drafts")

    @router.get("")
    async def list_drafts() -> dict:
        """Restore conversation-scoped drafts after navigation or restart."""
        return drafts.all()

    @router.put("/{identity}")
    async def save_draft(identity: str, value: DraftInput) -> dict:
        """Save untrusted plain text as a draft, never as a sent message."""
        drafts.save(identity, value)
        return {"saved": True}

    return router
