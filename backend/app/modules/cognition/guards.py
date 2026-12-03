"""Stable manual-priority keys independent of extraction wording and record IDs."""

import hashlib
import json
import unicodedata


def normalized(value: str) -> str:
    """Normalize presentation differences without guessing semantic equivalence."""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def guard_keys(kind: str, value: dict, exact: bool = False) -> list[str]:
    """Preserve manual edits/deletions across re-extraction, including entity aliases."""
    if kind == "memory":
        parts = [[*([value['persona_id']] if value.get('persona_id') else []), value["category"], value["key"], *([value["content"]] if exact else [])]]
    elif kind == "entity":
        parts = [[name] for name in [value["name"], *value.get("aliases", [])]]
    else:
        parts = [[value["subject_id"], value["predicate"], value["object_id"]]]
    return [hashlib.sha256(json.dumps([kind, *[normalized(item) for item in part]], ensure_ascii=False).encode()).hexdigest() for part in parts]
