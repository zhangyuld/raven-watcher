#!/usr/bin/env python3
"""按文件名在目录树里查找文件。跨平台，可用于 "最新的某个 Excel" 这类需求。

入参：
  path    根目录，默认用户主目录；支持 ~ 开头
  pattern 匹配规则（必填）：含 * ? [ 时按 glob 匹配文件名，否则按文件名子串（忽略大小写）
  limit   最多返回多少条，默认 50，上限 200
  type    可选，只匹配 file / dir / symlink
  depth   向下最多几层，默认 6，越大越慢
  skip_hidden 是否跳过隐藏目录（以 . 开头），默认 true
"""
from raven_runtime import cli, result_entry, workspace
import fnmatch
import json
import os
import sys
from datetime import datetime

MAGIC = set("*?[")
# 常见无关紧要 / 体积巨大的目录，默认不进入，避免扫到系统盘或者 node_modules。
DENYLIST = {".git", ".svn", ".hg", "__pycache__", "node_modules",
            "venv", ".venv", ".cache", "Caches", "Application Support"}


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    sys.stderr.write(message + "\n")
    raise SystemExit(1)


def has_magic(text):
    return any(ch in MAGIC for ch in text)


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")

    pattern = str(args.get("pattern") or "").strip()
    if not pattern:
        fail("pattern 不能为空")
    match_by_glob = has_magic(pattern)

    raw_path = str(args.get("path") or "~").strip()
    root = os.path.abspath(os.path.expanduser(raw_path))
    if not os.path.isdir(root):
        fail(f"根目录不存在或不是目录: {root}")

    limit = int(args.get("limit") or 50)
    limit = max(1, min(limit, 200))
    depth = int(args.get("depth") or 6)
    depth = max(1, min(depth, 20))
    match_type = str(args.get("type") or "").strip().lower() or None
    if match_type not in (None, "file", "dir", "symlink"):
        fail("type 只能是 file / dir / symlink 之一")
    skip_hidden = bool(args.get("skip_hidden", True))

    results = []
    seen = 0
    for cur_root, dirs, files in os.walk(root, topdown=True, followlinks=False):
        cur_depth = cur_root[len(root):].count(os.sep)
        # 剪枝：越界、隐藏、毒瘤目录
        if skip_hidden:
            dirs[:] = [d for d in dirs if not (d.startswith(".") or d in DENYLIST)]
        else:
            dirs[:] = [d for d in dirs if d not in DENYLIST]
        if cur_depth >= depth:
            dirs[:] = []
        names = [(os.path.join(cur_root, n), n) for n in files + dirs]
        for full, name in names:
            if match_by_glob:
                if not fnmatch.fnmatch(name, pattern):
                    continue
            elif pattern.lower() not in name.lower():
                continue
            try:
                st = os.lstat(full)
                if os.path.islink(full):
                    t = "symlink"
                elif os.path.isdir(full) and not os.path.islink(full):
                    t = "dir"
                elif os.path.isfile(full) and not os.path.islink(full):
                    t = "file"
                else:
                    t = "other"
            except OSError:
                continue
            if match_type and t != match_type:
                continue
            seen += 1
            if len(results) >= limit:
                continue
            results.append({
                "name": name,
                "path": full,
                "type": t,
                "size": st.st_size,
                "mtime": int(st.st_mtime),
                "mtime_iso": datetime.fromtimestamp(st.st_mtime).isoformat(sep=" ", timespec="seconds"),
            })

    results.sort(key=lambda e: e["mtime"], reverse=True)
    print(json.dumps({
        "ok": True,
        "root": root,
        "pattern": pattern,
        "glob": match_by_glob,
        "limit": limit,
        "matched": seen,  # 匹配到的总数（limit 之上可能还有）
        "count": len(results),
        "truncated": seen > len(results),
        "entries": results,
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)