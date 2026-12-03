"""File operations and narrowly scoped approvals for restricted chat turns."""

import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Awaitable, Callable, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from app.infrastructure.storage import Storage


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
    "description": "在受限工作区批量读取、写入、删除或移动 UTF-8 文本文件。相对路径以工作区为根，工作区外需用户审批。写入会创建文件或替换正文，移动不覆盖现有文件。",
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

    def __init__(self, storage: Storage, root: Path, approve: Callable[[list[dict], str], Awaitable[WorkspaceDecision]],
                 record: Callable[[str], None], *, remote: bool = False, skill_roots: tuple[Path, ...] = ()) -> None:
        self.storage, self.root, self.approve, self.record = storage, root, approve, record
        self.root_signature = signature(root)
        self.remote = remote
        self.skill_roots = skill_roots
        self.task_rules: list[dict] = []

    def grant(self, path: Path, operation: str, recursive: bool) -> dict:
        """Bind a grant to the operation, directory identity and client scope."""
        anchor = path if recursive else path.parent
        identity = signature(anchor)
        if not identity or identity[2] != stat.S_IFDIR:
            raise ValueError("目标目录已变化，请重新申请")
        return {"id": uuid4().hex, "path": str(path), "operation": operation,
                "recursive": recursive, "anchor": list(identity), "remote": self.remote}

    def matching_rule(self, path: Path, operation: str) -> dict | None:
        """Match only the granted operation against an unchanged real directory."""
        for rule in [*self.task_rules, *workspace_rules(self.storage)]:
            if bool(rule.get("remote")) != self.remote:
                continue
            allowed = Path(rule["path"])
            recursive = rule["recursive"]
            if rule["operation"] != operation or (not path.is_relative_to(allowed) if recursive else path != allowed):
                continue
            identity = signature(allowed if recursive else allowed.parent)
            if identity and list(identity) == rule["anchor"]:
                return rule
        return None

    async def export_file(self, source_path: str, destination_path: str) -> None:
        """Publish one staged file after an exact, write-only approval."""
        source = local_path(source_path, self.root)
        destination = local_path(destination_path)
        if not source.is_relative_to(self.root) or destination.is_relative_to(self.root):
            raise ValueError("请使用工作区内的暂存文件和工作区外的目标绝对路径")
        if any(destination.is_relative_to(root.resolve()) for root in self.skill_roots):
            raise ValueError("运行中的技能目录只读")
        if signature(self.root) != self.root_signature or local_path(str(self.root)) != self.root:
            raise ValueError("工作区已变化，请重新选择")
        parent_identity = signature(destination.parent)
        if not parent_identity or parent_identity[2] != stat.S_IFDIR:
            raise ValueError("目标的上级目录不存在")
        for path in (source, destination):
            if path == source or path.exists():
                info = path.stat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("只支持普通文件")
        original = signature(destination)
        previous = (destination.stat().st_size, destination.stat().st_mtime_ns) if original else None
        snapshots = [(destination, original, parent_identity)]
        limit = 32 * 1024 * 1024
        with source.open("rb") as handle:
            content = handle.read(limit + 1)
        if len(content) > limit:
            raise ValueError("单次外部文件写入最多 32 MiB")
        decision = await self.approve([{"path": str(destination), "operation": "write", "directory": str(destination.parent)}],
                                      "Python 请求将已暂存的文件写入工作区外")
        if decision.mode != "task" or decision.selected != [0] or decision.directories:
            raise PermissionError("未批准本次外部文件写入")
        if signature(self.root) != self.root_signature:
            raise ValueError("工作区已变化，请重新选择")
        self.revalidate(snapshots)
        if previous and (destination.stat().st_size, destination.stat().st_mtime_ns) != previous:
            raise ValueError("目标文件内容已变化，请重新申请")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".raven-export-", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(content)
            self.revalidate(snapshots)
            if original:
                if (destination.stat().st_size, destination.stat().st_mtime_ns) != previous:
                    raise ValueError("目标文件内容已变化，请重新申请")
                os.replace(temporary, destination)
            else:
                os.link(temporary, destination)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    async def execute(self, **arguments) -> str:
        """Request approval once per batch and execute only fully authorized items."""
        batch = FileBatch.model_validate(arguments)
        if local_path(str(self.root)) != self.root or signature(self.root) != self.root_signature:
            raise ValueError("工作区已变化，请重新选择")
        prepared = []
        pending: dict[tuple[Path, str], dict] = {}
        used = set()
        for item in batch.operations:
            path = local_path(item.path, self.root)
            destination = local_path(item.destination, self.root) if item.action == "move" else None
            if destination == path or (item.action == "move" and not item.destination):
                raise ValueError("移动需要不同的目标路径")
            targets = [(path, "delete" if destination else item.action)]
            if destination:
                targets.append((destination, "write"))
            snapshots = [(target, signature(target), signature(target.parent)) for target, _ in targets]
            if any(not parent or parent[2] != stat.S_IFDIR for _, _, parent in snapshots):
                raise ValueError("目标的上级目录不存在")
            for key in targets:
                target, operation = key
                if operation != "read" and any(target.is_relative_to(root.resolve()) for root in self.skill_roots):
                    raise ValueError("运行中的技能目录只读，不能通过聊天修改技能")
                if target.is_relative_to(self.root):
                    continue
                if rule := self.matching_rule(target, operation):
                    used.add(f"{rule['operation']} {rule['path']} · {rule['id']}")
                else:
                    pending.setdefault(key, {"path": str(target), "operation": operation, "directory": str(target.parent)})
            prepared.append((item, path, destination, targets, snapshots))
        for rule in sorted(used):
            self.record(f"使用已批准的工作区规则：{rule}")
        approved: set[tuple[Path, str]] = set()
        if pending:
            decision = await self.approve(list(pending.values()), "部分文件操作超出了本轮工作区")
            if local_path(str(self.root)) != self.root or signature(self.root) != self.root_signature:
                raise ValueError("工作区已变化，请重新选择")
            keys = list(pending)
            approved = {(keys[index][0], keys[index][1]) for index in decision.selected} if decision.mode != "deny" else set()
            if approved:
                # A changed target invalidates this approval before any grant is stored.
                for _, _, _, _, snapshots in prepared:
                    self.revalidate(snapshots)
                grants = [self.grant(keys[index][0].parent if index in decision.directories else keys[index][0],
                                     keys[index][1], index in decision.directories) for index in decision.selected]
                if decision.mode == "remember":
                    self.storage.save_document("workspace_approvals", {"rules": [*workspace_rules(self.storage), *grants]})
                else:
                    self.task_rules.extend(grants)
        results = []
        for item, path, destination, targets, snapshots in prepared:
            if any((target, operation) not in approved if (target, operation) in pending
                   else not target.is_relative_to(self.root) and not self.matching_rule(target, operation)
                   for target, operation in targets):
                results.append({"path": str(path), "error": "未获得该文件操作的授权"})
                continue
            try:
                self.revalidate(snapshots)
                results.append({"path": str(path), **self.apply(item, path, destination)})
            except (OSError, ValueError) as error:
                results.append({"path": str(path), "error": str(error)})
        return json.dumps({"results": results}, ensure_ascii=False)

    @staticmethod
    def revalidate(snapshots: list[tuple[Path, tuple | None, tuple | None]]) -> None:
        """Recheck target and parent identity immediately before a file operation."""
        for path, original, parent in snapshots:
            if local_path(str(path)) != path or signature(path) != original or signature(path.parent) != parent:
                raise ValueError("文件或目录已变化，请重新发起审批")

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
