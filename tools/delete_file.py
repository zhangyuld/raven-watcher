#!/usr/bin/env python3
"""删除工作空间里的单个文件。

安全约束：
- path 只接受相对路径，解析到工作空间 渡鸦工作目录；
  绝对路径、~ 开头的路径一律拒绝；
- 解析后必须仍落在工作空间内（拒绝 .. 穿越，符号链接一律拒绝）；
- 只能删除单个普通文件：目录拒绝（不做递归删除），
  不展开通配符，一次只删一个。

本地调试样例：
echo '{"path": "测试/旧文件.txt"}' | python3 -X utf8 delete_file.py
"""
from raven_runtime import cli, result_entry, workspace as raven_workspace
import json
import os
import sys
from pathlib import Path


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    raw = str(args.get("path") or "").strip()
    if not raw:
        fail("path 不能为空")
    if any(ch in raw for ch in "*?["):
        fail("path 不允许包含通配符，本工具一次只删除一个文件")
    p = Path(raw)
    if p.is_absolute() or raw.startswith("~"):
        fail("只接受工作空间内的相对路径（例如 报告/9月.docx），不要传绝对路径或 ~ 开头的路径")
    workspace = raven_workspace().resolve()
    link = workspace / p
    for candidate in [link, *link.parents]:
        if candidate == workspace:
            break
        if candidate.is_symlink() or candidate.is_junction():
            fail("不允许通过符号链接或目录联接删除文件")
    target = link.resolve()
    if target == workspace or workspace not in target.parents:
        fail("路径不能越过工作空间（path 不允许用 .. 跳出工作空间）")
    if not target.exists():
        fail(f"文件不存在: {raw}")
    if target.is_dir():
        fail("不能删除目录，本工具只支持删除单个文件，不做递归删除")
    if not target.is_file():
        fail("只支持删除普通文件")
    try:
        size = target.stat().st_size
        target.unlink()
    except OSError as exc:
        fail("删除失败: " + str(exc))
    print(json.dumps({
        "ok": True,
        "deleted": True,
        "name": target.name,
        "path": str(target),
        "size": size,
    }, ensure_ascii=False))


if __name__ == "__main__":
    cli(main)
