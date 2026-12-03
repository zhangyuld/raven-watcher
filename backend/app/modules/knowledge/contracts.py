"""Knowledge module inputs; embedding credentials stay in the existing session vault."""

from pydantic import BaseModel, Field, field_validator


class ScanSettingsInput(BaseModel):
    """Application-wide polling control, independent of embedding consent."""

    enabled: bool


class LibraryInput(BaseModel):
    """User-managed collection and explicit default search participation."""

    name: str = Field(min_length=1, max_length=80)
    is_default: bool = False

    @field_validator("name")
    @classmethod
    def visible_name(cls, value: str) -> str:
        """Require a visible collection name."""
        if not value.strip():
            raise ValueError("知识库名称不能为空")
        return value.strip()


class EmbeddingInput(BaseModel):
    """Explicit opt-in for a separately selected compatible embedding model."""

    connection_id: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=200)
    consent: bool = False

    @field_validator("model")
    @classmethod
    def model_name(cls, value: str) -> str:
        """Reject blank model identifiers."""
        if not value.strip():
            raise ValueError("请填写向量模型名称")
        return value.strip()
