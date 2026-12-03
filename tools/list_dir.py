#!/usr/bin/env python3
"""列出目录内容。跨平台，支持按名称 / 时间 / 大小排序，可过滤隐藏项并限制条数。

入参（均选填）：
  path      目录路径，默认用户主目录；支持 ~ 开头
  sort_by   排序字段：name / time / size，默认 name
  limit     最多返回多少条，默认 100，上限 1000
  hidden    是否包含隐藏项（以 . 开头的条目），默认 false
"""
from raven_runtime import cli, result_entry, workspace
import json
import os
import stat
import sys
from datetime import datetime
from pathlib import Path

SORTS = {"name", "time", "size"}


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    sys.stderr.write(message + "\n")
    raise SystemExit(1)


def entry_info(entry):
    """把 scandir 条目整理成字典。单个条目取不到元数据时不报错，尽力返回。"""
    try:
        st = entry.stat(follow_symlinks=False)
        size = st.st_size
        mtime = int(st.st_mtime)
    except OSError:
        size, mtime = 0, 0
    try:
        if entry.is_symlink():
            t = "symlink"
        elif entry.is_dir(follow_symlinks=False):
            t = "dir"
        elif entry.is_file(follow_symlinks=False):
            t = "file"
        else:
            t = "other"
    except OSError:
        t = "other"
    return {
        "name": entry.name,
        "path": entry.path,
        "type": t,
        "size": size,
        "mtime": mtime,
        "mtime_iso": datetime.fromtimestamp(mtime).isoformat(sep=" ", timespec="seconds"),
    }


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")

    raw_path = str(args.get("path") or "~").strip()
    path = Path(raw_path).expanduser()
    if not path.is_dir():
        fail(f"目录不存在或不是目录: {path}")

    sort_by = str(args.get("sort_by") or "name").strip().lower()
    if sort_by not in SORTS:
        fail(f"sort_by 只能是 {'、'.join(sorted(SORTS))} 之一")

    limit = int(args.get("limit") or 100)
    limit = max(1, min(limit, 1000))
    show_hidden = bool(args.get("hidden") or False)

    entries = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                if not show_hidden and entry.name.startswith("."):
                    continue
                entries.append(entry_info(entry))
    except PermissionError:
        fail(f"没有权限读取目录: {path}")
    except OSError as exc:
        fail(f"读取目录失败: {exc}")

    order = {"name": lambda e: (e["name"].lower(), e["name"]),
             "time": lambda e: e["mtime"],
             "size": lambda e: e["size"]}[sort_by]
    desc = sort_by in ("time", "size")
    entries.sort(key=order, reverse=desc)

    total = len(entries)
    truncated = total > limit
    entries = entries[:limit]

    print(json.dumps({
        "ok": True,
        "path": str(path),
        "sort_by": sort_by,
        "limit": limit,
        "total": total,
        "truncated": truncated,
        "count": len(entries),
        "entries": entries,
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)