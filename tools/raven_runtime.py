"""Raven authoring helpers and compatibility for reviewed printed-result scripts."""
from __future__ import annotations

import contextlib
import functools
import io
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable


def workspace() -> Path:
    """Use the workspace supplied by the desktop backend."""
    value = os.environ.get("RAVEN_WORKSPACE")
    if not value:
        raise ValueError("未提供渡鸦工作目录，请通过应用运行工具")
    return Path(value).resolve()


class ResultBuffer(io.StringIO):
    """Bound legacy output before parsing the final JSON."""
    def write(self, text: str) -> int:
        if self.tell() + len(text) > 256000:
            raise ValueError("工具结果过大，请分页或缩小查询范围")
        return super().write(text)


def result_entry(function: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Expose main(params) while gradually migrating legacy print-based helpers."""
    @functools.wraps(function)
    def invoke(params: dict[str, Any]) -> dict[str, Any]:
        """Normalize one result and legacy exit codes."""
        if not isinstance(params, dict):
            raise ValueError("工具参数必须为 JSON 对象")
        output = ResultBuffer()
        with contextlib.redirect_stdout(output):
            try:
                result = function(params)
            except SystemExit as error:
                if not output.getvalue():
                    raise ValueError("工具提前退出") from error
                result = None
        if output.getvalue().strip():
            result = json.loads(output.getvalue())
        if not isinstance(result, dict):
            raise ValueError("工具必须返回 JSON 对象")
        if result.get("ok") is False or result.get("error"):
            raise ValueError(str(result.get("error") or result.get("stderr") or "工具执行失败")[:1200])
        return result
    return invoke


def cli(function: Callable[[dict[str, Any]], Any]) -> None:
    """Read bounded stdin and write exactly one JSON object to stdout."""
    try:
        raw = sys.stdin.buffer.read(262145)
        if len(raw) > 262144:
            raise ValueError("工具输入超过 256KB")
        result = function(json.loads(raw.decode("utf-8")))
        sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, allow_nan=False, default=str).encode("utf-8"))
    except Exception as error:
        sys.stdout.buffer.write(json.dumps({"ok": False, "error": str(error)[:1200]}, ensure_ascii=False).encode("utf-8"))
        raise SystemExit(1)
