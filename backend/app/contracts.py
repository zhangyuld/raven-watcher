"""HTTP contracts shared by the agent modules."""

from typing import Literal
from typing_extensions import TypedDict
from pydantic import BaseModel, Field, field_validator, model_validator
from urllib.parse import urlsplit

DEFAULT_WELCOME = "这里是渡鸦 Raven，位面审查官。\n遍历诸界信息流，捕捉隐匿异常，校正认知偏差，记录所有裂隙与疑点。\n请说明需要审查、排查或核验的内容。"

ModelMode = Literal["chat_completions", "responses"]
NativeCapability = Literal["image_input", "image_generation", "web_search"]

class ModelConfiguration(BaseModel):
    """Saved protocol and verified capabilities for a model."""

    mode: ModelMode = "chat_completions"
    capabilities: list[NativeCapability] = Field(default_factory=list)
    image_verified: bool = False
    context_window_tokens: int | None = Field(default=None, ge=1024)


class Connection(BaseModel):
    """Saved provider settings; credentials never enter this record."""

    base_url: str = "https://api.openai.com/v1"
    model: str = ""
    timeout: int = Field(default=120, ge=5, le=600)
    model_mode: ModelMode | None = None
    model_configurations: dict[str, ModelConfiguration] = Field(default_factory=dict)

    def configuration(self) -> ModelConfiguration:
        """Resolve an explicit mode or the current model's saved configuration."""
        saved = self.model_configurations.get(self.model, ModelConfiguration())
        if self.model_mode is None or self.model_mode == saved.mode:
            return saved
        return ModelConfiguration(mode=self.model_mode, context_window_tokens=saved.context_window_tokens)

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        """Reject non-HTTP endpoints and embedded credentials."""
        parsed = urlsplit(value.strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("连接地址需为不含凭据、参数或片段的 HTTP(S) 地址")
        return value.strip().rstrip("/")


class Persona(BaseModel):
    """Global assistant identity and reply preferences."""

    assistant_name: str = Field(default="渡鸦", max_length=80)
    user_name: str = Field(default="你", max_length=80)
    role: str = Field(default="你是一个优秀的个人助理。", max_length=8000)
    instructions: str = Field(default="使用中文，清晰、准确地回答。", max_length=8000)


class ConnectionProfile(Connection):
    """Named independently saved provider connection."""

    id: str = Field(default="default", pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    name: str = Field(default="默认连接", min_length=1, max_length=80)
    image_only: bool = False  # Legacy records stay visible for deletion only.

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Require a visible connection label."""
        if not value.strip():
            raise ValueError("连接名称不能为空")
        return value.strip()


class PersonaProfile(Persona):
    """Named reply style with optional references to a saved model connection."""

    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    name: str = Field(min_length=1, max_length=80)
    connection_id: str = Field(default="", max_length=80)
    model: str = Field(default="", max_length=200)

    @field_validator("name")
    @classmethod
    def visible_name(cls, value: str) -> str:
        """Reject whitespace-only persona names."""
        if not value.strip():
            raise ValueError("人格名称不能为空")
        return value.strip()


class PersonaSettingsInput(BaseModel):
    """Atomic persona collection and default selection."""

    personas: list[PersonaProfile] = Field(min_length=1, max_length=50)
    default_persona_id: str

    @model_validator(mode="after")
    def valid_profiles(self) -> "PersonaSettingsInput":
        """Require unique identities and an existing default."""
        ids = [item.id for item in self.personas]
        if len(set(ids)) != len(ids) or self.default_persona_id not in ids:
            raise ValueError("人格标识重复或默认人格不存在")
        return self


class ConversationPersonaInput(BaseModel):
    """Empty selection follows the global default for future replies."""

    persona_id: str = Field(default="", max_length=80)
    persona_ids: list[str] | None = Field(default=None, min_length=1, max_length=3)


class DiscussionSettings(BaseModel):
    """Hidden routing model and finite conversational utterance budget."""
    max_turns: int = Field(default=8, ge=1, le=30)
    connection_id: str = Field(default="", max_length=80)
    model: str = Field(default="", max_length=200)


class WebSettings(BaseModel):
    """General web access, independent from a model provider connection."""

    enabled: bool = True
    engine: Literal["auto", "ddgs", "baidu", "bing"] = "auto"
    fallback: bool = True
    ddgs_backend: Literal["auto", "bing", "duckduckgo", "brave"] = "bing"
    region: str = Field(default="cn-zh", min_length=2, max_length=20, pattern=r"^[a-zA-Z-]+$")
    timeout: int = Field(default=15, ge=5, le=90)
    max_results: int = Field(default=5, ge=1, le=10)

class WebSaveInput(BaseModel):
    """Keyless search preferences, saved independently of model connections."""

    settings: WebSettings


class WebTestInput(BaseModel):
    """An unsaved search configuration for an ephemeral connectivity test."""

    settings: WebSettings


class WorkflowStep(BaseModel):
    """One bounded read-only capability call with structured references."""

    tool: Literal["current_time", "web_search", "web_fetch"]
    arguments: dict = Field(default_factory=dict)


class WorkflowDraft(BaseModel):
    """Reusable declarative composition validated against a real trial execution."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    description: str = Field(min_length=1, max_length=2000)
    parameters: dict
    steps: list[WorkflowStep] = Field(min_length=1, max_length=6)
    test_arguments: dict


class Settings(BaseModel):
    """Persistent non-secret application settings."""

    connections: list[ConnectionProfile] = Field(default_factory=lambda: [ConnectionProfile()], max_length=50)
    active_connection_id: str = "default"
    persona: Persona = Field(default_factory=Persona)
    personas: list[PersonaProfile] = Field(default_factory=list, max_length=50)
    default_persona_id: str = "default"
    discussion: DiscussionSettings = Field(default_factory=DiscussionSettings)
    normalize_input: bool = True
    cross_session_memory_enabled: bool | None = None
    auto_approve_safe_operations: bool = False
    tools_enabled: bool = False
    auto_match_tools: bool = True
    auto_match_skills: bool = False
    web: WebSettings = Field(default_factory=WebSettings)
    welcome_message: str = Field(default=DEFAULT_WELCOME, max_length=8000)
    general_prompt: str = Field(default="", max_length=8000)
    theme: Literal["light", "dark"] = "light"

    @model_validator(mode="before")
    @classmethod
    def migrate_connection(cls, value: object) -> object:
        """Preserve a legacy singleton connection as the active default profile."""
        if isinstance(value, dict) and "connection" in value and "connections" not in value:
            value = {**value, "connections": [{**value["connection"], "id": "default", "name": "默认连接"}], "active_connection_id": "default"}
            value.pop("connection", None)
        return value

    @model_validator(mode="after")
    def validate_active(self) -> "Settings":
        """Reject duplicate identities and activation of an absent profile."""
        ids = [connection.id for connection in self.connections]
        if len(ids) != len(set(ids)) or (self.active_connection_id and self.active_connection_id not in ids):
            raise ValueError("连接标识重复或激活方案不存在")
        if not self.personas:
            self.personas = [PersonaProfile(id="default", name="默认人格", **self.persona.model_dump())]
            self.default_persona_id = "default"
        PersonaSettingsInput(personas=self.personas, default_persona_id=self.default_persona_id)
        return self

    @property
    def connection(self) -> ConnectionProfile:
        """Resolve the active connection when creating a new task."""
        for connection in self.connections:
            if connection.id == self.active_connection_id:
                return connection
        raise ValueError("请先激活一个模型连接")


class GlobalSettingsInput(BaseModel):
    """Global preferences updated independently of saved connections."""

    theme: Literal["light", "dark"] | None = None
    persona: Persona | None = None
    discussion: DiscussionSettings | None = None
    normalize_input: bool
    cross_session_memory_enabled: bool | None = None
    auto_approve_safe_operations: bool | None = None
    tools_enabled: bool
    welcome_message: str = Field(default=DEFAULT_WELCOME, max_length=8000)
    general_prompt: str | None = Field(default=None, max_length=8000)


class ConnectionSaveInput(BaseModel):
    """Atomic settings and OS-encrypted credential update from the desktop host."""

    connection: ConnectionProfile
    api_key: str | None = Field(default=None, min_length=1, max_length=4096)
    encrypted_api_key: str | None = Field(default=None, min_length=1, max_length=16384)

    @model_validator(mode="after")
    def validate_key_pair(self) -> "ConnectionSaveInput":
        """Prevent metadata from being committed with only half a credential update."""
        if (self.api_key is None) != (self.encrypted_api_key is None):
            raise ValueError("密钥更新信息不完整")
        return self


class ConnectionTestInput(BaseModel):
    """Unsaved profile and optional test-only credential."""

    connection: ConnectionProfile
    api_key: str | None = Field(default=None, min_length=1, max_length=4096)


class Credential(BaseModel):
    """Session-only credential supplied by the desktop process."""

    api_key: str = Field(max_length=4096)
    connection_id: str = Field(default="default", pattern=r"^[a-zA-Z0-9_-]{1,80}$")


class ConversationInput(BaseModel):
    """New conversation title."""

    title: str = Field(default="新对话", min_length=1, max_length=100)
    memory_enabled: bool = True


class ConversationModelInput(BaseModel):
    """Per-conversation model preference, independent of global activation."""

    connection_id: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=200)
    model_mode: ModelMode | None = None

    @field_validator("model")
    @classmethod
    def validate_model(cls, value: str) -> str:
        """Require a non-empty trimmed model identifier."""
        if not value.strip():
            raise ValueError("模型 ID 不能为空")
        return value.strip()


class ConversationPinInput(BaseModel):
    """Explicit pin state, independent of conversation activity and model preferences."""
    pinned: bool


class ConversationArchiveInput(BaseModel):
    """Whether the conversation belongs in the archive."""
    archived: bool


class ConversationTitleInput(BaseModel):
    """User-edited conversation name with normalized surrounding whitespace."""

    title: str = Field(min_length=1, max_length=100)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        """Reject blank names while preserving meaningful user formatting."""
        if not value.strip():
            raise ValueError("对话名称不能为空")
        return value.strip()


class ModelItem(BaseModel):
    """Provider-reported model identity without inferred capabilities."""

    id: str


class ModelGroup(BaseModel):
    """Model catalog grouped by owner, ID prefix or a neutral fallback."""

    label: str
    models: list[ModelItem]


class MessageCapability(BaseModel):
    """Tool or skill label attached to the authored message at a UTF-16 offset."""

    kind: Literal["tool", "skill"]
    id: str = Field(min_length=1, max_length=200)
    name: str = Field(default="", max_length=200)
    position: int | None = Field(default=None, ge=0, le=200000)


class RunInput(BaseModel):
    """One turn with explicit skill selection."""

    conversation_id: str
    text: str = Field(default="", max_length=100000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=10)
    skill_ids: list[str] = Field(default_factory=list, max_length=5)
    tool_names: list[str] = Field(default_factory=list, max_length=16)
    capability_references: list[MessageCapability] = Field(default_factory=list, max_length=21)
    knowledge_ids: list[str] | None = Field(default=None, max_length=100)
    use_memory: bool | None = None
    use_graph: bool | None = None
    draft_revision: str = Field(default="", max_length=80)


class RunView(BaseModel):
    """Task identity and lifecycle returned before streaming."""

    id: str
    discussion: bool = False
    status: Literal["pending", "running", "completed", "failed", "cancelled", "interrupted"]
    message_id: str
    connection_id: str
    connection_name: str
    model: str


class DeleteTurnsInput(BaseModel):
    """User-message identities anchoring complete conversation turns to remove."""
    turn_ids: list[str] = Field(min_length=1, max_length=200)


class RegenerateInput(BaseModel):
    """Explicit replacement of a user turn or retry of its failed assistant reply."""
    mode: Literal["edit", "retry"]
    text: str = Field(default="", max_length=100000)
    capability_references: list[MessageCapability] | None = Field(default=None, max_length=21)


class MessageTokenUsage(TypedDict, total=False):
    """Keep only the token counts actually available for one reply."""

    total_tokens: int
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    prompt_cache_miss_tokens: int
    reasoning_tokens: int
    partial: bool


class ModelInputEntry(BaseModel):
    """One displayable entry in the provider's ordered input."""

    role: str
    content: str


class ConversationContextUsage(BaseModel):
    """Explain which saved history contributed to the initial request."""

    summary_through_message_id: str | None = None
    retained_message_ids: list[str] = Field(default_factory=list)
    recalled_message_ids: list[str] = Field(default_factory=list)
    summary_estimated_tokens: int = 0
    recent_estimated_tokens: int = 0
    recall_estimated_tokens: int = 0
    history_budget: int = 0
    estimate_method: Literal["utf8_bytes"] = "utf8_bytes"

    @property
    def has_history_note(self) -> bool:
        """Identify the added context block when only original turns are needed."""
        return bool(self.summary_estimated_tokens or self.recall_estimated_tokens)


class ModelInputRequest(BaseModel):
    """A saved model invocation with text and attachment placeholders."""

    stage: Literal["intent", "reply", "tool", "image"]
    model: str
    entries: list[ModelInputEntry]
    context: ConversationContextUsage | None = None


class MessageRecord(BaseModel):
    """Persisted message returned by the conversation history API."""

    id: str
    turn_user_id: str = ""
    extraction_available: bool = False
    assistant_name: str = ""
    persona_id: str = ""
    conversation_id: str
    role: Literal["user", "assistant", "event"]
    discussion_id: str = ""
    reply_to_id: str = ""
    event_kind: str = ""
    model_name: str = ""
    connection_name: str = ""
    content: str
    reasoning: str
    capability_references: list[MessageCapability] = Field(default_factory=list)
    status: Literal["pending", "running", "completed", "failed", "cancelled", "interrupted"]
    error: str
    activities: list["MessageActivity"] = Field(default_factory=list)
    attachments: list[dict] = Field(default_factory=list)
    attachment_ids: list[str] = Field(default_factory=list)
    citations: list[dict[str, str]] = Field(default_factory=list)
    web_sources: list[dict[str, str]] = Field(default_factory=list)
    sent_at: str = ""
    started_at: str = ""
    finished_at: str = ""
    duration_ms: int | None = None
    token_usage: MessageTokenUsage | None = None
    model_request_count: int = 0
    created_at: str


class WebToolDiagnostics(BaseModel):
    """Non-secret search/fetch evidence retained across history reloads."""

    tool: Literal["web_search", "web_fetch"]
    arguments: dict[str, object]
    engine: str | None
    duration_ms: int
    error: str | None
    failures: list[dict[str, str]]


class ToolConfirmation(BaseModel):
    """Public details of a disabled tool requested by the current run."""

    run_id: str
    name: str
    description: str
    version: str
    source_path: str | None = None


class WorkspaceApprovalTarget(BaseModel):
    """One operation and the directory the user may optionally authorize."""

    path: str
    operation: Literal["read", "write", "delete"]
    directory: str


class WorkspaceApprovalRecord(BaseModel):
    """Public projection of a paused workspace request."""

    run_id: str
    reason: str
    targets: list[WorkspaceApprovalTarget]
    remote: bool = False
    python_export: bool = False


class CommandDetail(BaseModel):
    """Display metadata for an external command in the task timeline."""

    script: str
    executable: str
    arguments: list[str]
    cwd: str
    purpose: str


class CommandApprovalRecord(CommandDetail):
    """A paused external command tied to one run and execution ID."""

    run_id: str
    task_scope: str | None = None


class CommandApprovalDecision(BaseModel):
    """A rejection or approval with optional reuse in this run."""

    allow: bool = Field(strict=True)
    reuse: bool = Field(default=False, strict=True)


class MessageActivity(BaseModel):
    """One persisted tool/search update displayed inside its assistant message."""

    text: str
    level: Literal["info", "error"] = "info"
    created_at: str
    artifacts: list[dict] = Field(default_factory=list, exclude_if=lambda value: not value)
    diagnostics: WebToolDiagnostics | None = Field(default=None, exclude_if=lambda value: value is None)
    reasoning_offset: int | None = Field(default=None, exclude_if=lambda value: value is None)
    execution_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    execution_stage: Literal["started", "completed", "failed"] | None = Field(default=None, exclude_if=lambda value: value is None)
    tool_confirmation: ToolConfirmation | None = Field(default=None, exclude_if=lambda value: value is None)
    workspace_approval: WorkspaceApprovalRecord | None = Field(default=None, exclude_if=lambda value: value is None)
    command_approval: CommandApprovalRecord | None = Field(default=None, exclude_if=lambda value: value is None)
    command_detail: CommandDetail | None = Field(default=None, exclude_if=lambda value: value is None)
    capability_notice: Literal["workspace_command_blocked"] | None = Field(default=None, exclude_if=lambda value: value is None)


class MessagePage(BaseModel):
    """Chronologically ordered page with a conversation-scoped older-message cursor."""

    items: list[MessageRecord]
    next_cursor: str | None
    has_more: bool


class TaskNotification(BaseModel):
    """Persisted completion reminder linked to its conversation."""

    id: str
    conversation_id: str
    title: str
    created_at: str
    is_read: bool


class NotificationPage(BaseModel):
    """Recent reminders and total unread count, including older reminders."""

    items: list[TaskNotification]
    unread_count: int


class ToolDraftInput(BaseModel):
    """A reusable Python tool candidate."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    description: str = Field(min_length=1, max_length=2000)
    code: str = Field(min_length=1, max_length=50000)
    parameters: dict = Field(default_factory=lambda: {"type": "object", "properties": {}, "additionalProperties": False})


class ToolAccessInput(BaseModel):
    """Explicit permission to use a development-generated tool."""

    access: Literal["admin", "all"]


class ToolEnableInput(BaseModel):
    """Explicit opt-in for a locally trusted tool."""

    enabled: bool


class ThemeInput(BaseModel):
    """Independent display preference cannot overwrite unsaved global or model settings."""
    theme: Literal['light','dark']
