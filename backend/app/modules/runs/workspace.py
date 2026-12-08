"""File operations and narrowly scoped approvals for restricted chat turns."""

import json
import os
import stat
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, Field

from app.infrastructure.storage import Storage
from app.modules.tools.file_scope import is_private_file, private_data_roots


class WorkspaceSelection(BaseModel):
    """Persist an absolute local directory or clear the boundary."""

    path: str = Field(default="", max_length=1024)


class WorkspaceDecision(BaseModel):
    """Approve selected targets and scopes for the pending operation."""

    mode: Literal["task", "remember", "deny"]
    selected: list[int] = Field(default_factory=list, max_length=32)
    directories: list[int] = Field(default_factory=list, max_length=32)


class FileOperation(BaseModel):
    """One text-file operation issued through the restricted file tool."""

    action: Literal["read", "write", "delete", "move"]
    path: str = Field(min_length=1, max_length=1024)
    destination: str = Field(default="", max_length=1024)
    text: str = Field(default="", max_length=100000)


class FileBatch(BaseModel):
    """Bounds model-supplied file batches and output sizes."""

    operations: list[FileOperation] = Field(min_length=1, max_length=16)


WORKSPACE_TOOL = "workspace_files"
WORKSPACE_SCHEMA = {"type": "function", "function": {
    "name": WORKSPACE_TOOL,
    "description": "在受限工作区批量读取、写入、删除或移动 UTF-8 文本文件。相对路径以选定工作区为根，工作区外只读。其他应用的私有数据不可访问。写入会创建文件或替换正文，移动不覆盖现有文件。",
    "parameters": FileBatch.model_json_schema(),
}}
# These registry entries perform no user-directed local file mutation or process launch.
WORKSPACE_SAFE_TOOLS = {"current_time", "web_search", "web_fetch"}
WORKSPACE_COMMAND_BLOCKED = "本轮未启用受限工作区的 Python 命令入口，外部命令未启动，也未发起审批。"


def local_path(raw: str, root: Path | None = None) -> Path:
    """Canonicalize a local path while rejecting links, junctions and device names."""
    path = Path(raw)
    if not path.is_absolute():
        if root is None or path.drive or path.root:
            raise ValueError("请选择本机绝对路径")
        path = root / path
    path = Path(os.path.abspath(path))
    if os.name == "nt" and (str(path).startswith("\\\\") or any(":" in part or part.endswith((".", " ")) or Path(part).is_reserved() for part in path.parts[1:])):
        raise ValueError("仅支持本机普通文件路径")
    for current in reversed([path, *path.parents]):
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("受限文件操作不支持链接或目录联接")
    return path.resolve()


def signature(path: Path) -> tuple[int, int, int] | None:
    """Record identity for approval revalidation and directory-scoped rules."""
    try:
        info = path.lstat()
        return (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode))
    except FileNotFoundError:
        return None


def workspace_rules(storage: Storage) -> list[dict]:
    """Read the signed-in account's persisted approvals."""
    return storage.document("workspace_approvals", {}).get("rules", [])


class WorkspaceFiles:
    """Broker file operations without running unbounded scripts against host files."""

    def __init__(self, root: Path, writable: tuple[Path, ...], *, created: Callable[[Path], None] | None = None) -> None:
        """Capture the workspace roots and the callback for newly created files."""
        self.root, self.writable, self.created = root, writable, created
        self.root_signature = signature(root)
        self.private_roots = private_data_roots()

    async def execute(self, **arguments) -> str:
        """Apply ordinary file operations and reject mutations outside the workspace roots."""
        batch = FileBatch.model_validate(arguments)
        if local_path(str(self.root)) != self.root or signature(self.root) != self.root_signature:
            raise ValueError("工作区已变化，请重新选择")
        results = []
        for item in batch.operations:
            try:
                path = local_path(item.path, self.root)
                destination = local_path(item.destination, self.root) if item.action == "move" else None
                if item.action == "move" and (not item.destination or destination == path):
                    raise ValueError("移动需要不同的目标路径")
                paths = (path, destination) if destination else (path,)
                for target in paths:
                    if all(is_private_file(target, root, self.private_roots) for root in self.writable):
                        raise ValueError("不能通过工作区工具访问应用私有数据")
                    if item.action != "read" and not any(target.is_relative_to(root) for root in self.writable):
                        raise ValueError(f"工作区外只读：{target}")
                snapshots = [(target, signature(target), signature(target.parent)) for target in paths]
                if any(not parent or parent[2] != stat.S_IFDIR for _, _, parent in snapshots):
                    raise ValueError("目标的上级目录不存在")
                self.revalidate(snapshots)
                result = self.apply(item, path, destination)
                if self.created and item.action == "write" and snapshots[0][1] is None:
                    self.created(path)
                results.append({"path": str(path), **result})
            except (OSError, ValueError) as error:
                results.append({"path": item.path, "error": str(error)})
        return json.dumps({"results": results}, ensure_ascii=False)

    @staticmethod
    def revalidate(snapshots: list[tuple[Path, tuple | None, tuple | None]]) -> None:
        """Recheck target and parent identity immediately before a file operation."""
        for path, original, parent in snapshots:
            if local_path(str(path)) != path or signature(path) != original or signature(path.parent) != parent:
                raise ValueError("文件或目录已变化，请重新执行")

    @staticmethod
    def apply(item: FileOperation, path: Path, destination: Path | None) -> dict:
        """Apply only explicit operations on ordinary files."""
        if path.exists():
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("仅支持普通文件，不支持目录和多重硬链接")
        if item.action == "read":
            with path.open("rb") as handle:
                content = handle.read(12001)
            return {"text": content[:12000].decode("utf-8", errors="replace"), "truncated": len(content) > 12000}
        if item.action == "write":
            with path.open("r+b" if path.exists() else "xb") as handle:
                handle.write(item.text.encode("utf-8"))
                handle.truncate()
        elif item.action == "delete":
            path.unlink()
        elif destination:
            # Link exclusively and then remove the source: never overwrite a destination.
            os.link(path, destination)
            try:
                path.unlink()
            except OSError:
                destination.unlink()
                raise
        return {"saved": True}
