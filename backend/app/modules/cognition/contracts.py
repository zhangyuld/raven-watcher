"""Validated memory and graph edits, independent of embedding providers."""

from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Input(BaseModel):
    """Reject unknown fields and trim strings at the application boundary."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Preferences(Input):
    """Independent retrieval, extraction and automatic-admission preferences."""
    memory_enabled: bool = True
    graph_enabled: bool = True
    automatic_memory: bool = True
    automatic_graph: bool = True
    auto_save_memory: bool = True
    auto_save_graph: bool = True


def date_value(value: str) -> str:
    """Normalize optional dates to UTC so SQLite comparisons remain ordered."""
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat()
    except ValueError as error:
        raise ValueError("请输入有效日期") from error


class MemoryInput(Input):
    """One explicit assertion and its conflict identity."""
    category: str = Field(min_length=1, max_length=80)
    key: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=4000)
    expires_at: str = ""
    persona_id: str = Field(default="", max_length=80)
    _date = field_validator("expires_at")(date_value)


class EntityInput(Input):
    """A named entity with searchable aliases."""
    name: str = Field(min_length=1, max_length=120)
    entity_type: str = Field(min_length=1, max_length=80)
    aliases: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("aliases")
    @classmethod
    def aliases_valid(cls, values: list[str]) -> list[str]:
        """Reject unusable aliases rather than storing unbounded model output."""
        if any(not item.strip() or len(item) > 120 for item in values):
            raise ValueError("别名应为 1–120 个字符")
        return list(dict.fromkeys(item.strip() for item in values))


class EntityEditInput(EntityInput):
    """An optional explicit recall scope on a user-authored entity write."""
    scope_owners: list[str] = Field(default_factory=list, max_length=100)


class RelationInput(Input):
    """Directed relationship with optional validity interval."""
    subject_id: str = Field(min_length=1, max_length=80)
    predicate: str = Field(min_length=1, max_length=120)
    object_id: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=4000)
    valid_from: str = ""
    valid_until: str = ""
    _dates = field_validator("valid_from", "valid_until")(date_value)

    @model_validator(mode="after")
    def interval(self) -> "RelationInput":
        """Prevent reversed relationship intervals."""
        if self.valid_from and self.valid_until and self.valid_from > self.valid_until:
            raise ValueError("结束日期不能早于开始日期")
        return self


class ReviewInput(Input):
    """Conflict resolution always comes from the user."""
    action: Literal["confirm", "replace", "keep", "reject"]


class MergeInput(Input):
    """Destination for an explicit entity merge."""
    target_id: str
    source_ids: list[str] = Field(default_factory=list, max_length=199)
    align_scope: bool = False


class ExtractionInput(Input):
    """A single selected source, never an implicit history scan."""
    mode: Literal["memory", "graph"]
    source_kind: Literal["message", "document", "memory"]
    source_id: str = Field(min_length=1, max_length=80)


class MemoryCandidate(MemoryInput):
    """Model assertion backed by an exact source substring."""
    quote: str = Field(min_length=1, max_length=1000)


class EntityCandidate(EntityInput):
    """Model entity backed by an exact source substring."""
    quote: str = Field(min_length=1, max_length=1000)


class RelationCandidate(Input):
    """Model relation endpoints must name entities in the same response."""
    subject: str = Field(min_length=1, max_length=120)
    predicate: str = Field(min_length=1, max_length=120)
    object: str = Field(min_length=1, max_length=120)
    quote: str = Field(min_length=1, max_length=1000)


class Candidates(Input):
    """Bound the whole extraction result before any facts are written."""
    memories: list[MemoryCandidate] = Field(default_factory=list, max_length=20)
    entities: list[EntityCandidate] = Field(default_factory=list, max_length=20)
    relations: list[RelationCandidate] = Field(default_factory=list, max_length=20)


class BatchInput(Input):
    """Explicit historical scope; disabled-chat messages remain excluded."""
    conversation_ids: list[str] = Field(default_factory=list, max_length=100)
    modes: list[Literal["memory", "graph"]] = Field(min_length=1, max_length=2)
    retry_failed: bool = False
    job_ids: list[str] = Field(default_factory=list, max_length=10000)
    force: bool = False


class MaintenanceSettings(Input):
    """Local periodic maintenance does not issue semantic-model requests."""
    enabled: bool = True
    interval_hours: int = Field(default=24, ge=1, le=168)


class QualityUpdate(Input):
    """Human importance pins protect records from automatic retirement."""
    pinned: bool


class RetentionInput(Input):
    """Explicit protection independent of conversation ownership."""
    enabled: bool


class RecallScopeInput(Input):
    """Explicit account-local resource assignment; null excludes unclassified data from recall."""
    kind: Literal['entity', 'relation', 'library', 'document']
    identities: list[str] = Field(min_length=1, max_length=200)
    owners: list[str] | None = Field(default=None, max_length=50)
    inherit: bool = False


class GraphImportConfirmation(Input):
    """Confirm one previously validated in-memory workbook preview."""
    preview_id: str = Field(min_length=1, max_length=80)


class QualitySnapshot(Input):
    """Validate optional portable score metadata independently of fact assertions."""
    importance: int = Field(default=65, ge=0, le=100)
    factuality: int = Field(default=90, ge=0, le=100)
    freshness: int = Field(default=100, ge=0, le=100)
    confidence: float = Field(default=.9, ge=0, le=1)
    score: int = Field(default=80, ge=0, le=100)
    reason: str = Field(default='', max_length=1200)
    method: str = Field(default='local_evidence_heuristic_v1', max_length=100)
    human_reviewed: bool = False
    pinned: bool = False


class FactBatchInput(Input):
    """Explicit current-page identities; filters never expand a destructive request."""
    kind: Literal['memory', 'entity', 'relation']
    action: Literal['delete', 'pin', 'unpin', 'retain', 'release', 'confirm', 'reject']
    identities: list[str] = Field(min_length=1, max_length=200)

    @field_validator('identities')
    @classmethod
    def validate_identities(cls, values: list[str]) -> list[str]:
        """Reject empty or duplicate identities rather than repeating a write."""
        if any(not value.strip() or len(value) > 100 for value in values) or len(values) != len(set(values)):
            raise ValueError('记录ID不能为空、超长或重复')
        return values
