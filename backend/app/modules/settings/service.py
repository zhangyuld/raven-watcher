"""Named model connections, atomic credential persistence and legacy migration."""

from typing import Literal

from app.contracts import Settings, ConnectionSaveInput, GlobalSettingsInput, PersonaSettingsInput, Persona
from app.modules.settings.personas import starter_personas
from app.infrastructure.storage import Storage


class SettingsService:
    """Keep global preferences and connection activation independent."""

    def __init__(self, storage: Storage) -> None:
        """Persist normalized legacy configuration without touching conversation history."""
        self.storage = storage
        raw = storage.document("settings", {})
        normalized = Settings.model_validate(raw).model_dump()
        if "personas" not in raw and "persona" not in raw:
            profiles = starter_personas()
            default = next(item for item in profiles if item.id == "xiling")
            normalized["personas"] = [item.model_dump() for item in profiles]
            normalized["default_persona_id"] = default.id
            normalized["persona"] = Persona(**default.model_dump()).model_dump()
        elif "personas" not in raw:
            normalized["personas"] += [item.model_dump() for item in starter_personas()]
        migration = storage.document("xiling_persona_v1", {})
        migration_complete = migration.get("migrated", False)
        if not migration_complete:
            has_xiling = any(item["id"] == "xiling" for item in normalized["personas"])
            if not has_xiling and len(normalized["personas"]) < 50:
                normalized["personas"].append(next(item.model_dump() for item in starter_personas() if item.id == "xiling"))
                has_xiling = True
            migration_complete = has_xiling
        normalized["personas"].sort(key=lambda item: item["id"] != "xiling")
        documents = {}
        if raw != normalized:
            documents["settings"] = normalized
        if migration_complete and not migration.get("migrated", False):
            documents["xiling_persona_v1"] = {"migrated": True}
        if documents:
            storage.save_documents(documents)

    def get(self) -> Settings:
        """Load current non-secret configuration."""
        return Settings.model_validate(self.storage.document("settings", {}))

    def encrypted_keys(self) -> dict[str, str]:
        """Return ciphertext only for restoration by the desktop credential vault."""
        return self.storage.document("credentials", {})

    def save_automatic_capability(self, capability: Literal["tools", "skills"], enabled: bool) -> None:
        """Update the account's capability preference without touching other settings."""
        key = "auto_match_tools" if capability == "tools" else "auto_match_skills"
        self.storage.save_document("settings", {**self.get().model_dump(), key: enabled})

    def save_global(self, value: GlobalSettingsInput) -> Settings:
        """Update persona and input preferences without replacing connection records."""
        current = self.get()
        if value.persona is not None:
            for profile in current.personas:
                if profile.id == current.default_persona_id:
                    for key, item in value.persona.model_dump().items():
                        setattr(profile, key, item)
            current.persona = value.persona
        if value.discussion and value.discussion.connection_id:
            if not value.discussion.model.strip() or not any(item.id == value.discussion.connection_id for item in current.connections):
                raise ValueError('请选择有效的讨论调度连接和模型')
        settings = Settings.model_validate({**current.model_dump(), **value.model_dump(exclude={"persona"}, exclude_none=True)})
        self.storage.save_document("settings", settings.model_dump())
        return settings

    def save_personas(self, value: PersonaSettingsInput) -> Settings:
        """Save profiles atomically; deleted chat selections follow the default."""
        current = self.get()
        for profile in value.personas:
            if profile.connection_id and (not profile.model.strip() or not any(item.id == profile.connection_id for item in current.connections)):
                raise ValueError(f'请为「{profile.name}」选择有效的连接和模型，或改为跟随对话模型')
        default = next(item for item in value.personas if item.id == value.default_persona_id)
        profiles = sorted(value.personas, key=lambda item: item.id != "xiling")
        updated = Settings.model_validate({**current.model_dump(), **value.model_dump(), "personas": profiles, "persona": Persona(**default.model_dump()).model_dump()})
        self.storage.save_document("settings", updated.model_dump())
        return updated

    def save_connection(self, value: ConnectionSaveInput) -> Settings:
        """Save one profile and its optional encrypted key without changing activation."""
        settings = self.get()
        connection = value.connection
        profiles = [profile for profile in settings.connections if profile.id != connection.id]
        original_index = next((index for index, profile in enumerate(settings.connections) if profile.id == connection.id), len(profiles))
        profiles.insert(original_index, connection)
        updated = Settings.model_validate({**settings.model_dump(), "connections": profiles})
        documents = {"settings": updated.model_dump()}
        if value.encrypted_api_key is not None:
            existing = self.encrypted_keys()
            previous = existing.get(connection.id)
            if previous and previous != value.encrypted_api_key:
                backups = self.storage.document("credential_backups", {})
                backups[connection.id] = [*backups.get(connection.id, []), previous][-3:]
                documents["credential_backups"] = backups
            documents["credentials"] = {**existing, connection.id: value.encrypted_api_key}
        self.storage.save_documents(documents)
        return updated

    def activate(self, connection_id: str) -> Settings:
        """Change only the connection used for future tasks."""
        updated = Settings.model_validate({**self.get().model_dump(), "active_connection_id": connection_id})
        self.storage.save_document("settings", updated.model_dump())
        return updated

    def delete(self, connection_id: str) -> Settings:
        """Remove an inactive profile and its ciphertext atomically."""
        settings = self.get()
        if settings.active_connection_id == connection_id:
            raise ValueError("请先激活其他连接，再删除当前激活方案")
        if not any(profile.id == connection_id for profile in settings.connections):
            raise ValueError("连接方案不存在")
        updated = Settings.model_validate({**settings.model_dump(), "connections": [profile for profile in settings.connections if profile.id != connection_id]})
        for persona in updated.personas:
            if persona.connection_id == connection_id:
                persona.connection_id = persona.model = ""
        if updated.discussion.connection_id == connection_id:
            updated.discussion.connection_id = updated.discussion.model = ""
        keys = self.encrypted_keys()
        keys.pop(connection_id, None)
        self.storage.save_documents({"settings": updated.model_dump(), "credentials": keys}, removed_connection_id=connection_id)
        return updated
