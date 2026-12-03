#!/usr/bin/env python3
"""探测表格结构：找表头行、判断每列类型、统计非空数，给后续统计/读取当参考。

面对一张陌生表格，先调这个工具看结构（哪一行是表头、每列是什么类型、
有多少空值），再决定用 calc_table 怎么聚合、read_spreadsheet 怎么读，
避免整表翻页盲读。

入参（JSON）：
  path   必填，表格路径；相对路径解析到工作空间 渡鸦工作目录
  sheet  可选，工作表名，默认第一个
  sample 可选，预览数据行数，默认 5，最多 20

出参（JSON）：
  ok, path, sheet, total_rows, header_row, columns, preview
  columns 每项: {name: 列名, letter: Excel列标, type: number|text|date|mixed|empty,
                non_empty: 非空数, empty: 空数, examples: 最多 3 个示例值}
  preview: 表头之后的前 sample 行原始数据

本地调试：
  echo '{"path":"样例.xlsx"}' | python3 -X utf8 probe_table.py
"""
from raven_runtime import cli, result_entry, workspace
import datetime
import json
import re
import sys

import table_io


MAX_SCAN = 300  # 类型判断最多扫前 300 行数据


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


DATE_RE = re.compile(r"^\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}日?$")


def cell_type(values):
    """对一列（前 MAX_SCAN 行）判类型：date / number / text / mixed / empty。"""
    non_empty = [v for v in values if str(v).strip() != ""]
    if not non_empty:
        return "empty"
    dates = sum(1 for v in non_empty
                if isinstance(v, (datetime.datetime, datetime.date))
                or DATE_RE.match(str(v).strip()))
    if dates == len(non_empty):
        return "date"
    nums = sum(1 for v in non_empty if table_io.to_number(v) is not None)
    if nums == len(non_empty):
        return "number"
    if nums >= len(non_empty) * 0.8:
        return "number"  # 个别文本混入（如合计行备注），仍按数字列对待
    if nums > 0:
        return "mixed"
    return "text"


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    path = table_io.resolve_path(args.get("path"))
    if not path.is_file():
        fail(f"文件不存在: {path or '(path 为空)'}")
    sheet = str(args.get("sheet") or "").strip()
    try:
        sample = int(args.get("sample") or 5)
    except (TypeError, ValueError):
        sample = 5
    sample = max(0, min(sample, 20))

    try:
        rows = table_io.read_all(path, sheet)
    except ValueError as e:
        fail(str(e))
    if not rows:
        fail("这个表是空的")
    hi, headers = table_io.find_header(rows)
    data = rows[hi + 1:]

    ncols = max([len(r) for r in rows[:hi + 1 + MAX_SCAN]], default=0)
    columns = []
    for c in range(ncols):
        name = str(headers[c]).strip() if c < len(headers) else ""
        col_vals = [r[c] if c < len(r) else "" for r in data[:MAX_SCAN]]
        non_empty = [v for v in col_vals if str(v).strip() != ""]
        examples = []
        for v in non_empty[:3]:
            s = str(v).strip()
            examples.append(s if len(s) <= 20 else s[:19] + "…")
        columns.append({
            "name": name or "(未命名)",
            "letter": table_io.column_letter(c),
            "type": cell_type(col_vals),
            "non_empty": len(non_empty),
            "empty": len(col_vals) - len(non_empty),
            "examples": examples,
        })

    print(json.dumps({
        "ok": True,
        "path": str(path),
        "sheet": sheet or "(第一个工作表)",
        "total_rows": len(rows),
        "header_row": hi + 1,
        "columns": columns,
        "preview": [["" if v is None else v for v in r] for r in data[:sample]],
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)
