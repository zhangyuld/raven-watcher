"""Classify toolchain commands that may run directly inside the selected workspace."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from app.modules.tools.command_approval import CommandRequest, installed_git_roots
from app.modules.tools.file_scope import is_private_file, private_data_roots


_DIRECTORY_ARGUMENTS = {"-C", "-p", "--prefix", "--dir", "--cwd", "--directory", "--project-dir",
                        "--working-directory", "--chdir", "--git-dir", "--work-tree", "--modules-dir", "--virtual-store-dir"}


def enforce_command_directories(command: CommandRequest, roots: tuple[Path, ...]) -> None:
    """Reject an effective working directory or explicit directory operand outside the workspace."""
    from app.modules.runs.workspace import local_path

    private = private_data_roots()

    def check(value: str, base: Path | None = None) -> Path:
        """Resolve one directory without following workspace aliases."""
        target = local_path(value, base)
        if not any(target.is_relative_to(root) and not is_private_file(target, root, private) for root in roots):
            raise ValueError(f"命令目录超出工作区：{target}")
        return target

    directory = check(command.cwd)
    for value in command.directory_overrides.values():
        check(value, directory)
    program = Path(command.executable).stem.casefold()
    arguments = iter(command.arguments)
    literal = False
    for argument in arguments:
        if argument == "--":
            literal = True
            continue
        option, separator, value = argument.partition("=")
        if not literal and option in _DIRECTORY_ARGUMENTS and (option != "-p" or program == "java"):
            value = value if separator else next(arguments, "")
            if not value:
                raise ValueError(f"缺少命令目录参数 {option}")
            target = check(value, directory)
            if option == "-C":
                directory = target
        elif Path(argument).is_absolute() and Path(argument).is_dir():
            check(argument, directory)

# `node` is not trusted by itself: it only counts when it runs a package-manager entry.
_MANAGER_ENTRIES = {
    "npm-cli.js": "npm",
    "npm-cli.mjs": "npm",
    "pnpm.cjs": "pnpm",
    "pnpm.js": "pnpm",
}

# Global options that do not redirect the repository or choose another program to run.
_GIT_BEFORE_SUBCOMMAND = {
    "--no-pager", "-p", "--paginate", "--no-replace-objects", "--literal-pathspecs",
    "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs", "--bare",
    "--version", "--help", "-h", "-v",
}

# Subcommands that write outside the workspace, use the network, or run other programs.
_GIT_BLOCKED_SUBCOMMANDS = {
    "push", "pull", "fetch", "clone", "submodule", "filter-branch", "filter-repo",
    "daemon", "credential", "credential-store", "credential-cache", "http-backend",
    "send-email", "instaweb", "request-pull", "bisect", "clean", "reset", "prune",
    "gc", "worktree", "maintenance", "update-server-info", "ls-remote", "shell",
}

# Flags that execute an external helper or write outside the repository.
_GIT_BLOCKED_FLAGS = {"--ext-diff", "--textconv", "--output", "-O", "--open-files-in-pager"}

# `git config` is only silent while reading.
_GIT_CONFIG_READ = {
    "--get", "--get-all", "--get-regexp", "--list", "-l", "--show-origin",
    "--show-scope", "--name-only", "--includes",
}

# Package-manager actions that change global state, publish, or download and run code.
_MANAGER_BLOCKED = {
    "config", "publish", "login", "logout", "adduser", "token", "exec", "dlx",
    "link", "unlink", "owner", "team", "access", "org", "deprecate", "unpublish",
    "store", "cache", "set-script", "init",
}
_MANAGER_BLOCKED_OPTIONS = {
    "-g", "--global", "--registry", "--userconfig", "--globalconfig", "--location", "--otp",
}
_MANAGER_PATH_OPTIONS = {"--prefix", "--dir", "--cwd", "-C", "--global-dir", "--cache"}


@lru_cache(maxsize=1)
def toolchain_roots() -> tuple[Path, ...]:
    """Return install directories whose binaries are treated as the trusted toolchain."""
    if os.name != "nt":
        return tuple(Path(item) for item in (
            "/usr/bin", "/usr/local/bin", "/opt/homebrew/bin", "/opt/local/bin",
            "/usr/lib/node_modules", "/usr/local/lib/node_modules",
            "/opt/homebrew/lib/node_modules",
        ))
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    roots = [*installed_git_roots(program_files)]
    roots.append(program_files / "nodejs")
    roots.append(Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "nodejs")
    if local := os.environ.get("LOCALAPPDATA"):
        roots.extend((Path(local) / "Programs" / "nodejs", Path(local) / "pnpm"))
    if roaming := os.environ.get("APPDATA"):
        roots.append(Path(roaming) / "npm")
    return tuple(roots)


def workspace_command(command: CommandRequest, workspace: Path, roots: tuple[Path, ...] | None = None) -> str | None:
    """Return a summary when this command is confined to the workspace and safe to run directly."""
    if not command.standard_environment:
        return None
    try:
        program = Path(command.executable).resolve(strict=True)
        working = Path(command.cwd).resolve(strict=True)
        root = Path(workspace).resolve(strict=True)
        trusted = tuple(Path(item).resolve() for item in (roots or toolchain_roots()))
    except OSError:
        return None
    if not working.is_relative_to(root):
        return None
    if not any(program.is_relative_to(item) for item in trusted):
        return None
    name = program.name.casefold().removesuffix(".exe")
    if name == "git":
        return _git(command.arguments, root, working)
    if name == "node":
        return _node(command.arguments, root, trusted, working)
    manager = _MANAGER_ENTRIES.get(name)
    if manager:
        return _manager(manager, command.arguments, root, working)
    return None


def _node(arguments: list[str], root: Path, trusted: tuple[Path, ...], working: Path) -> str | None:
    """Trust node only while it runs a package-manager entry from a trusted installation."""
    if not arguments:
        return None
    try:
        entry = Path(arguments[0]).resolve(strict=True)
    except OSError:
        return None
    manager = _MANAGER_ENTRIES.get(entry.name.casefold())
    if manager is None or not any(entry.is_relative_to(item) for item in trusted):
        return None
    return _manager(manager, arguments[1:], root, working)


def _git(arguments: list[str], root: Path, working: Path) -> str | None:
    """Allow repository work whose only lasting effect stays inside the workspace."""
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument in _GIT_BEFORE_SUBCOMMAND:
            index += 1
            continue
        if argument == "-C":
            if index + 1 >= len(arguments):
                return None
            try:
                target = (working / arguments[index + 1]).resolve(strict=True)
            except OSError:
                return None
            if not target.is_relative_to(root):
                return None
            index += 2
            continue
        if argument.startswith("-"):
            return None
        break
    if index >= len(arguments):
        return "Git 版本或帮助查询" if any(item in {"--version", "--help", "-h", "-v"} for item in arguments) else None
    subcommand, rest = arguments[index], arguments[index + 1:]
    for argument in rest:
        if argument in _GIT_BLOCKED_FLAGS or argument.startswith(("--output=", "--open-files-in-pager=", "-O")):
            return None
    if subcommand in _GIT_BLOCKED_SUBCOMMANDS:
        return None
    if subcommand == "config":
        if not rest or rest[0] not in _GIT_CONFIG_READ or {"--global", "--system"} & set(rest):
            return None
        return "Git 配置查询"
    if subcommand == "remote" and rest and rest[0] not in {"-v", "--verbose", "show", "get-url"}:
        return None
    if subcommand == "stash" and rest and rest[0] in {"drop", "clear"}:
        return None
    if subcommand == "reflog" and rest and rest[0] in {"expire", "delete"}:
        return None
    if subcommand == "symbolic-ref" and len([item for item in rest if not item.startswith("-")]) > 1:
        return None
    return "Git 工作区命令"


def _manager(name: str, arguments: list[str], root: Path, working: Path) -> str | None:
    """Allow package-manager work that installs into or reads the workspace."""
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument in _MANAGER_BLOCKED_OPTIONS or any(
            argument.startswith(option + "=") for option in _MANAGER_BLOCKED_OPTIONS if option.startswith("--")
        ):
            return None
        if argument in _MANAGER_PATH_OPTIONS:
            if index + 1 >= len(arguments) or not _inside_workspace(arguments[index + 1], root, working):
                return None
            index += 2
            continue
        if any(argument.startswith(option + "=") for option in _MANAGER_PATH_OPTIONS if option.startswith("--")):
            if not _inside_workspace(argument.split("=", 1)[1], root, working):
                return None
        index += 1
    action = next((argument for argument in arguments if not argument.startswith("-")), "")
    if action in _MANAGER_BLOCKED:
        return None
    return f"{name} 工作区命令"


def _inside_workspace(value: str, root: Path, working: Path) -> bool:
    """Resolve a path option from the command's working directory and keep it inside the workspace."""
    try:
        target = (working / value).resolve()
    except OSError:
        return False
    return target.is_relative_to(root)
