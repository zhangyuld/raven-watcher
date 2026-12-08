"""Discover and selectively load local SKILL.md instructions."""

from __future__ import annotations

from pathlib import Path
import json
import yaml
from app.infrastructure.storage import Storage

LOAD_SKILL = "load_skill"
SKILL_BUDGET = 24000
SKILL_CATALOG_BUDGET = 12000
MAX_AUTOMATIC_SKILLS = 2
SKILL_RESOURCE_PREFIX = "skill://"

class SkillRegistry:
    """Read-only resource discovery with database-backed activation flags."""

    def __init__(self, roots: list[Path], storage: Storage) -> None:
        """Set bundled and user-owned skill roots."""
        self.roots, self.storage = roots, storage

    def discover(self) -> dict[str, dict]:
        """Read bounded skill files and ignore malformed metadata."""
        found: dict[str, dict] = {}
        flags = self.storage.document("skills", {})
        for root in self.roots:
            if not root.exists():
                continue
            for path in sorted(root.glob("*/SKILL.md")):
                if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()) or path.stat().st_size > 64000:
                    continue
                try:
                    text = path.read_text(encoding="utf-8-sig")
                    parts = text.split("---", 2) if text.startswith("---") else []
                    metadata = yaml.safe_load(parts[1]) if len(parts) == 3 else {}
                    if not isinstance(metadata, dict):
                        continue
                    skill_id = path.parent.name
                    found[skill_id] = {"id": skill_id, "name": str(metadata.get("name", skill_id)), "description": str(metadata.get("description", "")), "enabled": flags.get(skill_id, True), "body": parts[2].strip() if parts else text, "directory": path.parent.resolve()}
                except (OSError, UnicodeError, yaml.YAMLError):
                    continue
        return found

    def list(self) -> list[dict]:
        """Return metadata without injecting all skill bodies into context."""
        return [{key: value for key, value in item.items() if key not in {"body", "directory"}} for item in self.discover().values()]

    def selection_catalog(self) -> list[dict[str, str]]:
        """Expose only bounded metadata for skills the model may load this turn."""
        catalog: list[dict[str, str]] = []
        remaining = SKILL_CATALOG_BUDGET - 2
        for item in self.discover().values():
            if not item["enabled"] or len(self._format(item)) > SKILL_BUDGET:
                continue
            entry = {"id": item["id"], "name": item["name"][:100], "description": item["description"][:400]}
            size = len(json.dumps(entry, ensure_ascii=False)) + 2
            if size <= remaining:
                catalog.append(entry)
                remaining -= size
        return catalog

    @staticmethod
    def _format(item: dict) -> str:
        """Use the same instruction format for manual and automatic loading."""
        return (f"### {item['name']}\n"
                f"使用 run_python 执行本技能的配套脚本时，path 填写 {SKILL_RESOURCE_PREFIX}{item['id']}/<技能内相对路径>。"
                "工作区或仓库路径按脚本要求通过 args 传入。\n"
                f"{item['body']}")

    def load(self, ids: list[str], *, directories: dict[str, Path] | None = None, skip_unavailable: bool = False) -> str:
        """Load only explicitly selected enabled skills within a context budget."""
        entries = self.discover()
        bodies: list[str] = []
        selected: dict[str, Path] = {}
        for skill_id in dict.fromkeys(ids):
            item = entries.get(skill_id)
            if not item or not item["enabled"]:
                if skip_unavailable:
                    continue
                raise ValueError(f"技能不可用：{skill_id}")
            bodies.append(self._format(item))
            selected[skill_id] = item["directory"]
        result = "\n\n".join(bodies)
        if len(result) > SKILL_BUDGET:
            raise ValueError("选中的技能内容过长，请减少技能数量")
        if directories is not None:
            directories.update(selected)
        return result


def resolve_skill_script(reference: str, directories: dict[str, Path]) -> Path:
    """Resolve a Python script inside the copy of the skill loaded for this run."""
    skill_id, _, relative = reference.removeprefix(SKILL_RESOURCE_PREFIX).partition("/")
    directory = directories.get(skill_id)
    if directory is None:
        raise ValueError(f"本轮未加载技能：{skill_id}")
    parts = relative.split("/")
    if (not all(part and not part.endswith((".", " ")) and not any(char in part for char in '\\:\x00<>"|?*')
                for part in parts) or Path(parts[-1]).suffix.lower() != ".py"):
        raise ValueError("技能脚本需要使用技能内的相对 Python 文件路径")
    target = directory.joinpath(*parts)
    try:
        resolved = target.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError(f"无法读取技能脚本：{reference}") from error
    if resolved != target or not resolved.is_relative_to(directory) or not resolved.is_file():
        raise ValueError(f"技能脚本路径无效：{reference}")
    return resolved
