"""Local authenticated HTTP boundary owned by the desktop host."""

import argparse
import asyncio
import hmac
import json
import os
import re
import socket
import sys
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, Depends, HTTPException, Header, Query, Request, Response
from fastapi.responses import StreamingResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
import httpx
import uvicorn
from app.contracts import ThemeInput, DeleteTurnsInput, RegenerateInput, PersonaSettingsInput, ConversationPersonaInput, Persona
from app.modules.chat.deletion import ChatDeletion
from app.contracts import Settings, Credential, ConversationInput, RunInput, RunView, ToolDraftInput, ToolEnableInput, ToolAccessInput, GlobalSettingsInput, ConnectionSaveInput, ConnectionTestInput, MessageCapability
from app.infrastructure.diagnostics import Diagnostics
from app.infrastructure.storage import Storage
from app.infrastructure.migration import migrate_user_data
from app.modules.providers.client import Provider
from app.modules.providers.responses import verified_capabilities
from app.modules.skills.service import SkillRegistry
from app.modules.tools.service import ToolRegistry, remote_tool_request
from app.modules.runs.service import RunManager, task_notice_recipient
from app.modules.chat.moderation import ModerationUnavailable
from app.modules.settings.service import SettingsService
from app.contracts import WebSaveInput, WebTestInput
from app.modules.web.service import WebService
from app.contracts import ConversationArchiveInput, ConversationModelInput, ConversationTitleInput, ConversationPinInput, ModelGroup, MessagePage, ModelInputRequest, NotificationPage
from app.contracts import CommandApprovalDecision
from app.contracts import ModelConfiguration
from app.modules.knowledge.service import KnowledgeService
from app.modules.knowledge.folders import KnowledgeFolders
from app.modules.knowledge.routes import knowledge_router
from app.modules.cognition.service import CognitionService
from app.modules.cognition.routes import cognition_router
from app.modules.cognition.retrieval_debug import retrieval_debug_router
from app.modules.chat.drafts import ChatDrafts, drafts_router
from app.modules.chat.submission import register_submission, submission_result, SubmittedTurnView
from app.modules.runs.workspace import WorkspaceDecision, WorkspaceSelection, local_path, workspace_rules
from app.modules.chat.attachments import AttachmentService, attachment_router
from app.modules.runs.discussion import persona_settings
from app.modules.memory.service import MemoryService
from app.modules.memory.routes import memory_router
from app import features


def create_app(directory: Path, token: str, resources: Path, tool_python: str, dev_origin: str = "", development: bool = False, runtime_sources: Path | None = None) -> FastAPI:
    """Create an authenticated application with application-scoped module services."""
    if not token:
        raise ValueError("必须提供内部访问凭证")
    if dev_origin:
        origin = urlsplit(dev_origin)
        if origin.scheme != "http" or origin.hostname != "127.0.0.1" or not origin.port or origin.username or origin.password or origin.path or origin.query or origin.fragment:
            raise ValueError("开发来源必须为带端口的本机 IPv4 HTTP origin")
        dev_origin = f"http://127.0.0.1:{origin.port}"
    runtime_sources = runtime_sources or resources
    if runtime_sources != resources and (
        not (runtime_sources / "tools" / "runner.py").is_file() or not (runtime_sources / "skills").is_dir()
    ):
        raise ValueError("开发技能和工具运行副本不完整")
    storage = Storage(directory)
    preferences = SettingsService(storage)
    for folder in ("skills", "tools", "workspaces"):
        (directory / folder).mkdir(exist_ok=True)
    # The host runs the primary account and secondary accounts in separate workers.
    account_id = os.environ.get("RAVEN_ACCOUNT_ID", "")
    project_tools = development and account_id == "legacy"
    tools = ToolRegistry(directory / "tools", runtime_sources / "tools" / "runner.py", tool_python,
                         project_writable=project_tools, local_admin=account_id in {"", "legacy"}, source_resources=resources)
    skills = SkillRegistry([runtime_sources / "skills", directory / "skills"], storage)
    knowledge = KnowledgeService(storage, preferences, lambda: app.state.api_keys)
    cognition = CognitionService(storage, preferences, lambda: app.state.api_keys)
    memory = MemoryService(cognition, knowledge)
    attachments = AttachmentService(storage, directory)
    drafts = ChatDrafts(storage, attachments)
    knowledge.on_sources_changed = cognition.reconcile
    folders = KnowledgeFolders(knowledge, directory, resources, development=development)
    manager = RunManager(storage, tools, skills, knowledge, cognition, attachments)
    account_registry = os.environ.get("RAVEN_ACCOUNT_REGISTRY")
    if account_registry:
        manager.account_registry = Path(account_registry)
        manager.account_id = os.environ["RAVEN_ACCOUNT_ID"]
    manager.discussion_context = lambda _identity: (preferences.get(), dict(app.state.api_keys))
    turn_lock = asyncio.Lock()
    diagnostics = manager.diagnostics
    admissions = 0
    restart_pending = False

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Keep credentials only in memory and close owned tasks during shutdown."""
        app.state.api_keys = {}
        attachments.collect()
        tools.cleanup_temporary_scripts()
        await folders.start()
        cognition.governance.task = asyncio.create_task(cognition.governance.loop())
        loop = asyncio.get_running_loop()
        previous_handler = loop.get_exception_handler()
        def loop_error(owner: asyncio.AbstractEventLoop, context: dict) -> None:
            """Preserve asynchronous stack locations without task payloads."""
            error = context.get('exception')
            if error:
                diagnostics.exception('async_exception', error)
            if previous_handler:
                previous_handler(owner, context)
            else:
                owner.default_exception_handler(context)
        async def clean_logs() -> None:
            """Enforce retention even while the application is idle."""
            while True:
                await asyncio.sleep(3600)
                diagnostics.cleanup()
                tools.cleanup_temporary_scripts()
        loop.set_exception_handler(loop_error)
        cleaner = asyncio.create_task(clean_logs())
        diagnostics.write('backend_ready')
        try:
            yield
        finally:
            cleaner.cancel()
            await asyncio.gather(cleaner, return_exceptions=True)
            loop.set_exception_handler(previous_handler)
            diagnostics.write('backend_stopping')
        await manager.close()
        await folders.close()
        await cognition.close()
        await memory.close()
        await knowledge.close()
        storage.db.close()

    async def authorize(authorization: str = Header(default="")) -> None:
        """Require the per-launch token on every route, including health checks."""
        if not hmac.compare_digest(authorization, f"Bearer {token}"):
            raise HTTPException(401, "内部访问凭证无效")

    app = FastAPI(lifespan=lifespan, dependencies=[Depends(authorize)], docs_url=None, redoc_url=None, openapi_url=None)
    app.state.diagnostics = diagnostics
    if dev_origin:
        app.add_middleware(CORSMiddleware, allow_origins=[dev_origin], allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])
    app.include_router(knowledge_router(knowledge))
    app.include_router(cognition_router(cognition))
    app.include_router(memory_router(memory))
    app.include_router(retrieval_debug_router(preferences, cognition, knowledge, memory))
    app.include_router(drafts_router(drafts))
    app.include_router(attachment_router(attachments))

    @app.exception_handler(ValueError)
    async def invalid_input(_request: Request, error: ValueError) -> JSONResponse:
        """Expose actionable validation without a traceback or credentials."""
        return JSONResponse(status_code=503 if isinstance(error, ModerationUnavailable) else 400, content={"detail": str(error)[:1200]})

    @app.exception_handler(httpx.HTTPError)
    async def upstream_failure(_request: Request, _error: httpx.HTTPError) -> JSONResponse:
        """Map module connectivity errors without exposing request headers."""
        return JSONResponse(status_code=502, content={"detail": "服务请求失败或超时，请检查连接配置后重试"})

    @app.middleware('http')
    async def track_admission(request: Request, call_next):
        """Atomically block new writes only after a development restart has acquired an idle backend."""
        nonlocal admissions
        mutation = request.method not in {'GET', 'HEAD', 'OPTIONS'} and request.url.path != '/diagnostics/restart'
        if mutation and restart_pending:
            return JSONResponse(status_code=503, content={'detail': '开发服务正在安全重启，请稍后重试'})
        if mutation:
            admissions += 1
        is_remote = request.headers.get("x-raven-upstream-remote") == "1"
        remote_context = remote_tool_request.set(is_remote)
        recipient = request.headers.get("x-raven-upstream-notice", "")
        notice_context = task_notice_recipient.set(
            (recipient if re.fullmatch(r"[a-f0-9]{64}", recipient) else "") if is_remote else "host"
        )
        try:
            return await call_next(request)
        except Exception as error:
            diagnostics.exception('request_exception', error, method=request.method, route=request.scope.get('route').path if request.scope.get('route') else 'unmatched')
            raise
        finally:
            task_notice_recipient.reset(notice_context)
            remote_tool_request.reset(remote_context)
            if mutation:
                admissions -= 1

    @app.delete('/diagnostics/restart')
    async def cancel_restart() -> dict:
        """Release an idle reservation when the host cannot pause every account."""
        nonlocal restart_pending
        if os.environ.get('RAVEN_DEV_MANAGED') != '1':
            raise HTTPException(404, 'Not found')
        restart_pending = False
        return {'released': True}

    @app.post('/diagnostics/restart')
    async def prepare_restart() -> dict:
        """Reserve an idle development backend before the supervisor replaces its process."""
        nonlocal restart_pending
        if os.environ.get('RAVEN_DEV_MANAGED') != '1':
            raise HTTPException(404, 'Not found')
        busy = admissions + sum(not run.task.done() for run in manager.runs.values() if run.task) + sum(not task.done() for task in manager.followups.values()) + sum(not task.done() for task in cognition.tasks.values()) + sum(not task.done() for task in knowledge.tasks.values())
        if not busy:
            restart_pending = True
        return {'busy': bool(busy), 'active_tasks': busy}

    @app.get("/health")
    async def health() -> dict:
        """Report backend readiness to the desktop process."""
        return {"status": "ready"}

    @app.get("/settings", response_model=Settings)
    async def get_settings() -> Settings:
        """Return only non-secret persistent preferences."""
        return preferences.get()

    @app.put("/settings", response_model=Settings)
    async def save_settings(value: GlobalSettingsInput) -> Settings:
        """Save global preferences without overwriting any connection profile."""
        async with turn_lock:
            if not tools.privileged:
                value = value.model_copy(update={"auto_approve_safe_operations": None})
            saved = preferences.save_global(value)
            if value.cross_session_memory_enabled is False:
                await cognition.stop_automatic()
            return saved

    @app.put('/settings/theme', response_model=Settings)
    async def save_theme(value: ThemeInput) -> Settings:
        """Persist only the display mode, preserving unrelated settings."""
        settings = preferences.get().model_copy(update={'theme':value.theme})
        storage.save_document('settings',settings.model_dump())
        return settings

    @app.get("/session/credentials")
    async def encrypted_credentials() -> dict[str, str]:
        """Restore OS-encrypted credentials through the desktop process."""
        return preferences.encrypted_keys()

    @app.put("/personas", response_model=Settings)
    async def save_personas(value: PersonaSettingsInput) -> Settings:
        """Save independent personalities without changing model connections."""
        return preferences.save_personas(value)

    @app.put("/conversations/{conversation_id}/persona")
    async def set_conversation_persona(conversation_id: str, value: ConversationPersonaInput) -> dict:
        """Persist a reply-style override without mutating an active run snapshot."""
        if not storage.conversation(conversation_id):
            raise HTTPException(404, "会话不存在")
        if value.persona_ids is not None:
            ids = value.persona_ids
            if not features.MULTI_PERSONA_DISCUSSION_ENABLED and len(ids) != 1:
                raise ValueError('当前每个对话只能选择一个人格')
            settings = preferences.get()
            profiles = {item.id: item for item in settings.personas}
            if len(set(ids)) != len(ids) or any(identity not in profiles for identity in ids):
                raise ValueError('人格不存在或选择重复')
            conversation = storage.conversation(conversation_id)
            for identity in ids:
                if profiles[identity].connection_id:
                    resolved = persona_settings(settings, conversation, identity)
                    if not app.state.api_keys.get(resolved.active_connection_id):
                        raise ValueError(f'{profiles[identity].name}的模型密钥不可用')
            with storage.db:
                storage.db.execute('UPDATE conversations SET persona_id=?,persona_ids=? WHERE id=?', (ids[0], json.dumps(ids), conversation_id))
            return storage.conversation(conversation_id)
        if value.persona_id and not any(item.id == value.persona_id for item in preferences.get().personas):
            raise ValueError("人格已删除，请重新选择")
        return storage.set_conversation_persona(conversation_id, value.persona_id)

    @app.put("/web/settings", response_model=Settings)
    async def save_web_settings(value: WebSaveInput) -> Settings:
        """Save keyless search preferences without replacing model profiles."""
        settings = preferences.get()
        settings.web = value.settings
        storage.save_document("settings", settings.model_dump())
        return settings

    @app.post("/web/test")
    async def test_web_settings(value: WebTestInput) -> dict:
        """Probe the draft engine selection without saving or requiring a service key."""
        try:
            settings = value.settings.model_copy(update={"enabled": True})
            result = await WebService(settings).search("Python 官方文档", 1)
            return {"message": f"搜索连接成功，{result['engine']} 已返回结果", "engine": result["engine"], "retrieved_at": result["retrieved_at"]}
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/session/credentials/{connection_id}/status")
    async def credential_status(connection_id: str) -> dict:
        """Expose credential availability without returning its contents."""
        return {"has_key": bool(app.state.api_keys.get(connection_id))}

    @app.put("/session/credential")
    async def set_credential(value: Credential) -> dict:
        """Receive the decrypted key exclusively from the desktop main process."""
        if not any(profile.id == value.connection_id for profile in preferences.get().connections):
            raise HTTPException(404, "连接方案不存在")
        app.state.api_keys[value.connection_id] = value.api_key
        return {"saved": True}

    @app.put("/connections/{connection_id}", response_model=Settings)
    async def save_connection(connection_id: str, value: ConnectionSaveInput) -> Settings:
        """Commit one profile and its optional key atomically without activating it."""
        if connection_id != value.connection.id:
            raise HTTPException(400, "连接标识不一致")
        current = preferences.get()
        previous = next((profile for profile in current.connections if profile.id == connection_id), None)
        key = value.api_key if value.api_key is not None else app.state.api_keys.get(connection_id, "")
        same_endpoint = previous is not None and previous.base_url == value.connection.base_url and value.api_key is None
        if value.connection.image_only:
            raise HTTPException(400, "独立生图连接已停用")
        for model, configuration in value.connection.model_configurations.items():
            earlier = previous.model_configurations.get(model) if same_endpoint else None
            if earlier == configuration:
                continue
            candidate = value.connection.model_copy(update={"model": model, "model_mode": configuration.mode})
            configuration.image_verified = False
            capabilities = [capability for capability in configuration.capabilities if capability != "image_generation"]
            if verified_capabilities(candidate, key) != capabilities:
                raise HTTPException(400, "请先验证当前模型和模式，再保存配置")
            configuration.capabilities = capabilities
        if value.connection.model_mode is not None:
            capabilities = verified_capabilities(value.connection, key)
            if capabilities is None:
                raise HTTPException(400, "请先验证当前模型和模式，再保存配置")
            value.connection.model_configurations[value.connection.model] = ModelConfiguration(
                mode=value.connection.model_mode, capabilities=capabilities,
                context_window_tokens=value.connection.configuration().context_window_tokens,
            )
            value.connection.model_mode = None
        try:
            settings = preferences.save_connection(value)
        except ValueError as error:
            raise HTTPException(400, "连接方案无效或超过数量限制") from error
        if value.api_key is not None:
            app.state.api_keys[connection_id] = value.api_key
        return settings

    @app.post("/connections/{connection_id}/activate", response_model=Settings)
    async def activate_connection(connection_id: str) -> Settings:
        """Activate an existing usable profile for future tasks only."""
        settings = preferences.get()
        profile = next((profile for profile in settings.connections if profile.id == connection_id), None)
        if not profile:
            raise HTTPException(404, "请先保存连接方案")
        if profile.image_only or not profile.model.strip() or not app.state.api_keys.get(connection_id):
            raise HTTPException(400, "请先保存模型名称和密钥")
        return preferences.activate(connection_id)

    @app.delete("/connections/{connection_id}", response_model=Settings)
    async def delete_connection(connection_id: str) -> Settings:
        """Delete only inactive profiles and remove their session credentials."""
        try:
            settings = preferences.delete(connection_id)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        app.state.api_keys.pop(connection_id, None)
        return settings

    @app.post("/connections/test")
    async def test_connection(value: ConnectionTestInput) -> dict:
        """Probe a draft and test-only key without saving or changing active settings."""
        key = value.api_key if value.api_key is not None else app.state.api_keys.get(value.connection.id, "")
        if not value.connection.model.strip() or not key:
            raise HTTPException(400, "请填写模型名称和该方案的密钥")
        try:
            provider = Provider(value.connection, key)
            return await provider.test()
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        except httpx.HTTPError as error:
            raise HTTPException(502, "模型连接失败或超时，请检查网络与地址") from error

    @app.get("/conversations")
    async def conversations() -> list[dict]:
        """List persisted conversations."""
        return storage.conversations(archived=False)

    @app.get("/conversations/archived")
    async def archived_conversations() -> list[dict]:
        """List archived chats in the current account."""
        return storage.conversations(archived=True)

    @app.put("/conversations/{conversation_id}/archive")
    async def archive_conversation(conversation_id: str, value: ConversationArchiveInput) -> dict:
        """Move a chat between lists without removing its messages or evidence."""
        if value.archived and any(run.conversation_id == conversation_id and run.task and not run.task.done() for run in manager.runs.values()):
            raise HTTPException(409, "请先停止当前任务，再归档对话")
        conversation = storage.set_conversation_archived(conversation_id, value.archived)
        if not conversation:
            raise HTTPException(404, "会话不存在")
        return conversation

    @app.get("/notifications", response_model=NotificationPage)
    async def notifications() -> dict:
        """Read recent completion reminders and the full unread count."""
        return storage.notifications()

    @app.post("/notifications/read-all")
    async def read_all_notifications() -> dict:
        """Persist the inbox's all-read action."""
        storage.read_all_notifications()
        return {"saved": True}

    @app.post("/conversations/{conversation_id}/notifications/read")
    async def read_viewed_notifications(conversation_id: str, through: str = Query(min_length=1)) -> dict:
        """Acknowledge reminders only through an existing completed assistant message."""
        record = storage.db.execute("SELECT role,status FROM messages WHERE id=? AND conversation_id=?", (through, conversation_id)).fetchone()
        if not record or record["role"] != "assistant" or record["status"] != "completed":
            raise HTTPException(400, "已读位置不是有效的已完成助手消息")
        storage.read_conversation_notifications(conversation_id, through)
        return {"saved": True}

    @app.post("/notifications/{notification_id}/read")
    async def read_notification(notification_id: str) -> dict:
        """Mark an existing reminder as read; deleted reminders cannot be revived."""
        if not storage.read_notification(notification_id):
            raise HTTPException(404, "消息提醒不存在")
        return {"saved": True}

    @app.post("/connections/models", response_model=list[ModelGroup])
    async def list_models(value: ConnectionTestInput) -> list[ModelGroup]:
        """Fetch a draft endpoint's model catalog without saving its credential."""
        key = value.api_key if value.api_key is not None else app.state.api_keys.get(value.connection.id, "")
        if not key:
            raise HTTPException(400, "请填写该连接方案的密钥")
        try:
            return await Provider(value.connection, key).models()
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        except httpx.HTTPError as error:
            raise HTTPException(502, "模型列表获取失败，可重试或手动填写模型 ID") from error

    @app.put("/conversations/{conversation_id}/model")
    async def set_conversation_model(conversation_id: str, value: ConversationModelInput) -> dict:
        """Change the model for future turns of this conversation only."""
        if not storage.conversation(conversation_id):
            raise HTTPException(404, "会话不存在")
        if not any(profile.id == value.connection_id and not profile.image_only for profile in preferences.get().connections):
            raise HTTPException(400, "连接已被删除，请重新选择")
        return storage.set_conversation_model(conversation_id, value.connection_id, value.model.strip(), value.model_mode or "")

    @app.put("/conversations/{conversation_id}/title")
    async def rename_conversation(conversation_id: str, value: ConversationTitleInput) -> dict:
        """Persist a validated name and preserve conversation ordering and messages."""
        if not storage.conversation(conversation_id):
            raise HTTPException(404, "会话不存在")
        if any(run.conversation_id == conversation_id and run.task and not run.task.done() for run in manager.runs.values()):
            raise HTTPException(409, "请先停止当前任务，再重命名对话")
        return storage.rename_conversation(conversation_id, value.title)

    @app.put("/conversations/{conversation_id}/pin")
    async def pin_conversation(conversation_id: str, value: ConversationPinInput) -> dict:
        """Persist a reversible sidebar ordering preference without touching activity timestamps."""
        if not storage.conversation(conversation_id):
            raise HTTPException(404, "会话不存在")
        if any(run.conversation_id == conversation_id and run.task and not run.task.done() for run in manager.runs.values()):
            raise HTTPException(409, "请先停止当前任务，再调整对话置顶")
        return storage.set_conversation_pinned(conversation_id, value.pinned)

    @app.get("/conversations/{conversation_id}/workspace-files")
    async def conversation_workspace_files(conversation_id: str) -> dict:
        """Preview the current account's verified outputs before deleting a conversation."""
        if not storage.conversation(conversation_id):
            raise HTTPException(404, "会话不存在")
        token, files = ChatDeletion(storage, manager, cognition, attachments, drafts).workspace_cleanup(conversation_id)
        return {"token": token, "files": [path.name for path in files]}

    @app.delete("/conversations/{conversation_id}")
    async def delete_conversation(conversation_id: str, cleanup_token: str = Query(default="", max_length=64)) -> dict:
        """Cancel affected writers and remove history with source-dependent memory."""
        async with turn_lock:
            if not storage.conversation(conversation_id):
                raise HTTPException(404, "会话不存在")
            return await ChatDeletion(storage, manager, cognition, attachments, drafts).remove(conversation_id, cleanup_token=cleanup_token)

    @app.post('/conversations/{conversation_id}/messages/delete')
    async def delete_turns(conversation_id: str, value: DeleteTurnsInput) -> dict:
        """Remove complete selected turns while retaining later unselected history."""
        async with turn_lock:
            if not storage.conversation(conversation_id):
                raise HTTPException(404, '会话不存在')
            return await ChatDeletion(storage, manager, cognition, attachments, drafts).remove(conversation_id, value.turn_ids)

    @app.post("/conversations")
    async def create_conversation(value: ConversationInput) -> dict:
        """Create a conversation before its first turn."""
        return storage.create_conversation(value.title, value.memory_enabled)

    @app.get("/conversations/{conversation_id}/messages", response_model=MessagePage)
    async def messages(conversation_id: str, before: str | None = Query(default=None, max_length=80), limit: int = Query(default=10, ge=1, le=100)) -> dict:
        """Load the latest ten messages or a cursor-scoped older page."""
        if not storage.conversation(conversation_id):
            raise HTTPException(404, "会话不存在")
        try:
            return storage.messages_page(conversation_id, limit, before)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/messages/{message_id}/model-inputs", response_model=list[ModelInputRequest])
    async def message_model_inputs(message_id: str, response: Response) -> list[dict]:
        """Read captured inputs for a reply in the current account's own database."""
        message = storage.db.execute("SELECT 1 FROM messages WHERE id=? AND role='assistant'", (message_id,)).fetchone()
        if message is None:
            raise HTTPException(404, "回复不存在")
        response.headers["Cache-Control"] = "no-store"
        return storage.model_inputs(message_id)

    @app.get("/chat-search")
    async def chat_search(conversation_id: str = Query(min_length=1, max_length=80),
                          query: str = Query(min_length=1, max_length=160),
                          before: str | None = Query(default=None, max_length=30),
                          answers: bool = True, questions: bool = False) -> dict:
        """Search selected message roles in the current account's supplied conversation."""
        from app.modules.chat.search import search_chat
        page = await asyncio.to_thread(search_chat, directory, conversation_id, query, before, 20, answers, questions)
        if page is None:
            raise HTTPException(404, "会话不存在")
        return page

    @app.get("/conversations/{conversation_id}/message-window")
    async def message_window(conversation_id: str, anchor: str | None = Query(default=None, min_length=1, max_length=80),
                             limit: int = Query(default=10, ge=0, le=50), after: bool = False) -> dict:
        """Load a target neighborhood or the newer messages immediately after a cursor."""
        conversation = storage.conversation(conversation_id)
        if conversation is None:
            raise HTTPException(404, "会话不存在")
        if after and (not anchor or not limit):
            raise ValueError("缺少向后分页的消息游标")
        page = (storage.message_window(conversation_id, anchor, limit, after) if anchor else
                {**storage.messages_page(conversation_id, limit or 10), "newer_cursor": None})
        if page is None:
            raise HTTPException(404, "消息已移除或不存在")
        return {**page, "conversation": conversation}

    def reserve_turn(value: RunInput, replace_user_id: str = "", moderated: bool = False) -> dict:
        """Reserve a task and begin model execution."""
        try:
            settings = preferences.get()
            conversation = storage.conversation(value.conversation_id)
            settings = settings.model_copy(deep=True)
            persona_ids = features.conversation_personas(conversation, {profile.id for profile in settings.personas}, settings.default_persona_id)
            persona_id = persona_ids[0]
            profile_persona = next((item for item in settings.personas if item.id == persona_id), None)
            if profile_persona is None:
                profile_persona = next(item for item in settings.personas if item.id == settings.default_persona_id)
            settings.persona = Persona(**profile_persona.model_dump())
            # Store the resolved identity with this run, independent of future edits.
            settings.default_persona_id = profile_persona.id
            for identity in persona_ids:
                resolved = persona_settings(settings, conversation, identity)
                if not app.state.api_keys.get(resolved.active_connection_id):
                    raise ValueError(f'{resolved.persona.assistant_name}的模型密钥不可用')
            settings = persona_settings(settings, conversation, profile_persona.id)
            return manager.create(value, settings, app.state.api_keys.get(settings.active_connection_id, ""), replace_user_id, moderated=moderated)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/runs", response_model=RunView)
    async def create_run(value: RunInput) -> dict:
        """Serialize new submissions with history replacement operations."""
        async with turn_lock:
            moderated = await manager.admit_content(value)
            for run_id, run in list(manager.runs.items()):
                if run.discussion and not run.terminal and run.conversation_id == value.conversation_id:
                    await manager.cancel(run_id, '新消息已到达，停止上一轮讨论')
            view = reserve_turn(value, moderated=moderated)
            drafts.consume(value.conversation_id, value.draft_revision)
            return view

    def require_workspace_admin() -> None:
        """Only the host administrator can authorize access to host files."""
        if not tools.privileged:
            raise HTTPException(403, "请在主程序使用管理员账号管理工作区")

    def validate_workspace(path: str) -> str:
        """Validate a chosen root without accepting a remote path change."""
        require_workspace_admin()
        if not path:
            return ""
        root = local_path(path)
        if not root.is_dir():
            raise ValueError("工作区目录不存在")
        return str(root)

    register_submission(app, storage, preferences, drafts, create_run, validate_workspace)

    @app.put("/conversations/{conversation_id}/workspace")
    async def select_workspace(conversation_id: str, value: WorkspaceSelection) -> dict:
        """Save the boundary for subsequent turns of this conversation."""
        async with turn_lock:
            result = storage.set_conversation_workspace(conversation_id, validate_workspace(value.path))
            if not result:
                raise HTTPException(404, "会话不存在")
            return result

    @app.post("/runs/{run_id}/workspace-approval/{identity}")
    async def decide_workspace(run_id: str, identity: str, value: WorkspaceDecision) -> dict:
        """Approve selected paths or skip a pending file operation."""
        if not tools.local_admin:
            raise HTTPException(403, "仅管理员可处理文件审批")
        try:
            manager.resolve_workspace_confirmation(run_id, identity, value, remote=remote_tool_request.get())
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        return {"saved": True}

    @app.post("/runs/{run_id}/command-approval/{identity}")
    async def decide_command(run_id: str, identity: str, value: CommandApprovalDecision) -> dict:
        """Accept a command decision from this authenticated account's administrator."""
        if not tools.local_admin:
            raise HTTPException(403, "仅管理员可审批外部命令")
        try:
            manager.resolve_command_confirmation(run_id, identity, value.allow, reuse=value.reuse)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        return {"saved": True}

    @app.put("/conversations/{conversation_id}/workspace-active")
    async def set_workspace_active(conversation_id: str, value: ToolEnableInput) -> dict:
        """Allow the owning account to pause or reuse its already selected folder."""
        if not tools.local_admin:
            raise HTTPException(403, "当前账号无权使用本机工作区")
        async with turn_lock:
            result = storage.set_workspace_active(conversation_id, value.enabled)
            if not result:
                raise HTTPException(409, "当前会话没有可用的工作区")
            return result

    @app.get("/tools/workspace-approvals")
    async def list_workspace_approvals() -> list[dict]:
        """List the current account's saved file permissions."""
        require_workspace_admin()
        return [{key: value for key, value in rule.items() if key != "anchor"} for rule in workspace_rules(storage)]

    @app.delete("/tools/workspace-approvals/{identity}")
    async def revoke_workspace_approval(identity: str) -> dict:
        """Stop future operations from using one persistent rule."""
        require_workspace_admin()
        storage.save_document("workspace_approvals", {"rules": [rule for rule in workspace_rules(storage) if rule["id"] != identity]})
        return {"saved": True}

    @app.post('/conversations/{conversation_id}/discussion/continue', response_model=RunView)
    async def continue_discussion(conversation_id: str) -> dict:
        """Resume the latest topic without consuming or replacing the current draft."""
        if not features.MULTI_PERSONA_DISCUSSION_ENABLED:
            raise HTTPException(400, '多人讨论已停用，请发送新的单人格消息')
        async with turn_lock:
            records = storage.messages(conversation_id)
            user = next((item for item in reversed(records) if item['role'] == 'user'), None)
            if not user:
                raise ValueError('没有可继续的话题')
            settings = preferences.get()
            conversation = storage.conversation(conversation_id)
            ids = conversation['persona_ids'] or [conversation['persona_id'] or settings.default_persona_id]
            if len(ids) < 2:
                raise ValueError('至少选择两个人格才能继续讨论')
            resolved = persona_settings(settings, conversation, ids[0])
            request = RunInput(conversation_id=conversation_id, text=user['content'], attachment_ids=user.get('attachment_ids', []))
            return manager.create(request, resolved, app.state.api_keys.get(resolved.active_connection_id, ''), continuation_user_id=user['id'], moderated=await manager.admit_content(request, user['id']))

    @app.post("/conversations/{conversation_id}/messages/{message_id}/regenerate", response_model=RunView | SubmittedTurnView)
    async def regenerate(conversation_id: str, message_id: str, value: RegenerateInput, include_messages: bool = False) -> dict:
        """Stop the owned run, validate replacement, then rewind and regenerate one turn."""
        async with turn_lock:
            records = storage.messages(conversation_id)
            index = next((i for i, item in enumerate(records) if item["id"] == message_id), None)
            if index is None:
                raise HTTPException(404, "消息不存在或不属于此对话")
            target = records[index]
            if value.mode == "edit":
                if target["role"] != "user" or not (value.text.strip() or target.get("attachment_ids")):
                    raise ValueError("请选择用户消息并填写非空内容")
                user = target
            else:
                if target["role"] != "assistant" or target["status"] not in {"failed", "cancelled", "interrupted"}:
                    raise ValueError("只能重试失败、中断或已停止的回复")
                user = next((item for item in reversed(records[:index]) if item["role"] == "user"), None)
                if not user:
                    raise ValueError("找不到对应的用户消息")
            content_input = RunInput(conversation_id=conversation_id, text=value.text if value.mode == "edit" else user["content"],
                                     attachment_ids=user.get("attachment_ids", []))
            moderated = await manager.admit_content(content_input, user["id"])
            for run_id, run in list(manager.runs.items()):
                if not run.terminal and run.conversation_id == conversation_id:
                    await manager.cancel(run_id)
            if features.MULTI_PERSONA_DISCUSSION_ENABLED and value.mode == 'retry' and target.get('discussion_id'):
                settings = persona_settings(preferences.get(), storage.conversation(conversation_id), target['persona_id'])
                row = storage.db.execute('SELECT snapshot FROM runs WHERE message_id=?', (target['id'],)).fetchone()
                snapshot = json.loads(row[0]) if row else {}
                source_id = snapshot.get('source_user_id') or user['id']
                view = manager.create(content_input, settings, app.state.api_keys.get(settings.active_connection_id, ''), continuation_user_id=source_id, group_id=target['discussion_id'], reply_to_id=target['id'], persona_only=True, supplement=True, read_only=snapshot.get('read_only', False), moderated=moderated)
                return submission_result(storage, view, conversation_id) if include_messages else view
            user_index = next(i for i, item in enumerate(records) if item["id"] == user["id"])
            assistant_ids = [item["id"] for item in records[user_index + 1:] if item["role"] == "assistant"]
            snapshot = {}
            if assistant_ids:
                row = storage.db.execute("SELECT snapshot FROM runs WHERE message_id=?", (assistant_ids[0],)).fetchone()
                if row:
                    snapshot = json.loads(row[0])
            references = value.capability_references if value.mode == "edit" else None
            selected = references if references is not None else [MessageCapability.model_validate(item) for item in user.get("capability_references", [])]
            request = RunInput(conversation_id=conversation_id, text=value.text if value.mode == "edit" else user["content"],
                attachment_ids=user.get("attachment_ids", []),
                capability_references=selected, skill_ids=[item.id for item in selected if item.kind == "skill"],
                tool_names=[item.id for item in selected if item.kind == "tool"],
                knowledge_ids=snapshot.get("knowledge_ids"), use_memory=snapshot.get("use_memory"), use_graph=snapshot.get("use_graph"))
            # reserve_turn validates credentials, skills, scopes and context before deleting history.
            extraction_jobs = cognition.message_job_ids(assistant_ids)
            view = reserve_turn(request, user["id"], moderated)
            await manager.cancel_followups(assistant_ids)
            for job_id in extraction_jobs:
                await cognition.cancel(job_id)
            removed = {item["id"] for item in records[user_index + 1:]}
            for run_id, run in list(manager.runs.items()):
                if run.view["message_id"] in removed:
                    manager.runs.pop(run_id)
            await cognition.reconcile()
            return submission_result(storage, view, conversation_id, user['id']) if include_messages else view

    @app.get('/conversations/{conversation_id}/active-run')
    async def active_run(conversation_id: str) -> dict | None:
        """Expose the current root task for page re-entry on either device."""
        return next((run.view.copy() for run in manager.runs.values() if run.conversation_id == conversation_id and not run.terminal and not run.discussion_child), None)

    @app.get('/runs/{run_id}/poll')
    async def poll_run(run_id: str, after: int | None = Query(default=None, ge=0), wait: float = Query(default=12, ge=0, le=15)) -> JSONResponse:
        """Return bounded JSON updates for tunnels that do not support SSE."""
        if run_id not in manager.runs:
            raise HTTPException(404, '任务不存在')
        return JSONResponse(await manager.poll(run_id, after, wait), headers={'Cache-Control': 'no-store'})

    @app.get('/runs/{run_id}/observe')
    async def observe_run(run_id: str) -> StreamingResponse:
        """Allow independent browser viewers without claiming or cancelling the desktop stream."""
        if run_id not in manager.runs:
            raise HTTPException(404, '任务不存在')
        return StreamingResponse(manager.observe(run_id), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    @app.get("/runs/{run_id}/events")
    async def run_events(run_id: str) -> StreamingResponse:
        """Allow a single event consumer per task to prevent competing readers."""
        run = manager.runs.get(run_id)
        if not run:
            raise HTTPException(404, "任务不存在")
        if run.claimed:
            raise HTTPException(409, "任务事件流已被订阅，请重新加载历史消息")
        run.claimed = True
        return StreamingResponse(manager.events(run_id), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/runs/{run_id}/cancel", response_model=RunView)
    async def cancel_run(run_id: str) -> dict:
        """Stop upstream generation and any active tool process."""
        if run_id not in manager.runs:
            raise HTTPException(404, "任务不存在")
        return await manager.cancel(run_id)

    @app.post("/runs/{run_id}/tool-confirmation/{execution_id}/{action}")
    async def decide_tool(run_id: str, execution_id: str, action: Literal["enable", "skip"]) -> dict:
        """Resolve a tool confirmation using the authenticated account's run manager."""
        if action == "enable" and remote_tool_request.get() and not tools.local_admin:
            raise HTTPException(403, "仅管理员可远程启用工具")
        try:
            manager.resolve_tool_confirmation(run_id, execution_id, action == "enable")
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        return {"saved": True}

    @app.get("/tools")
    async def list_tools() -> list[dict]:
        """List reusable tool capabilities and candidate activation state."""
        return tools.list()

    @app.get("/tool-artifacts/{identity}")
    async def tool_artifact(identity: str) -> FileResponse:
        """Download a registered generated file through the authenticated local API."""
        path, metadata = tools.bundled.artifact(identity)
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(
            Path(metadata["name"]).suffix.lower(), "application/octet-stream")
        return FileResponse(path, filename=metadata["name"], media_type=mime, headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/tool-artifacts/{identity}/preview")
    async def tool_artifact_preview(identity: str) -> dict:
        """Preview only account-owned registered files without exposing source paths."""
        from app.modules.tools.artifact_preview import preview_artifact
        path, metadata = tools.bundled.artifact(identity)
        try:
            return await asyncio.to_thread(preview_artifact, path, metadata["name"])
        except Exception as error:
            raise HTTPException(status_code=400, detail=str(error)[:300]) from error

    @app.get("/tool-artifacts/{identity}/layout", response_model=None)
    async def tool_artifact_layout(identity: str, sheet: int = 0, offset: int = 0) -> FileResponse | dict:
        """Render only the selected account's registered generated document."""
        from app.modules.chat.document_layout import document_layout
        path, metadata = tools.bundled.artifact(identity)
        if min(sheet, offset) < 0:
            raise ValueError("预览页码无效")
        return await asyncio.to_thread(document_layout, path, metadata["name"], sheet, offset)

    @app.post("/tools/candidates")
    async def save_tool(value: ToolDraftInput) -> dict:
        """Save a manually authored or model-generated candidate without executing it."""
        try:
            return tools.save_candidate(value)
        except Exception as error:
            raise HTTPException(400, "工具语法或参数 Schema 无效") from error

    @app.put("/tools/{name}/enabled")
    async def enable_tool(name: str, value: ToolEnableInput) -> dict:
        """Apply explicit user activation of a trusted local script."""
        try:
            tools.set_enabled(name, value.enabled)
            return {"saved": True}
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.put("/tools/{name}/access")
    async def tool_access(name: str, value: ToolAccessInput) -> dict:
        """Update the distribution policy of a reviewed project tool."""
        try:
            tools.set_access(name, value.access)
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error
        return {"saved": True}

    @app.get("/settings/automatic/{capability}")
    async def automatic_capability(capability: Literal["tools", "skills"]) -> dict[str, bool]:
        """Return the current account's automatic matching preference."""
        settings = preferences.get()
        return {"enabled": settings.auto_match_tools if capability == "tools" else settings.auto_match_skills}

    @app.put("/settings/automatic/{capability}")
    async def update_automatic_capability(capability: Literal["tools", "skills"], value: ToolEnableInput) -> dict[str, bool]:
        """Save one matching preference for the following turns."""
        preferences.save_automatic_capability(capability, value.enabled)
        return {"enabled": value.enabled}

    @app.get("/skills")
    async def list_skills() -> list[dict]:
        """List bundled and user-provided skill metadata."""
        return skills.list()

    @app.put("/skills/{skill_id}/enabled")
    async def enable_skill(skill_id: str, value: ToolEnableInput) -> dict:
        """Save a skill activation flag for subsequent turns."""
        if skill_id not in skills.discover():
            raise HTTPException(404, "技能不存在")
        flags = storage.document("skills", {})
        flags[skill_id] = value.enabled
        storage.save_document("skills", flags)
        return {"saved": True}

    frontend = resources / "frontend" / "dist"
    if frontend.exists():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")

    return app


def main() -> None:
    """Bind an ephemeral loopback socket and publish a machine-readable ready event."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--runtime-sources", type=Path)
    parser.add_argument("--tool-python", required=True)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--legacy-data-dir", type=Path, action="append", default=[])
    parser.add_argument("--dev-origin", default="")
    parser.add_argument("--development", action="store_true")
    arguments = parser.parse_args()
    diagnostics = Diagnostics(arguments.data_dir)
    import faulthandler
    faulthandler.enable()
    original_hook = sys.excepthook
    def fatal_hook(kind, error, trace):
        """Record uncaught backend failures before normal interpreter reporting."""
        diagnostics.exception('uncaught_exception', error)
        original_hook(kind, error, trace)
    sys.excepthook = fatal_hook
    diagnostics.write('backend_starting')
    migrate_user_data(arguments.data_dir, arguments.legacy_data_dir)
    application = create_app(arguments.data_dir, os.environ["AGENT_SESSION_TOKEN"], arguments.resources, arguments.tool_python, arguments.dev_origin,
                             development=arguments.development, runtime_sources=arguments.runtime_sources)
    diagnostics = application.state.diagnostics
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", arguments.port))
    port = listener.getsockname()[1]
    print(json.dumps({"event": "bound", "port": port}), flush=True)
    server = uvicorn.Server(uvicorn.Config(application, log_level="warning", access_log=False, timeout_graceful_shutdown=5))
    # A broken desktop parent closes stdin; graceful shutdown then drains owned tasks.
    async def serve() -> None:
        """Monitor desktop ownership concurrently with the HTTP server."""
        async def monitor_parent() -> None:
            """Observe the parent pipe without blocking the event loop."""
            await asyncio.to_thread(sys.stdin.buffer.read, 1)
            server.should_exit = True
        watcher = asyncio.create_task(monitor_parent())
        try:
            await server.serve(sockets=[listener])
        finally:
            watcher.cancel()
    asyncio.run(serve())


if __name__ == "__main__":
    if '--portable-data' in sys.argv:
        from app.infrastructure.portable_data import main as portable_main
        portable_main()
    else:
        main()
