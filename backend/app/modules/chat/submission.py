"""One-round-trip chat submission without serial remote draft/configuration writes."""
import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Literal
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from app.contracts import RunInput, RunView, MessagePage, ModelMode
from app.infrastructure.storage import Storage, now
from app.modules.settings.service import SettingsService
from app.modules.chat.drafts import ChatDrafts, DraftInput, DraftReference


class SubmitTurnInput(RunInput):
    """Current turn plus defaults used only when creating its first conversation."""
    conversation_id: str = ''
    memory_enabled: bool = True
    initial_persona_id: str = Field(default='', max_length=100)
    initial_connection_id: str = Field(default='', max_length=100)
    initial_model: str = Field(default='', max_length=200)
    initial_model_mode: ModelMode | None = None
    initial_workspace: str = Field(default='', max_length=1024)
    initial_workspace_paused: bool = False
    draft_base_revision: str = Field(default='', max_length=80)
    draft_references: list[DraftReference] = Field(default_factory=list, max_length=128)
    client_request_id: str = Field(default='', max_length=80, pattern=r'^[a-zA-Z0-9-]*$')


class SubmittedTurnView(BaseModel):
    """Expose the public task descriptor and bounded message pair, never its execution snapshot."""
    run: RunView
    conversation: dict
    messages: MessagePage
    replace_user_id: str = ''


class ChatTimingInput(BaseModel):
    """Numeric interaction timings only; text and arbitrary diagnostic fields are rejected."""
    model_config = ConfigDict(extra='forbid')
    action: Literal['send', 'retry', 'edit']
    request_id: str = Field(min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9-]+$')
    run_id: str = Field(default='', max_length=100, pattern=r'^[a-zA-Z0-9_-]*$')
    outcome: Literal['completed', 'failed', 'cancelled', 'interrupted']
    feedback_ms: float | None = Field(default=None, ge=0, le=86400000)
    accepted_ms: float | None = Field(default=None, ge=0, le=86400000)
    first_output_ms: float | None = Field(default=None, ge=0, le=86400000)
    finished_ms: float = Field(ge=0, le=86400000)


def submission_result(storage: Storage, view: dict, conversation_id: str, replace_user_id: str = '') -> dict:
    """Return the accepted pair immediately; streaming supplies authoritative later deltas."""
    return {'run': view, 'conversation': storage.conversation(conversation_id), 'messages': storage.messages_page(conversation_id, 2), 'replace_user_id': replace_user_id}


def preserve_rejected_draft(storage: Storage, drafts: ChatDrafts, value: SubmitTurnInput) -> None:
    """Persist an unsaved rejected snapshot before responding, without overwriting another window's newer draft."""
    if not value.draft_revision:
        return
    key = value.conversation_id or '__new__'
    current = storage.db.execute('SELECT revision FROM chat_drafts WHERE identity=?', (key,)).fetchone()
    if current and current[0] not in {value.draft_revision, value.draft_base_revision}:
        return
    try:
        drafts.save(key, DraftInput(text=value.text, references=value.draft_references, attachment_ids=value.attachment_ids, revision=value.draft_revision))
    except (OSError, ValueError):
        pass


def register_submission(app: FastAPI, storage: Storage, preferences: SettingsService, drafts: ChatDrafts, start: Callable[[RunInput], Awaitable[dict]], validate_workspace: Callable[[str], str]) -> None:
    """Reuse the existing turn lock, credential validation and task reservation boundary."""
    receipt_locks = [asyncio.Lock() for _ in range(32)]
    @app.post('/chat/telemetry')
    async def record_timing(value: ChatTimingInput) -> dict:
        """Retain bounded timing metadata under the existing seven-day diagnostic policy."""
        app.state.diagnostics.write('chat_client_timing', **value.model_dump())
        return {'saved': True}

    def accepted_receipt(saved) -> dict:
        """Rebuild the accepted turn from current persisted rows without touching the model."""
        if not saved["receipt"]:
            raise HTTPException(409, "上一条请求的受理状态待确认，请刷新聊天")
        view = json.loads(saved["receipt"])
        conversation = storage.conversation(saved["conversation_id"])
        run_status = storage.db.execute("SELECT status FROM runs WHERE id=?", (view["id"],)).fetchone()
        reply = storage.db.execute("SELECT * FROM messages WHERE id=?", (view["message_id"],)).fetchone()
        if conversation is None or run_status is None or reply is None:
            raise HTTPException(409, "该请求对应的聊天记录已移除")
        page = storage.messages_page(conversation["id"], 1, view["message_id"])
        page["items"].append(storage.message_record(reply))
        return {"run": {**view, "status": run_status["status"]}, "conversation": conversation,
                "messages": page, "replace_user_id": ""}

    @app.get('/chat/submissions/{request_id}', response_model=SubmittedTurnView)
    async def submitted(request_id: str) -> dict:
        """Look up an uncertain send without resending it."""
        saved = storage.db.execute("SELECT * FROM chat_submission_receipts WHERE request_id=?", (request_id,)).fetchone()
        if not saved:
            raise HTTPException(404, "未找到已受理的消息")
        return accepted_receipt(saved)

    @app.post('/chat/submit', response_model=SubmittedTurnView)
    async def submit(value: SubmitTurnInput) -> dict:
        """Return the original accepted turn when the native client retries a lost reply."""
        key = value.client_request_id
        if not key:
            return await reserve(value)
        digest = hashlib.sha256(value.model_dump_json().encode()).hexdigest()
        async with receipt_locks[hash(key) % len(receipt_locks)]:
            saved = storage.db.execute("SELECT * FROM chat_submission_receipts WHERE request_id=?", (key,)).fetchone()
            if saved:
                if saved["digest"] != digest:
                    raise HTTPException(409, "该发送编号已用于其他内容")
                return accepted_receipt(saved)
            with storage.db:
                storage.db.execute("""DELETE FROM chat_submission_receipts
                    WHERE julianday(created_at) < julianday('now', '-7 days')""")
                storage.db.execute("INSERT INTO chat_submission_receipts (request_id,digest,created_at) VALUES (?,?,?)",
                                   (key, digest, now()))
            try:
                result = await reserve(value)
            except Exception:
                with storage.db:
                    storage.db.execute("DELETE FROM chat_submission_receipts WHERE request_id=?", (key,))
                raise
            with storage.db:
                storage.db.execute("UPDATE chat_submission_receipts SET conversation_id=?,receipt=? WHERE request_id=?",
                                   (result["conversation"]["id"], json.dumps(result["run"]), key))
            return result

    async def reserve(value: SubmitTurnInput) -> dict:
        """Reserve a turn and consume only this client's known draft revisions after acceptance."""
        identity = value.conversation_id
        created = not identity
        try:
            if created:
                settings = preferences.get()
                if value.initial_persona_id and not any(item.id == value.initial_persona_id for item in settings.personas):
                    raise ValueError('人格已被删除，请重新选择')
                if value.initial_connection_id and not any(item.id == value.initial_connection_id and not item.image_only for item in settings.connections):
                    raise ValueError('连接已被删除，请重新选择')
                identity = storage.create_conversation('新对话', value.memory_enabled)['id']
                if value.initial_workspace:
                    storage.set_conversation_workspace(identity, validate_workspace(value.initial_workspace), value.initial_workspace_paused)
                if value.initial_persona_id:
                    storage.set_conversation_persona(identity, value.initial_persona_id)
                if value.initial_connection_id and value.initial_model:
                    storage.set_conversation_model(identity, value.initial_connection_id, value.initial_model.strip(), value.initial_model_mode or "")
            view = await start(RunInput(**{**value.model_dump(), 'conversation_id': identity}))
        except Exception:
            if created and identity:
                storage.delete_conversation(identity)
            preserve_rejected_draft(storage, drafts, value)
            raise
        revisions = [item for item in {value.draft_revision, value.draft_base_revision} if item]
        if revisions:
            key = '__new__' if created else identity
            with storage.db:
                storage.db.executemany('DELETE FROM chat_drafts WHERE identity=? AND revision=?', [(key, revision) for revision in revisions])
        return submission_result(storage, view, identity)
