# -*- coding: utf-8 -*-
"""raven_guard —— Python 工具的文件与进程审计围栏（不是工具入口）。

原理：Python 3.8+ 的 sys.addaudithook。装上钩子后：
- 聊天任务可读取普通文件，目录枚举和写入限定在后端配置的范围；
- subprocess 启动前由主机检查工作目录和显式目录参数；
- 审计钩子用于减少误操作，不是安全沙箱。
"""
from raven_runtime import workspace
import json
import os
import stat
import sys
import tempfile

# 允许写入的审计事件白名单路径检查；进程类事件直接拒绝。
_WRITE_EVENTS = (
    "os.remove", "os.unlink", "os.rename", "os.replace", "os.rmdir",
    "os.mkdir", "os.truncate", "os.chmod", "os.chown",
)
_LINK_EVENTS = ("os.symlink", "os.link")          # args=(src, dst)，落盘的是 dst
_PROC_EVENTS = (
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn",
    "os.posix_spawnp", "os.spawn", "os.fork", "os.forkpty", "os.startfile",
)

def install_skill_write_guard() -> None:
    """Reject tool mutations of runtime skills, including moves across the boundary."""
    roots = tuple(os.path.normcase(os.path.realpath(root))
                  for root in json.loads(os.environ.get("RAVEN_PROTECTED_SKILL_ROOTS", "[]")))
    write_flags = getattr(os, "O_ACCMODE", os.O_WRONLY | os.O_RDWR) | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    if not roots:
        return

    def check(path, *, check_parent: bool = False) -> None:
        """Check the resolved target and block moving a containing directory."""
        if not isinstance(path, (str, bytes, os.PathLike)):
            return
        original = os.fsdecode(path)
        normalized = os.path.normcase(os.path.realpath(original))
        if os.name == "nt":
            drive, tail = os.path.splitdrive(normalized)
            normalized = drive + tail.split(":", 1)[0]
        if _within(normalized, roots) or (check_parent and any(_within(root, (normalized,)) for root in roots)):
            raise PermissionError("运行中的技能目录只读，不能通过聊天修改技能")
        try:
            info = os.stat(original)
        except OSError:
            return
        if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
            raise PermissionError("工具不能修改多重硬链接文件")

    def protect(event, args) -> None:
        """Enforce the write boundary without limiting reads."""
        if event == "open":
            path, mode, flags = args
            writable_mode = isinstance(mode, str) and any(char in mode for char in "wax+")
            writable_flags = isinstance(flags, int) and bool(flags & write_flags)
            if writable_mode or writable_flags:
                check(path)
        elif event in {"os.rename", "os.replace"}:
            check(args[0], check_parent=True)
            check(args[1], check_parent=True)
        elif event == "os.link":
            check(args[0])
            check(args[1])
        elif event == "os.symlink":
            check(args[1])
        elif event in _WRITE_EVENTS:
            check(args[0], check_parent=event == "os.rmdir")

    sys.addaudithook(protect)


def _within(path, roots):
    """Report whether a normalized real path sits inside any of the roots."""
    return any(path == root or path.startswith(root.rstrip(os.sep) + os.sep) for root in roots)


def _real_path(value: str | bytes | os.PathLike) -> str:
    """Normalize file references, including Windows alternate stream names."""
    resolved = os.path.normcase(os.path.realpath(os.fsdecode(value)))
    if os.name == "nt":
        drive, tail = os.path.splitdrive(resolved)
        resolved = drive + tail.split(":", 1)[0]
    return resolved


def install_scoped_read_guard(_script: str) -> None:
    """Protect private application data while permitting ordinary external reads."""
    configured = os.environ.get("RAVEN_WRITE_ROOTS")
    if not configured:
        return
    roots = tuple(_real_path(path) for path in json.loads(configured))
    home = _real_path(os.path.expanduser("~"))
    candidates = (os.path.join(home, "AppData") if os.name == "nt" else None,
                  os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA"))
    app_data = tuple(_real_path(path) for path in candidates if path and os.path.isabs(path))
    temporary = _real_path(tempfile.gettempdir())
    private = tuple(_real_path(path) for path in json.loads(os.environ.get("RAVEN_PRIVATE_DATA_ROOTS", "[]")))
    runtime = tuple(_real_path(path) for path in sys.path if os.path.isabs(path))
    skill_directory = os.environ.get("RAVEN_SKILL_SCRIPT_DIRECTORY")
    if skill_directory:
        runtime += (_real_path(skill_directory),)

    def check(event: str, args: tuple) -> None:
        """Keep directory changes scoped and block reads of private application data."""
        if event not in {"open", "os.listdir", "os.scandir", "os.walk", "os.fwalk", "os.chdir"}:
            return
        value = args[0] if args[0] is not None else os.curdir
        if isinstance(value, int):
            return
        path = _real_path(value)
        if event == "os.chdir" and not _within(path, roots):
            raise PermissionError(f"命令目录超出工作区：{path}")
        if event in {"os.listdir", "os.scandir", "os.walk", "os.fwalk"} and (path == home or not _within(path, roots + runtime)):
            raise PermissionError("目录扫描超出工作区")
        allowed_app_data = (event == "open" and _within(path, (temporary,))) or _within(path, runtime) or any(
            root not in app_data and _within(root, app_data) and _within(path, (root,)) for root in roots
        )
        if _within(path, private) or (_within(path, app_data) and not allowed_app_data):
            raise PermissionError("raven_guard: 不能访问应用私有数据")

    sys.addaudithook(check)


def install(*, approve_command=None, enforce_processes: bool = True, track_output=None) -> None:
    """Install the fixed subprocess policy selected by the trusted runner."""
    if getattr(sys, "_raven_guard_on", False):
        return
    sys._raven_guard_on = True
    working = os.path.normcase(os.path.realpath(str(workspace())))
    temporary = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    configured = os.environ.get("RAVEN_WRITE_ROOTS")
    scoped = bool(configured or os.environ.get("RAVEN_COMMAND_WORKSPACE"))
    roots = (working,) if scoped else (working, temporary) + (() if os.name == "nt" else tuple(
        p for p in (os.path.realpath("/tmp"), os.path.realpath("/var/tmp")) if os.path.isdir(p)))

    if configured:
        roots = tuple(_real_path(path) for path in json.loads(configured))
    private = tuple(_real_path(path) for path in json.loads(os.environ.get("RAVEN_PRIVATE_DATA_ROOTS", "[]")))

    def require_writable(path) -> None:
        """Allow script mutations only inside the account workspace and temporary directories."""
        try:
            if os.path.normcase(os.fsdecode(path)) == os.path.normcase(os.devnull):
                return
            resolved = _real_path(path)
        except (TypeError, ValueError, OSError):
            resolved = ""
        if _within(resolved, private) or not _within(resolved, roots):
            allowed = "、".join(roots) if scoped else f"{working} 与系统临时目录"
            raise PermissionError(f"raven_guard: 禁止写入或删除 {path}（写入只允许 {allowed}）")

    def record_candidate(path) -> None:
        """Report creation candidates only after enforcing the write boundary."""
        if track_output and isinstance(path, (str, bytes)):
            absolute = os.path.abspath(os.fsdecode(path))
            if os.path.normcase(os.fsdecode(path)) != os.path.normcase(os.devnull) and not os.path.lexists(absolute):
                track_output(absolute)

    # 字节码缓存统一放临时目录，避免 import 第三方库时去写 pydeps 旁边的 __pycache__
    try:
        if scoped:
            sys.dont_write_bytecode = True
        else:
            sys.pycache_prefix = os.path.join(tempfile.gettempdir(), "raven-pycache")
            os.makedirs(sys.pycache_prefix, 0o755, exist_ok=True)
    except OSError:
        pass

    def hook(event, args):
        if event == "open":
            path, mode, flags = args
            write = False
            if isinstance(mode, str):
                write = any(c in mode for c in "wax+")
            elif isinstance(flags, int):
                write = (flags & getattr(os, "O_ACCMODE", 3)) != os.O_RDONLY or bool(
                    flags & (os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if write:
                require_writable(path)
                record_candidate(path)
            return
        if event in _WRITE_EVENTS:
            require_writable(args[0])
            if event in {"os.rename", "os.replace"}:
                require_writable(args[1])
                record_candidate(args[1])
            return
        if event in _LINK_EVENTS:
            require_writable(args[1])
            if event == "os.link":
                require_writable(args[0])
            return
        if enforce_processes and event in _PROC_EVENTS:
            if event == "subprocess.Popen" and approve_command and approve_command(*args):
                return
            raise PermissionError(
                "raven_guard: 本脚本没有启动外部命令的授权（%s），请停止此调用" % event)

    sys.addaudithook(hook)
