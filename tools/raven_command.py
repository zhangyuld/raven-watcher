"""Verify each managed subprocess against a host approval or task grant."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from threading import local


_file_export = None


def write_external(staged_file, destination) -> None:
    """Ask the host to write a staged workspace file to one external destination."""
    if _file_export is None:
        raise PermissionError("请在受限工作区内发起外部文件写入")
    _file_export(os.fsdecode(staged_file), os.fsdecode(destination))


def install_command_approval(script: Path):
    """Pin the script and bind the process audit hook to exact subprocess arguments."""
    port = os.environ.pop("RAVEN_COMMAND_APPROVAL", "")
    token = os.environ.pop("RAVEN_COMMAND_TOKEN", "")
    if not port or not token:
        return None
    workspace = os.environ.get("RAVEN_COMMAND_WORKSPACE")
    workspace_root = Path(workspace).resolve(strict=True) if workspace else None
    digest = hashlib.sha256(script.read_bytes()).digest()
    baseline_environment = dict(os.environ)
    pending = local()
    original_init = subprocess.Popen.__init__

    def request(value: dict) -> bytes:
        """Exchange one bounded request with this invocation's approval channel."""
        encoded = json.dumps({"token": token, **value}, ensure_ascii=False).encode("utf-8") + b"\n"
        if len(encoded) > 64000:
            raise PermissionError("审批参数过长")
        with socket.create_connection(("127.0.0.1", int(port)), timeout=5) as connection:
            connection.settimeout(305)
            connection.sendall(encoded)
            with connection.makefile("rb") as reply:
                return reply.readline(4096)

    def export_file(source: str, destination: str) -> None:
        """Wait for the host to commit the approved file without changing Python's guard."""
        try:
            reply = request({"operation": "export", "source": source, "destination": destination})
        except OSError as error:
            raise PermissionError("外部文件审批连接已关闭") from error
        if reply == b"allow\n":
            return
        detail = json.loads(reply).get("error") if reply.startswith(b"{") else None
        raise PermissionError(detail or "外部文件未写入")

    if workspace_root is not None:
        global _file_export
        _file_export = export_file

    def identity(path: Path) -> tuple[int, int, int, int]:
        """Recheck the selected file or directory after the wait."""
        info = path.stat()
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    def approve(executable, command_line, cwd, _environment) -> bool:
        """Authorize one intercepted Popen event and consume the request immediately."""
        proposal = getattr(pending, "request", None)
        pending.request = None
        if not proposal:
            return False
        program, arguments, working, npm_entry, standard_environment = proposal
        expected = [str(program), *arguments]
        if os.name == "nt":
            expected = subprocess.list2cmdline(expected)
        if executable != str(program) or cwd != str(working) or command_line != expected:
            return False
        files = [program, working, *([npm_entry] if npm_entry else [])]
        try:
            before = [identity(path) for path in files]
            if hashlib.sha256(script.read_bytes()).digest() != digest:
                raise PermissionError("Python 脚本已变化，请重新运行")
            value = {"script": str(script), "executable": str(program), "arguments": arguments,
                     "cwd": str(working), "standard_environment": standard_environment}
            allowed = request(value) == b"allow\n"
            if not allowed:
                raise PermissionError("外部命令未获批准，本次没有执行")
            if [identity(path) for path in files] != before or hashlib.sha256(script.read_bytes()).digest() != digest:
                raise PermissionError("命令文件、工作目录或脚本已变化，请重新申请")
        except PermissionError:
            raise
        except OSError as error:
            raise PermissionError("外部命令审批连接已关闭") from error
        return True

    def approved_init(process, args, *positional, **options):
        """Resolve argv and force the approved executable rather than searching again at launch."""
        if positional or options.get("shell") or not isinstance(args, (list, tuple)) or not args:
            raise PermissionError("外部命令请使用参数列表和关键字选项，关闭 shell 模式")
        arguments = [os.fsdecode(argument) for argument in args]
        working = Path(options.get("cwd") or os.getcwd()).resolve(strict=True)
        if workspace_root is not None and not working.is_relative_to(workspace_root):
            raise PermissionError("外部命令的工作目录必须位于当前工作区")
        environment = options.get("env")
        search = os.get_exec_path(environment)
        binary = os.fsdecode(options.get("executable") or arguments[0])
        has_directory = bool(os.path.dirname(binary))
        matches = shutil.which(str(working / binary) if has_directory else binary,
                               path=os.pathsep.join(str(working / directory) for directory in search))
        if not matches:
            raise FileNotFoundError(f"找不到外部命令：{binary}")
        program = Path(matches).resolve(strict=True)
        npm_entry = None
        if os.name == "nt" and program.name.casefold() == "npm.cmd":
            npm_entry = (program.parent / "node_modules" / "npm" / "bin" / "npm-cli.js").resolve(strict=True)
            program = (program.parent / "node.exe").resolve(strict=True)
            arguments = [str(program), str(npm_entry), *arguments[1:]]
        elif os.name == "nt" and program.suffix.casefold() != ".exe":
            raise PermissionError("请直接指定 Windows 可执行文件，由审批卡展示实际执行路径")
        else:
            arguments[0] = str(program)
        options.update(executable=str(program), cwd=str(working))
        standard_environment = environment is None and dict(os.environ) == baseline_environment and not any(
            key.upper().startswith(("GIT_", "NPM_CONFIG_", "NODE_OPTIONS")) for key in os.environ
        )
        if standard_environment and program.name.casefold() in {"git", "git.exe"}:
            if arguments[1:2] == ["diff"] and not {"--ext-diff", "--textconv"}.intersection(arguments[2:]):
                arguments[2:2] = [flag for flag in ("--no-ext-diff", "--no-textconv") if flag not in arguments[2:]]
            if arguments[1:2] in (["status"], ["diff"], ["log"]):
                options["env"] = {**os.environ, "GIT_OPTIONAL_LOCKS": "0",
                                  "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.fsmonitor",
                                  "GIT_CONFIG_VALUE_0": "false", "GIT_PAGER": "cat"}
        pending.request = (program, arguments[1:], working, npm_entry, standard_environment)
        try:
            return original_init(process, arguments, **options)
        finally:
            pending.request = None

    subprocess.Popen.__init__ = approved_init
    return approve
