#!/usr/bin/env python3
"""获取文件 / 目录 / 链接的元信息。跨平台，权限、大小、属主都尽量给出可读形式。

入参：
  path 目标路径（必填），支持 ~ 开头
"""
from raven_runtime import cli, result_entry, workspace
import json
import os
import stat
import sys
from datetime import datetime

SIZE_UNITS = ["B", "KB", "MB", "GB", "TB"]


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    sys.stderr.write(message + "\n")
    raise SystemExit(1)


def human_size(n):
    n = float(n)
    for unit in SIZE_UNITS:
        if n < 1024.0 or unit == SIZE_UNITS[-1]:
            if unit == "B":
                return "%d%s" % (int(n), unit)
            return "%.1f%s" % (n, unit)
        n /= 1024.0
    return "%d" % n


def owner_of(st):
    """跨平台取属主/属组：unix 用 pwd/grp，其它返回数字 uid/gid。"""
    owner, group = "", ""
    try:
        import pwd
        owner = pwd.getpwuid(st.st_uid).pw_name
    except Exception:
        owner = str(getattr(st, "st_uid", "?"))
    try:
        import grp
        group = grp.getgrgid(st.st_gid).gr_name
    except Exception:
        group = str(getattr(st, "st_gid", "?"))
    return owner, group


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
    path = os.path.abspath(os.path.expanduser(raw))
    if not os.path.exists(path):
        fail(f"路径不存在: {path}")
    try:
        st = os.lstat(path)  # 不跟随符号链接，保留链接本身的信息
    except OSError as exc:
        fail(f"读取文件信息失败: {exc}")

    mode = st.st_mode
    if stat.S_ISLNK(mode):
        t = "symlink"
        try:
            target = os.readlink(path)
        except OSError:
            target = ""
    elif stat.S_ISDIR(mode):
        t = "dir"
        target = ""
    elif stat.S_ISREG(mode):
        t = "file"
        target = ""
    else:
        t = "other"
        target = ""

    real = os.path.realpath(path)
    owner, group = owner_of(st)

    print(json.dumps({
        "ok": True,
        "name": os.path.basename(path),
        "path": path,
        "realpath": real if real != path else None,
        "type": t,
        "symlink_target": target or None,
        "size": st.st_size,
        "size_readable": human_size(st.st_size),
        "mtime": int(st.st_mtime),
        "mtime_iso": datetime.fromtimestamp(st.st_mtime).isoformat(sep=" ", timespec="seconds"),
        "ctime": int(st.st_ctime),
        "ctime_iso": datetime.fromtimestamp(st.st_ctime).isoformat(sep=" ", timespec="seconds"),
        "atime": int(st.st_atime),
        "permissions": stat.filemode(mode),
        "mode_octal": oct(stat.S_IMODE(mode)),
        "owner": owner,
        "group": group,
        "is_dir": t == "dir",
        "is_file": t == "file",
        "is_symlink": t == "symlink",
        "is_readable": os.access(path, os.R_OK),
        "is_writable": os.access(path, os.W_OK),
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)