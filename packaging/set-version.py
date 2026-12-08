"""Set the shared Host, Remote and Android display version."""

import argparse
import os
import re
from contextlib import ExitStack
from pathlib import Path

from version_files import ROOT, stage_file, version_lock


VERSION = r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}"
PACKAGE_VERSION = rb'(?m)(^  "version": ")[^"\r\n]+(")'
PRODUCT_VERSION = rb'(?m)(^\s*"productVersion": ")[^"\r\n]+(")'
VERSION_FIELDS = {
    "package.json": (PACKAGE_VERSION,),
    "package-lock.json": (
        PACKAGE_VERSION,
        rb'(?m)(^    "": \{\r?\n      "name": "[^"\r\n]+",\r?\n      "version": ")[^"\r\n]+(")',
    ),
    "desktop/wails-host/wails.json": (PRODUCT_VERSION,),
    "desktop/wails-remote/wails.json": (PRODUCT_VERSION,),
    "desktop/wails-host/workspace_windows.go": (
        rb'(?m)(^const applicationVersion = ")[^"\r\n]+(")',
    ),
}


def set_version(root: Path, version: str) -> list[Path]:
    """Update the known version fields without rewriting surrounding file content."""
    if not re.fullmatch(VERSION, version) or any(int(part) > 65535 for part in version.split(".")):
        raise ValueError("请输入三段式版本号，例如 1.2.0，每段为 0 至 65535 的整数。")

    changes: dict[Path, tuple[bytes, bytes]] = {}
    with version_lock(root), ExitStack() as stages:
        for filename, patterns in VERSION_FIELDS.items():
            path = root / filename
            original = updated = path.read_bytes()
            for pattern in patterns:
                updated, count = re.subn(pattern, lambda match: match[1] + version.encode("ascii") + match[2], updated)
                if count != 1:
                    raise ValueError(f"{filename} 中的版本字段无法唯一定位。")
            if updated != original:
                changes[path] = (original, updated)

        replacements = {path: stages.enter_context(stage_file(path, updated)) for path, (_, updated) in changes.items()}
        backups = {path: stages.enter_context(stage_file(path, original)) for path, (original, _) in changes.items()}
        written: list[Path] = []
        try:
            for path, staged in replacements.items():
                os.replace(staged, path)
                written.append(path)
        except OSError:
            for path in reversed(written):
                os.replace(backups[path], path)
            raise
    return written


def main() -> None:
    """Accept a release version from the command line or an interactive prompt."""
    parser = argparse.ArgumentParser(description="设置主服务、Remote 和 Android 的显示版本。")
    parser.add_argument("version", nargs="?", help="三段式版本号，例如 1.2.0")
    arguments = parser.parse_args()
    try:
        version = (arguments.version if arguments.version is not None else input("请输入版本号：")).strip()
        changed = set_version(ROOT, version)
    except (EOFError, OSError, ValueError) as error:
        parser.exit(1, f"版本设置失败：{error or '未输入版本号'}\n")
    if not changed:
        print(f"版本已是 {version}。")
        return
    print(f"主服务、Remote 和 Android 显示版本已设置为 {version}。")
    for path in changed:
        print(f"  {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
