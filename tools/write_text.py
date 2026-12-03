#!/usr/bin/env python3
"""把文本原样写入本地文件：txt、md、html、js、css、py、json 等任意文本/代码文件。

与 write_document（Word 文档）不同，本工具不做任何段落处理，内容逐字写入，
缩进、空行、特殊符号原样保留，适合写代码与配置文件。
mode=overwrite（默认）覆盖写入；mode=append 追加到文件末尾（旧内容末尾没有
换行时自动补一个，避免两段首尾粘连；文件不存在则新建）。长内容建议分多次
调用追加。每次写完都会把文件读回来逐字校验，不一致时明确报错。

本地调试样例：
echo '{"path": "app.js", "text": "console.log(1)\\n"}' | python3 -X utf8 write_text.py
echo '{"path": "app.js", "text": "console.log(2)\\n", "mode": "append"}' | python3 -X utf8 write_text.py
"""
from raven_runtime import cli, result_entry, workspace
import json
import sys
from pathlib import Path


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def resolve_path(raw):
    """~ 与绝对路径原样返回；相对路径解析到工作空间 渡鸦工作目录。"""
    p = Path(str(raw or "").strip())
    if not str(p):
        return p
    if p.is_absolute() or str(p).startswith("~"):
        return p.expanduser()
    return workspace() / p


def decode_text(raw):
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeError:
            continue
    return raw.decode("utf-8", "replace")


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    mode = str(args.get("mode") or "overwrite").strip().lower()
    if mode not in ("overwrite", "append"):
        fail("mode 只能是 overwrite 或 append")
    path = resolve_path(args.get("path"))
    if not path.name:
        fail("path 不能为空")
    # 统一换行为 \n，防止写出的文件混入 \r\n
    text = str(args.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        fail("text 不能为空")
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode == "append":
        old = decode_text(path.read_bytes()) if path.exists() else ""
        if old and not old.endswith("\n"):
            old += "\n"
        final = old + text
    else:
        final = text
    path.write_text(final, encoding="utf-8", newline="\n")
    actual = decode_text(path.read_bytes())
    if actual != final:
        fail(
            "写入后校验失败：文件内容与传入内容不一致"
            f"（期望 {len(final)} 字，读回 {len(actual)} 字），"
            "文件可能被截断，请重试或分多次追加写入"
        )
    out = {
        "ok": True,
        "path": str(path),
        "mode": mode,
        "lines": final.count("\n"),
        "chars": len(final),
        "verified": True,
    }
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    cli(main)
