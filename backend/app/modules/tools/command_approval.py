"""One-use approval requests from a single managed Python tool process."""

import asyncio
import ast
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import partial
import hmac
import json
import os
from pathlib import Path
import re
from secrets import token_hex

from pydantic import BaseModel, ConfigDict, Field


class CommandRequest(BaseModel):
    """The exact process request displayed to the local administrator."""

    model_config = ConfigDict(extra="forbid")
    script: str = Field(min_length=1, max_length=4000)
    executable: str = Field(min_length=1, max_length=4000)
    arguments: list[str] = Field(max_length=256)
    cwd: str = Field(min_length=1, max_length=4000)
    standard_environment: bool = False
    directory_overrides: dict[str, str] = Field(default_factory=dict, max_length=12)


def command_display(command: CommandRequest, purpose: str) -> dict:
    """Remove recognizable credential arguments before publishing command metadata."""
    secret_option = re.compile(r"(?i)^--?(?:password|passwd|token|access-token|api[-_]?key|client[-_]?secret|authorization|proxy-authorization)$")
    secret_assignment = re.compile(r"(?i)(\b[\w-]*(?:token|password|passwd|api[-_]?key|secret)[\w-]*\s*[=:]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s;,]+)")
    auth_header = re.compile(r"(?i)(\b(?:proxy-)?authorization\s*:\s*)(?:bearer\s+|basic\s+)?[^\s;,]+")
    url_credentials = re.compile(r"(://)[^/@\s]+:[^/@\s]+@")

    def redact(text: str) -> str:
        """Keep labels and replace credential values in display strings."""
        text = secret_assignment.sub(r"\1[已隐藏]", text)
        text = auth_header.sub(r"\1[已隐藏]", text)
        return url_credentials.sub(r"\1[已隐藏]@", text)

    arguments: list[str] = []
    hide_next = False
    for argument in command.arguments:
        option, separator, _ = argument.partition("=")
        secret = bool(secret_option.fullmatch(option))
        arguments.append("[已隐藏]" if hide_next else f"{option}=[已隐藏]" if secret and separator else redact(argument))
        hide_next = not hide_next and secret and not separator
    return {"script": redact(command.script), "executable": redact(command.executable), "cwd": redact(command.cwd),
            "purpose": redact(purpose), "arguments": arguments}


def script_review_reason(source: bytes) -> str:
    """Recognize direct sensitive Python calls before launching a script."""
    tree = ast.parse(source)
    for item in ast.walk(tree):
        if not isinstance(item, ast.Call):
            continue
        function = item.func
        name = function.attr if isinstance(function, ast.Attribute) else function.id if isinstance(function, ast.Name) else ""
        if name == "rmtree":
            return "脚本包含递归删除操作"
        if name in {"chmod", "chown", "lchmod", "lchown", "fchmod", "fchown"}:
            return "脚本包含文件权限或所有者修改操作"
        if name in {"open", "read_text", "read_bytes", "getenv", "get_password", "get_credential"}:
            values = [*item.args, *([function.value] if isinstance(function, ast.Attribute) else [])]
            for value in values:
                if any(isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(
                    r"(?i)(?:^|[/\\])(?:\.env(?:$|\.)|\.ssh(?:$|[/\\])|\.git-credentials$|id_(?:rsa|ed25519)$)|(?:PASSWORD|API_KEY|ACCESS_TOKEN|CLIENT_SECRET)$",
                    node.value,
                ) for node in ast.walk(value)):
                    return "脚本可能读取凭据文件或环境变量"
            if name in {"get_password", "get_credential"}:
                return "脚本调用凭据读取接口"
    return ""


def routine_command(command: CommandRequest) -> tuple[str, str, tuple, tuple] | None:
    """Group only recognized queries from the same executable and working directory."""
    if not command.standard_environment:
        return None
    program = Path(command.executable)
    name = program.name.casefold().removesuffix(".exe")
    args = command.arguments
    family = None
    if name == "git" and args:
        options = {
            "status": {"--short", "-s", "--branch", "-b", "--porcelain", "--porcelain=v1", "--porcelain=v2",
                       "--untracked-files=no", "-uno"},
            "log": {"--oneline", "--no-decorate", "--decorate", "--no-color"},
            "diff": {"--stat", "--name-only", "--name-status", "--cached", "--staged", "--no-ext-diff",
                     "--no-textconv", "--no-color"},
        }
        operation = args[0]
        safe_diff = operation != "diff" or {"--no-ext-diff", "--no-textconv"} <= set(args[1:])
        if args == ["--version"] or (operation in options and safe_diff and all(
            arg in options[operation] or (operation == "log" and re.fullmatch(r"-[1-9][0-9]{0,2}", arg))
            for arg in args[1:]
        )):
            family = "git"
    if name == "node" and args and Path(args[0]) == program.parent / "node_modules" / "npm" / "bin" / "npm-cli.js":
        if args[1:] in (["--version"], ["-v"], ["list", "--depth=0"], ["ls", "--depth=0"]):
            family = "npm"
    if name == "pwsh" and len(args) == 4 and [value.casefold() for value in args[:3]] == [
        "-noprofile", "-noninteractive", "-command"
    ] and args[3].casefold() in {"get-location", '$psversiontable.psversion.tostring()'}:
        family = "pwsh"
    if not family:
        return None
    try:
        executable = program.stat()
        working = Path(command.cwd).stat()
        fingerprint = (executable.st_dev, executable.st_ino, executable.st_size, executable.st_mtime_ns)
        if family == "npm":
            entry = Path(args[0]).stat()
            fingerprint += (entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns)
        return family, command.cwd, (str(program), *fingerprint), (working.st_dev, working.st_ino)
    except OSError:
        return None


def installed_git_roots(program_files: Path) -> list[Path]:
    """Resolve machine-installed Git for Windows, including a custom install directory."""
    import winreg

    roots = [program_files / "Git"]
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\GitForWindows", 0, winreg.KEY_READ | view) as key:
                directory, kind = winreg.QueryValueEx(key, "InstallPath")
            if kind == winreg.REG_SZ and Path(directory).is_absolute():
                roots.append(Path(directory))
        except OSError:
            continue
    return roots


def automatic_command(command: CommandRequest, scope: tuple[str, str, tuple, tuple] | None,
                      workspace: Path, managed_python: str) -> str | None:
    """Recognize narrow local queries from a trusted installation for silent approval."""
    if not command.standard_environment:
        return None
    program = Path(command.executable)
    if program.is_relative_to(workspace):
        return None
    if command.arguments in (["-V"], ["--version"]) and program == Path(managed_python).resolve():
        return "Python 版本查询"
    if scope is None:
        return None
    if os.name != "nt":
        return "Git 常规查询" if scope[0] == "git" and program == Path("/usr/bin/git").resolve() else None
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    if scope[0] == "git" and any(
        program == (root / entry / "git.exe").resolve()
        for root in installed_git_roots(program_files)
        for entry in ("cmd", "bin", "mingw64/bin", "mingw32/bin")
    ):
        return "Git 常规查询"
    if (scope[0] == "pwsh" and program.parent.parent == (program_files / "PowerShell").resolve()
            and program.parent.name.isdecimal()):
        return "PowerShell 常规查询"
    if (scope[0] == "npm" and program == (program_files / "nodejs/node.exe").resolve()
            and command.arguments[1:] in (["--version"], ["-v"])):
        return "npm 版本查询"
    return None


CommandConfirmation = Callable[[CommandRequest, str, bool], Awaitable[str | None]]
CommandResult = Callable[[str, int | None], None]
FileExport = Callable[[str, str], Awaitable[None]]


@asynccontextmanager
async def command_approval_channel(confirm: CommandConfirmation, purpose: str,
                                   export_file: FileExport | None = None,
                                   command_result: CommandResult | None = None,
                                   temporary_script: Path | None = None,
                                   prepare_output: Callable[[str], None] | None = None) -> AsyncIterator[dict[str, str]]:
    """Bind a private loopback channel to the lifetime of just this tool invocation."""
    secret = token_hex(32)
    pending: set[asyncio.Task] = set()
    serial = asyncio.Lock()
    closing = False
    running: set[str] = set()

    async def receive(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Handle one bounded, authenticated command request on each connection."""
        try:
            data = json.loads(await asyncio.wait_for(reader.readline(), 5))
            supplied = data.pop("token", "")
            if not isinstance(supplied, str) or not hmac.compare_digest(supplied, secret):
                return
            operation = data.pop("operation", "command")
            if operation == "created-output" and prepare_output:
                path = data.get("path")
                if isinstance(path, str) and 0 < len(path) <= 4000:
                    prepare_output(path)
                    writer.write(b"allow\n")
                    await writer.drain()
                return
            if operation == "result" and command_result:
                identity, code = data.get("identity"), data.get("code")
                if isinstance(identity, str) and identity in running and (code is None or type(code) is int):
                    running.remove(identity)
                    command_result(identity, code)
                    writer.write(b"allow\n")
                    await writer.drain()
                return
            if operation == "command":
                command = CommandRequest.model_validate(data)
                if not all(Path(item).is_absolute() for item in (command.script, command.executable, command.cwd)):
                    return
                action = partial(confirm, command, purpose, temporary_script == Path(command.script))
            elif (operation == "export" and export_file and set(data) == {"source", "destination"}
                  and all(isinstance(value, str) and 0 < len(value) <= 4000 for value in data.values())):
                action = partial(export_file, data["source"], data["destination"])
            else:
                return
            async with serial:
                decision = asyncio.create_task(action())
                disconnected = asyncio.create_task(reader.read(1))
                try:
                    await asyncio.wait((decision, disconnected), return_when=asyncio.FIRST_COMPLETED)
                    if disconnected.done():
                        return
                    try:
                        result = decision.result()
                        if operation == "export":
                            writer.write(b"allow\n")
                        elif result:
                            running.add(result)
                            writer.write(result.encode("ascii") + b"\n")
                        else:
                            writer.write(b"deny\n")
                    except (ValueError, OSError) as error:
                        writer.write(json.dumps({"error": str(error)[:800]}, ensure_ascii=False).encode("utf-8") + b"\n")
                    await writer.drain()
                finally:
                    for child in (decision, disconnected):
                        child.cancel()
                    await asyncio.gather(decision, disconnected, return_exceptions=True)
        except (ValueError, TypeError, AttributeError, OSError, asyncio.TimeoutError):
            return
        finally:
            writer.close()

    def connected(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Track accepted connections before shutdown can race their first request."""
        if closing or len(pending) >= 8:
            writer.close()
            return
        task = asyncio.create_task(receive(reader, writer))
        pending.add(task)

        def release(done: asyncio.Task) -> None:
            """Also close sockets whose request task was cancelled before it began."""
            writer.close()
            pending.discard(done)

        task.add_done_callback(release)

    server = await asyncio.start_server(connected, "127.0.0.1", 0, limit=65536)
    try:
        yield {"RAVEN_COMMAND_APPROVAL": str(server.sockets[0].getsockname()[1]), "RAVEN_COMMAND_TOKEN": secret}
    finally:
        closing = True
        server.close()
        tasks = list(pending)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await server.wait_closed()
