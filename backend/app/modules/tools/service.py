"""Versioned Python tools; generated candidates require explicit activation."""

from __future__ import annotations

import ast
import asyncio
from contextvars import ContextVar
from contextlib import AsyncExitStack, ExitStack
from collections.abc import Callable
import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone
import os
import signal
import sys
import sysconfig
from tempfile import TemporaryDirectory
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from app.contracts import ToolDraftInput, WorkflowDraft, WebSettings
from app.modules.skills.service import LOAD_SKILL
from app.modules.web.service import WebService
from app.modules.tools.workflows import execute_workflow
from app.modules.tools.bundled import BundledTools
from app.modules.tools.file_scope import private_data_roots, workspace_roots
from app.modules.tools.command_approval import (
    CommandConfirmation, CommandRequest, CommandResult, FileExport, command_approval_channel, script_review_reason,
)


REQUEST_TOOL_ACTIVATION = "request_tool_activation"
RESERVED = {"current_time", "save_tool_candidate", "web_search", "web_fetch", "create_tool_workflow", "attachment_read", LOAD_SKILL, REQUEST_TOOL_ACTIVATION}
remote_tool_request = ContextVar("remote_tool_request", default=False)
tool_read_workspace: ContextVar[Path | None] = ContextVar("tool_read_workspace", default=None)
tool_command_scope: ContextVar[tuple[CommandConfirmation, CommandResult] | None] = ContextVar("tool_command_scope", default=None)
tool_output_created: ContextVar[Callable[[Path], None] | None] = ContextVar("tool_output_created", default=None)


class ToolRegistry:
    """Register trusted tools and terminate their dedicated process on cancellation."""

    def __init__(self, root: Path, runner: Path, python: str, *, project_writable: bool = False,
                 local_admin: bool = True, source_resources: Path | None = None) -> None:
        """Prepare user-owned tool storage and its separate Python runtime."""
        self.root, self.runner, self.python = root, runner, python
        self.source_resources = source_resources or runner.parent.parent
        self.shared = self.source_resources / "tools" / "generated"
        self.project_writable = project_writable
        self.local_admin = local_admin
        self.shared_activation = root / "generated-enabled.json"
        self.web = WebService(WebSettings())
        root.mkdir(parents=True, exist_ok=True)
        self.bundled = BundledTools(runner.parent, root)
        self.workspace = root.parent / "workspaces"
        self.workspace.mkdir(exist_ok=True)
        self.installation = self.source_resources.parent if self.source_resources.name == "resources" else None
        self.temporary_scripts = self.workspace.resolve() / ".raven-tmp"
        self.active_scripts: set[Path] = set()

    def writable_roots(self, selected: Path) -> tuple[Path, ...]:
        """Return the working directories granted to the current account and task."""
        return workspace_roots(selected, self.installation, self.workspace)

    def cleanup_temporary_scripts(self) -> None:
        """Recover abandoned, host-created scripts without touching active tasks."""
        import re
        import stat
        if self.temporary_scripts.resolve() != self.temporary_scripts or not self.temporary_scripts.is_dir():
            return
        for folder in self.temporary_scripts.glob("raven-script-*"):
            if folder in self.active_scripts or not re.fullmatch(r"raven-script-[a-z0-9_]{8}", folder.name):
                continue
            try:
                if folder.resolve() != folder or not stat.S_ISDIR(folder.lstat().st_mode):
                    continue
                script = folder / "task.py"
                script.unlink(missing_ok=True)
                folder.rmdir()
            except OSError:
                continue

    @property
    def privileged(self) -> bool:
        """Restrict unrestricted scripts to the host's local administrator."""
        return self.local_admin and not remote_tool_request.get()

    def protected_skill_roots(self) -> tuple[Path, ...]:
        """Protect active skills and the separately staged runtime from tool writes."""
        runtime = self.runner.parent.parent
        roots = {runtime / "skills", self.source_resources / "skills", self.root.parent / "skills"}
        if runtime != self.source_resources:
            roots.add(runtime)
        if registry := os.environ.get("RAVEN_ACCOUNT_REGISTRY"):
            home = Path(registry).parent
            roots.add(home / "skills")
            roots.update(path / "skills" for path in (home / "accounts").glob("*"))
        return tuple(sorted({root.resolve() for root in roots}))

    @property
    def write_root(self) -> Path:
        """Remote sessions save generated tools to account storage."""
        return self.shared if self.project_writable and self.privileged else self.root

    @staticmethod
    def can_share(entry: dict) -> bool:
        """Only declarative workflows composed of bounded capabilities may be shared."""
        if entry.get("kind") != "workflow":
            return False
        try:
            WorkflowDraft.model_validate(entry.get("workflow"))
        except ValidationError:
            return False
        return True

    def list(self) -> list[dict]:
        """List saved tool versions without exposing source through model schemas."""
        entries = [{"name": "current_time", "description": "获取当前 UTC 时间", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}, "enabled": True, "version": "1", "builtin": True}, {"name": "save_tool_candidate", "description": "把可复用的 Python 工具保存为禁用候选。脚本必须定义 main(params)，返回 JSON 可序列化结果；只使用标准库。先检索已有工具，避免重复生成。", "parameters": ToolDraftInput.model_json_schema(), "enabled": True, "version": "1", "builtin": True}]
        entries.extend([
            {"name": "web_search", "description": "通用联网搜索。天气、新闻、信息查询共用此能力，无需按话题生成工具。返回来源 URL、摘要和检索时间；实时事实必须查询，失败需调整查询或说明实际配置问题。", "parameters": {"type": "object", "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 2000}, "max_results": {"type": "integer", "minimum": 1, "maximum": 10}, "engine": {"type": "string", "enum": ["auto", "ddgs", "baidu", "bing"], "description": "可指定其他引擎重试"}}, "required": ["query"], "additionalProperties": False}, "enabled": True, "version": "1", "builtin": True},
            {"name": "web_fetch", "description": "读取公开网页正文、文本或 JSON；核验搜索结果或读取用户提供的 URL。只读，不执行页面脚本。", "parameters": {"type": "object", "properties": {"url": {"type": "string", "minLength": 1, "maxLength": 4000}}, "required": ["url"], "additionalProperties": False}, "enabled": True, "version": "1", "builtin": True},
            {"name": "create_tool_workflow", "description": "仅当现有通用能力不足以方便复用多步骤任务时，生成受控流程并真实试运行，成功后自动保存、启用，当前轮立即可调用。步骤仅允许 current_time/web_search/web_fetch；参数引用使用 {\"$ref\":\"params.query\"} 或 {\"$ref\":\"steps.0.results.0.url\"}。不为每种查询单独造工具，不执行任意代码。", "parameters": WorkflowDraft.model_json_schema(), "enabled": True, "version": "1", "builtin": True},
        ])
        entries.extend(item for item in self.bundled.list() if self.local_admin or item["name"] != "run_python")
        for entry, base in self.generated_tools().values():
            shared = base == self.shared and not self.project_writable
            controls = {"access_editable": self.write_root == self.shared, "shareable": self.can_share(entry)} if base == self.shared else {}
            entries.append({**entry, **controls, "builtin": shared, "configurable": shared})
        return entries

    def shared_tool_state(self) -> dict[str, bool]:
        """Load account-local overrides for shipped generated tools."""
        try:
            state = json.loads(self.shared_activation.read_text(encoding="utf-8"))
            return state if isinstance(state, dict) else {}
        except (OSError, ValueError):
            return {}

    def generated_tools(self) -> dict[str, tuple[dict, Path]]:
        """Resolve manifests and their source directories in account-specific precedence."""
        overrides = {} if self.project_writable else self.shared_tool_state()
        reserved = RESERVED | {entry["name"] for entry in self.bundled.entries}
        found = {}
        bases = (self.root, self.shared) if self.project_writable else (self.shared, self.root)
        for base in bases:
            for path in sorted(base.glob("*/manifest.json")):
                try:
                    entry = json.loads(path.read_text(encoding="utf-8"))
                    if entry["name"] != path.parent.name or entry["name"] in reserved:
                        continue
                    if base == self.shared:
                        entry["access"] = "all" if entry.get("access") == "all" and self.can_share(entry) else "admin"
                        if not self.privileged and (entry["access"] != "all" or not entry["enabled"]):
                            continue
                    elif not self.local_admin and not self.can_share(entry):
                        continue
                    if base == self.shared and not self.project_writable:
                        if entry["enabled"] is not True:
                            continue
                        entry["enabled"] = overrides.get(entry["name"], True) is True
                    if entry["enabled"] and entry.get("approved_source") and entry.get("kind") != "workflow":
                        _, digest = self._review_python_source(entry, base)
                        entry["enabled"] = digest == entry["approved_source"]
                    found[entry["name"]] = entry, base
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        return found

    def schemas(self) -> list[dict]:
        """Build tool-call schemas for enabled tools only."""
        return [{"type": "function", "function": {"name": item["name"], "description": item["description"], "parameters": item["parameters"]}} for item in self.list() if item["enabled"]]

    @staticmethod
    def _review_python_source(entry: dict, base: Path) -> tuple[Path, str]:
        """Read the content identity of an ordinary, versioned tool source."""
        name, version = entry["name"], entry["version"]
        folder = base.resolve() / name
        path = folder / f"{version}.py"
        if path.parent != folder or path.resolve(strict=True) != path or not path.is_file() or path.stat().st_size > 262144:
            raise ValueError("工具源码不可审核")
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def review_tool_candidate(self, candidate: dict) -> dict:
        """Pin the source shown on an activation card when the candidate has Python code."""
        resolved = self.generated_tools().get(candidate["name"])
        if resolved is None or resolved[0].get("kind") == "workflow":
            return candidate
        path, digest = self._review_python_source(*resolved)
        return {**candidate, "source_path": str(path), "source_digest": digest}

    def save_candidate(self, draft: ToolDraftInput) -> dict:
        """Validate Python syntax and schema, then store an immutable candidate version."""
        if draft.name in RESERVED or any(item["name"] == draft.name and (item["builtin"] or item.get("kind") == "workflow") for item in self.list()):
            raise ValueError("不能覆盖内置工具")
        tree = ast.parse(draft.code)
        if not any(isinstance(node, ast.FunctionDef) and node.name == "main" and len(node.args.args) == 1 for node in tree.body):
            raise ValueError("工具需定义同步 main(params) 函数")
        Draft202012Validator.check_schema(draft.parameters)
        if draft.parameters.get("type") != "object":
            raise ValueError("参数 Schema 顶层需为 object")
        version = hashlib.sha256((draft.code + json.dumps(draft.parameters, sort_keys=True)).encode()).hexdigest()[:12]
        directory = self.write_root / draft.name
        directory.mkdir(parents=True, exist_ok=True)
        source = directory / f"{version}.py"
        source.write_text(draft.code, encoding="utf-8")
        manifest = {"name": draft.name, "description": draft.description, "version": version, "parameters": draft.parameters, "enabled": False}
        if self.write_root == self.shared:
            manifest["access"] = "admin"
        self._write_manifest(directory, manifest)
        return {"name": draft.name, "version": version, "status": "candidate", "message": "已校验语法与参数结构；尚未执行测试，需人工审查后启用"}

    def _write_manifest(self, directory: Path, value: dict) -> None:
        """Atomically replace tool activation metadata."""
        temporary = directory / "manifest.tmp"
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(directory / "manifest.json")

    def set_enabled(self, name: str, enabled: bool, *, source_digest: str | None = None) -> None:
        """Activate a saved candidate after explicit user review."""
        if any(item["name"] == name for item in self.bundled.entries):
            if name == "run_python" and not self.privileged:
                raise ValueError("仅主机本地管理员可启用 Python 脚本执行工具")
            self.bundled.set_enabled(name, enabled)
            return
        entries = self.generated_tools()
        if name not in entries:
            raise ValueError("工具不存在或为内置工具")
        entry, base = entries[name]
        if base == self.shared and not self.project_writable:
            state = {**self.shared_tool_state(), name: enabled}
            temporary = self.shared_activation.with_suffix(".tmp")
            temporary.write_text(json.dumps(state), encoding="utf-8")
            temporary.replace(self.shared_activation)
            return
        if enabled and entry.get("kind") != "workflow":
            _, actual = self._review_python_source(entry, base)
            if source_digest is not None and source_digest != actual:
                raise ValueError("工具源码已变化，请重新审核")
            entry["approved_source"] = actual
        entry["enabled"] = enabled
        self._write_manifest(base / name, entry)

    def set_access(self, name: str, access: str) -> None:
        """Persist access in the project manifest so it travels with the tool."""
        resolved = self.generated_tools().get(name)
        if self.write_root != self.shared or not resolved or resolved[1] != self.shared:
            raise PermissionError("仅主机本地开发管理员可调整此工具的使用权限")
        entry, base = resolved
        if access == "all" and not self.can_share(entry):
            raise ValueError("此工具需要执行本机脚本，仅允许主机本地管理员使用")
        entry["access"] = access
        self._write_manifest(base / name, entry)

    async def execute(self, name: str, arguments: dict, web: WebService | None = None, *,
                      confirm_command: CommandConfirmation | None = None, command_workspace: Path | None = None,
                      skill_directory: Path | None = None,
                      export_file: FileExport | None = None, command_result: CommandResult | None = None) -> str:
        """Validate arguments and run an enabled trusted tool with a deadline."""
        item = next((entry for entry in self.list() if entry["name"] == name and entry["enabled"]), None)
        if not item:
            raise ValueError("工具未启用或不存在")
        Draft202012Validator(item["parameters"]).validate(arguments)
        web = web or self.web
        if name == "web_search":
            return json.dumps(await web.search(**arguments), ensure_ascii=False)
        if name == "web_fetch":
            return json.dumps(await web.fetch(**arguments), ensure_ascii=False)
        if name == "create_tool_workflow":
            return json.dumps(await self.save_workflow(WorkflowDraft.model_validate(arguments), web), ensure_ascii=False)
        if name == "current_time":
            return json.dumps({"utc": datetime.now(timezone.utc).isoformat()})
        if name == "save_tool_candidate":
            return json.dumps(self.save_candidate(ToolDraftInput.model_validate(arguments)), ensure_ascii=False)
        if item.get("kind") == "workflow":
            return json.dumps(await execute_workflow(WorkflowDraft.model_validate(item["workflow"]), arguments, lambda tool, params: self.execute(tool, params, web)), ensure_ascii=False)
        bundled = item.get("kind") == "bundled"
        directory = self.workspace
        if bundled:
            dependencies = Path(sysconfig.get_paths()["purelib"])
            command = [str(self.runner.parent / "bundled_runner.py"), item["script"], str(dependencies)]
        else:
            _, base = self.generated_tools()[name]
            source, digest = self._review_python_source(item, base)
            if item.get("approved_source") and item["approved_source"] != digest:
                raise ValueError("工具源码已变化，请重新审核")
            # Shipped sources can be read from an installation without write access.
            directory = self.workspace if base == self.shared else source.parent
            command = [str(self.runner), str(source)]
            if item.get("approved_source"):
                command.append(item["approved_source"])
        payload = json.dumps(arguments, ensure_ascii=False, allow_nan=False).encode()
        if len(payload) > 262144:
            raise ValueError("工具输入超过 256KB")
        environment = {key: value for key, value in os.environ.items() if not key.startswith(("AGENT_", "XLA_", "RAVEN_"))}
        environment["RAVEN_WORKSPACE"] = str(self.workspace.resolve())
        environment["RAVEN_PROTECTED_SKILL_ROOTS"] = json.dumps([str(root) for root in self.protected_skill_roots()])
        read_workspace = command_workspace or tool_read_workspace.get()
        created = tool_output_created.get()
        candidates: set[Path] = set()
        writable = self.writable_roots(read_workspace) if read_workspace is not None else ()

        def prepare_output(value: str) -> None:
            """Accept only new ordinary paths inside this task's writable roots."""
            if created is None or len(candidates) >= 256:
                return
            from app.modules.runs.workspace import local_path
            path = local_path(value)
            if (not path.is_relative_to(self.temporary_scripts) and not path.exists()
                    and any(path.is_relative_to(root) for root in writable)):
                candidates.add(path)

        def record_outputs() -> None:
            """Associate files that exist after execution with this conversation."""
            if created is not None:
                for path in candidates:
                    created(path)

        if read_workspace is not None:
            environment.pop("RAVEN_PROTECTED_SKILL_ROOTS", None)
            environment["RAVEN_WRITE_ROOTS"] = json.dumps([str(root) for root in writable])
            environment["RAVEN_PRIVATE_DATA_ROOTS"] = json.dumps([str(root) for root in private_data_roots()])
            environment["RAVEN_WORKSPACE"] = str(read_workspace)
            if not bundled:
                directory = read_workspace
        if skill_directory is not None:
            environment["RAVEN_SKILL_SCRIPT_DIRECTORY"] = str(skill_directory)
        if not bundled and (scope := tool_command_scope.get()) is not None:
            async with AsyncExitStack() as broker:
                command_env = await broker.enter_async_context(command_approval_channel(
                    scope[0], "运行工作区工具", command_result=scope[1], prepare_output=prepare_output,
                ))
                try:
                    return await self._execute_process(command, payload, directory, {**environment, **command_env}, name, bundled, 60, broker)
                finally:
                    record_outputs()
        if name == "run_python" and "source" in arguments and not (confirm_command and self.local_admin):
            raise ValueError("一次性脚本需要在支持工作区命令的任务中运行")
        if name == "run_python" and confirm_command and self.local_admin:
            if command_workspace is not None:
                directory = command_workspace
                environment["RAVEN_WORKSPACE"] = str(directory)
                environment["RAVEN_COMMAND_WORKSPACE"] = str(directory)
            purpose = arguments.get("purpose", "").strip() or "运行 Python 脚本所请求的外部命令"
            with ExitStack() as script_lifetime:
                temporary_script = None
                if "source" in arguments:
                    self.temporary_scripts.mkdir(exist_ok=True)
                    if self.temporary_scripts.resolve() != self.temporary_scripts:
                        raise ValueError("临时脚本目录无效")
                    temp = Path(script_lifetime.enter_context(TemporaryDirectory(prefix="raven-script-", dir=self.temporary_scripts)))
                    self.active_scripts.add(temp)
                    script_lifetime.callback(self.active_scripts.discard, temp)
                    temporary_script = temp.resolve() / "task.py"
                    temporary_script.write_text(arguments["source"], encoding="utf-8")
                    arguments = {key: value for key, value in arguments.items() if key != "source"}
                    arguments["path"] = str(temporary_script)
                    payload = json.dumps(arguments, ensure_ascii=False, allow_nan=False).encode()
                script = (directory / Path(arguments["path"]).expanduser()).resolve()
                identity = None
                if tool_command_scope.get() is None and script.is_file():
                    source = script.read_bytes()
                    reason = script_review_reason(source) or arguments.get("review_reason", "").strip()
                    if reason:
                        approval_request = CommandRequest(script=str(script), executable=str(Path(self.python).resolve()),
                                                          arguments=[str(script), *arguments.get("args", [])], cwd=str(directory.resolve()))
                        identity = await confirm_command(approval_request, f"{purpose}。{reason}", temporary_script is not None)
                        if not identity or script.read_bytes() != source:
                            raise ValueError("敏感脚本未获批准，或审批期间脚本内容已变化")
                async with AsyncExitStack() as approval:
                    approval_env = await approval.enter_async_context(command_approval_channel(
                        confirm_command, purpose, export_file, command_result, temporary_script, prepare_output,
                    ))
                    try:
                        result = await self._execute_process(command, payload, directory, {**environment, **approval_env}, name, bundled, 1805, approval)
                    finally:
                        record_outputs()
                    if identity and command_result:
                        code = json.loads(result).get("exit_code")
                        if type(code) is int:
                            command_result(identity, code)
                    return result
        output = arguments.get("out_path")
        if name in {"write_text", "write_document", "write_spreadsheet"}:
            output = arguments.get("path")
        expected = None
        if created is not None and read_workspace is not None and isinstance(output, str) and output:
            from app.modules.runs.workspace import local_path
            candidate = local_path(output, read_workspace)
            if not candidate.exists() and any(candidate.is_relative_to(root) for root in writable):
                expected = candidate
        result = await self._execute_process(command, payload, directory, environment, name, bundled, 60 if bundled else 30)
        if created is not None and expected is not None:
            decoded = json.loads(result)
            reported = decoded.get("out_path") or decoded.get("path")
            if decoded.get("artifacts") and isinstance(reported, str) and Path(reported).resolve() == expected:
                created(expected)
        return result

    async def _execute_process(self, command: list[str], payload: bytes, directory: Path, environment: dict[str, str],
                               name: str, bundled: bool, timeout: int, approval: AsyncExitStack | None = None) -> str:
        """Drain and cancel one bounded tool process, including its approval wait."""
        process = await asyncio.create_subprocess_exec(self.python, "-I", "-S", *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, cwd=directory, env=environment, creationflags=0x08000200 if os.name == "nt" else 0, start_new_session=os.name != "nt")
        try:
            output = await asyncio.wait_for(self._exchange(process, payload), timeout=timeout)
            if bundled:
                try:
                    result = json.loads(output)
                except ValueError as error:
                    raise ValueError("工具未返回合法 JSON") from error
                if not isinstance(result, dict):
                    raise ValueError("工具需返回 JSON 对象")
                if result.get("error") or result.get("ok") is False:
                    raise ValueError(str(result.get("error") or "工具执行失败")[:1200])
                if process.returncode != 0:
                    raise ValueError("工具进程异常退出")
                result = await asyncio.to_thread(self.bundled.capture_artifact, name, result)
                return json.dumps(result, ensure_ascii=False, allow_nan=False)
            if process.returncode != 0:
                raise ValueError("工具执行失败，请检查脚本")
            if len(output) > 64000:
                raise ValueError("工具输出超过 64KB")
            return output.decode("utf-8")
        except asyncio.TimeoutError as error:
            raise ValueError("工具执行超时，已终止当前任务") from error
        finally:
            if approval is not None:
                await approval.aclose()
            if process.returncode is None:
                if os.name == "nt":
                    killer = await asyncio.create_subprocess_exec(str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/taskkill.exe"), "/PID", str(process.pid), "/T", "/F", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, creationflags=0x08000000)
                    await killer.wait()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                if process.returncode is None:
                    process.kill()
                await process.wait()

    async def _exchange(self, process: asyncio.subprocess.Process, payload: bytes) -> bytes:
        """Bound both output pipes while retaining cancellation and process-tree cleanup."""
        async def read(stream: asyncio.StreamReader, limit: int) -> bytes:
            """Drain one pipe and reject excessive output immediately."""
            output = bytearray()
            while chunk := await stream.read(8192):
                output.extend(chunk)
                if len(output) > limit:
                    raise ValueError("工具输出过大，请分页或缩小查询范围")
            return bytes(output)

        async def write() -> None:
            """Write stdin concurrently to avoid deadlock on large parameters."""
            try:
                process.stdin.write(payload)
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                process.stdin.close()

        tasks = [asyncio.create_task(read(process.stdout, 64000)), asyncio.create_task(read(process.stderr, 16000)), asyncio.create_task(write()), asyncio.create_task(process.wait())]
        try:
            values = await asyncio.gather(*tasks)
            return values[0]
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def save_workflow(self, draft: WorkflowDraft, web: WebService) -> dict:
        """Deduplicate by definition, trial-run then atomically register a reusable workflow."""
        if draft.name in RESERVED:
            raise ValueError("不能覆盖内置工具")
        definition = draft.model_dump(exclude={"test_arguments", "name", "description"})
        version = hashlib.sha256(json.dumps(definition, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
        for item in self.list():
            if item.get("kind") == "workflow" and item["version"] == version:
                if not item["enabled"]:
                    raise ValueError("相同流程已被用户停用，不允许自动重新启用")
                return {"name": item["name"], "version": version, "status": "reused", "message": "已复用现有流程，可立即调用"}
            if item["name"] == draft.name:
                raise ValueError("名称已存在，请复用已有工具或使用新名称")
        await execute_workflow(draft, draft.test_arguments, lambda tool, params: self.execute(tool, params, web))
        directory = self.write_root / draft.name
        directory.mkdir(parents=True, exist_ok=True)
        # Store placeholders only; trial arguments and fetched page content are not persisted.
        workflow = draft.model_dump(exclude={"test_arguments"})
        workflow["test_arguments"] = {}
        manifest = {"name": draft.name, "description": draft.description, "parameters": draft.parameters, "version": version, "enabled": True, "kind": "workflow", "workflow": workflow, "validation": {"status": "passed", "tested_at": datetime.now(timezone.utc).isoformat(), "steps": len(draft.steps)}}
        if self.write_root == self.shared:
            manifest["access"] = "admin"
        self._write_manifest(directory, manifest)
        return {"name": draft.name, "version": version, "status": "ready", "validation": manifest["validation"], "message": "试运行通过，已保存并启用，当前轮可立即调用"}
