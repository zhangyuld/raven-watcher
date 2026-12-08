"""Identify private application locations that chat tools may not broker."""

import os
from pathlib import Path
from tempfile import gettempdir


def workspace_roots(selected: Path, installation: Path | None, account: Path) -> tuple[Path, ...]:
    """Resolve the selected directory, installation and current account's working files."""
    return tuple(dict.fromkeys(path.resolve() for path in (selected, installation, account) if path is not None))


def private_data_roots() -> tuple[Path, ...]:
    """Resolve known private stores independently of the selected workspace."""
    home = Path.home()
    roots = [home / ".codex", home / ".ssh", home / ".aws"]
    if codex_home := os.environ.get("CODEX_HOME"):
        roots.append(Path(codex_home))
    return tuple(path.resolve() for path in roots if path.is_absolute())


def is_private_file(path: Path, workspace: Path, private_roots: tuple[Path, ...]) -> bool:
    """Reject private stores regardless of broad grants and external AppData access."""
    if any(path.is_relative_to(root) for root in private_roots):
        return True
    if path.is_relative_to(Path(gettempdir()).resolve()):
        return False
    app_data = [Path(value).resolve() for name in ("APPDATA", "LOCALAPPDATA") if (value := os.environ.get(name))]
    if os.name == "nt":
        app_data.append((Path.home() / "AppData").resolve())
    return any(path.is_relative_to(root) and not (
        workspace != root and workspace.is_relative_to(root) and path.is_relative_to(workspace)
    ) for root in app_data)
