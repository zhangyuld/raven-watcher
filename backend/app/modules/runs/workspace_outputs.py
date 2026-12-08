"""Track files actually created by a conversation's workspace tools."""

import hashlib
import json
import stat
from pathlib import Path

from app.infrastructure.storage import Storage
from app.modules.runs.workspace import local_path
from app.modules.tools.file_scope import private_data_roots


def file_identity(path: Path) -> list[int] | None:
    """Capture a regular single-link file's identity and modification state."""
    try:
        if local_path(str(path)) != path:
            return None
        info = path.lstat()
    except (OSError, ValueError):
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return None
    return [info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size]


def record_workspace_file(storage: Storage, conversation_id: str, path: Path) -> None:
    """Associate a verified newly created file with its conversation."""
    if (identity := file_identity(path)) is not None:
        key = f"workspace_outputs:{conversation_id}"
        files = storage.document(key, {})
        files[str(path)] = identity
        storage.save_document(key, files)


def workspace_files_for_cleanup(storage: Storage, conversation_id: str,
                                roots: tuple[Path, ...]) -> tuple[str, dict[Path, list[int]]]:
    """Prepare exactly the in-scope files that still match the original output."""
    private = private_data_roots()
    files: dict[Path, list[int]] = {}
    for value, identity in sorted(storage.document(f"workspace_outputs:{conversation_id}", {}).items()):
        path = Path(value)
        if any(path.is_relative_to(root) for root in roots) and not any(path.is_relative_to(root) for root in private):
            if identity == file_identity(path):
                files[path] = identity
    digest = hashlib.sha256(json.dumps([(str(path), identity) for path, identity in files.items()]).encode()).hexdigest()
    return digest, files
