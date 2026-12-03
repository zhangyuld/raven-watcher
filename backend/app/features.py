"""Build-time capability switches shared with the Vue renderer."""
import json
from pathlib import Path

MULTI_PERSONA_DISCUSSION_ENABLED: bool = json.loads(Path(__file__).with_name('features.json').read_text(encoding='utf-8')).get('multi_persona_discussion', False) is True


def conversation_personas(conversation: dict | None, available: set[str], default: str) -> list[str]:
    """Resolve legacy membership without altering saved historical participants."""
    conversation = conversation or {}
    identities = conversation.get('persona_ids') or [conversation.get('persona_id') or default]
    identities = [identity for identity in identities if identity in available] or [default]
    return identities if MULTI_PERSONA_DISCUSSION_ENABLED else identities[:1]
