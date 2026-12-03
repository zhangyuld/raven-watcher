"""Persona memory controls and explicit portable-archive operations."""
from pydantic import BaseModel, ConfigDict, Field


class MemorySettings(BaseModel):
    """Conservative byte-token allowance across a complete answer or discussion."""
    model_config = ConfigDict(extra='forbid')
    token_budget: int = Field(default=1500, ge=200, le=3000)


class ConversationMemoryInput(BaseModel):
    """Conversation consent never deletes previously stored memory."""
    enabled: bool


class ArchiveSelection(BaseModel):
    """None exports all owners; empty owner identifies shared user memory."""
    persona_ids: list[str] | None = Field(default=None, max_length=51)


class RestoreInput(BaseModel):
    """Preview identity and explicit original-owner to destination mapping."""
    preview_id: str = Field(min_length=1, max_length=80)
    mapping: dict[str, str] = Field(default_factory=dict, max_length=51)
    create_personas: bool = False


class SummaryInput(BaseModel):
    """Human maintenance of a derived conversation synopsis."""
    text: str = Field(min_length=1, max_length=4000)


class HistoryInput(BaseModel):
    """Explicit permission to summarize eligible historical conversations."""
    persona_id: str = Field(min_length=1, max_length=80)
