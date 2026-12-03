#!/usr/bin/env python3
"""读取文本类文件（log/json/txt/md/go/js/html/css 等）的一段内容。

跨平台。做编码探测（utf-8-sig → utf-8 → gb18030），自动识别二进制文件，
支持按行窗口读取（head 或 tail）以及输出长度上限。

入参：
  path           目标文件路径（必填），支持 ~ 开头
  start_line     从第几行开始（1 起），默认 1
  max_lines      最多返回多少行，默认 1000，上限 5000
  tail           为 true 时改为读文件末尾 max_lines 行，默认 false
  max_chars      输出内容字数上限，默认 12000，上限 16000
  line_numbers   是否在每行前加行号，默认 false
"""
from raven_runtime import cli, result_entry, workspace
import json
import os
import sys

READ_CAP = 8 * 1024 * 1024  # 单次最多读 8MB
ENCODINGS = ("utf-8-sig", "utf-8", "gb18030")


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    sys.stderr.write(message + "\n")
    raise SystemExit(1)


def decode_bytes(raw):
    """依次尝试编码，全部失败说明不太像文本。"""
    last_error = None
    for enc in ENCODINGS:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError as exc:
            last_error = exc
    raise UnicodeDecodeError(last_error.encoding, last_error.object, 0, 0,
                             f"无法用 {'/'.join(ENCODINGS)} 解码，可能不是文本文件")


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
    if not os.path.isabs(raw) and not raw.startswith("~"):
        raw = os.path.join(str(workspace()), raw)
    path = os.path.abspath(os.path.expanduser(raw))
    if not os.path.exists(path):
        fail(f"文件不存在: {path}")
    if not os.path.isfile(path):
        fail(f"这不是一个普通文件（可能是目录或链接）: {path}")

    try:
        start_line = int(args.get("start_line") or 1)
    except (TypeError, ValueError):
        start_line = 1
    start_line = max(1, start_line)
    try:
        max_lines = int(args.get("max_lines") or 1000)
    except (TypeError, ValueError):
        max_lines = 1000
    max_lines = max(1, min(max_lines, 5000))
    try:
        max_chars = int(args.get("max_chars") or 12000)
    except (TypeError, ValueError):
        max_chars = 12000
    max_chars = max(200, min(max_chars, 16000))
    tail = bool(args.get("tail") or False)
    numerate = bool(args.get("line_numbers") or False)

    try:
        if os.path.getsize(path) <= READ_CAP:
            with open(path, "rb") as fh:
                raw_bytes = fh.read()
        else:
            # 大文件只读我们关心的片段：tail 读末尾，否则读开头
            with open(path, "rb") as fh:
                if tail:
                    fh.seek(-READ_CAP, os.SEEK_END)
                    raw_bytes = fh.read()
                else:
                    raw_bytes = fh.read(READ_CAP)
    except OSError as exc:
        fail(f"读取文件失败: {exc}")

    # 二进制检测：文本片段里出现空字节基本就是二进制
    if b"\x00" in raw_bytes:
        fail("检测到空字节，文件可能是二进制（图片/压缩包/可执行文件等），建议用 file_info 确认")

    try:
        text, enc = decode_bytes(raw_bytes)
    except UnicodeDecodeError:
        fail("无法识别文件的文本编码（尝试了 utf-8、gb18030），可能是二进制文件")

    lines = text.splitlines()
    total = len(lines)
    if tail:
        begin = max(0, total - max_lines)
        window = lines[begin:]
        window_start = begin + 1
    else:
        begin = start_line - 1
        window = lines[begin:begin + max_lines]
        window_start = begin + 1 if window else start_line

    out_lines = []
    used = 0
    truncated = False
    for i, line in enumerate(window, start=window_start):
        prefix = f"{i}: " if numerate else ""
        piece = prefix + line
        if used + len(piece) > max_chars:
            truncated = True
            if used < max_chars:
                out_lines.append(piece[:max_chars - used])
            break
        out_lines.append(piece)
        used += len(piece)

    content = "\n".join(out_lines)
    print(json.dumps({
        "ok": True,
        "path": path,
        "encoding": enc,
        "size": os.path.getsize(path),
        "total_lines": total,
        "start_line": window_start,
        "end_line": window_start + len(window) - 1 if window else None,
        "returned_lines": len(out_lines),
        "truncated": truncated or len(window) > len(out_lines),
        "content": content,
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)