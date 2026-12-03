#!/usr/bin/env python3
"""读取 xlsx / xls / csv 表格，结果以 JSON 输出。支持 offset+limit 分段读取。"""
from raven_runtime import cli, result_entry, workspace
import csv
import json
import sys
from pathlib import Path

import pydeps_boot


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


def read_csv(path, limit, offset):
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with path.open("r", encoding=encoding, newline="") as fh:
                rows = list(csv.reader(fh))
            return "csv", [{"name": path.stem or "Sheet1", "rows": rows[offset:offset + limit], "total_rows": len(rows)}]
        except UnicodeError:
            continue
    fail("无法用 utf-8 或 gb18030 解码这个 CSV")


def read_xlsx(path, sheet, limit, offset):
    load_workbook = pydeps_boot.ensure("openpyxl").load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    names = [sheet] if sheet else wb.sheetnames
    out = []
    for name in names:
        if name not in wb.sheetnames:
            fail(f"工作表不存在: {name}")
        ws = wb[name]
        # 部分导出工具把 dimension 写成只有 A 列。只读模式会按这个范围截断，读之前清掉。
        if hasattr(ws, "reset_dimensions"):
            ws.reset_dimensions()
        rows = []
        total = 0
        for row in ws.iter_rows(values_only=True):
            total += 1
            if total > offset and len(rows) < limit:
                rows.append(["" if v is None else v for v in row])
        out.append({"name": name, "rows": rows, "total_rows": total})
    return "xlsx", out


def read_xls(path, sheet, limit, offset):
    xlrd = pydeps_boot.ensure("xlrd")
    book = xlrd.open_workbook(path)
    names = [sheet] if sheet else book.sheet_names()
    out = []
    for name in names:
        try:
            ws = book.sheet_by_name(name)
        except xlrd.XLRDError:
            fail(f"工作表不存在: {name}")
        total = ws.nrows
        rows = []
        for i in range(offset, min(total, offset + limit)):
            rows.append([ws.cell_value(i, j) for j in range(ws.ncols)])
        out.append({"name": name, "rows": rows, "total_rows": total})
    return "xls", out


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    path = resolve_path(args.get("path"))
    if not path.is_file():
        fail(f"文件不存在: {path or '(path 为空)'}")
    sheet = str(args.get("sheet") or "").strip()
    try:
        limit = int(args.get("limit") or 200)
    except (TypeError, ValueError):
        limit = 200
    limit = max(1, min(limit, 2000))
    try:
        offset = int(args.get("offset") or 0)
    except (TypeError, ValueError):
        offset = 0
    offset = max(0, offset)
    ext = path.suffix.lower()
    if ext == ".csv":
        kind, sheets = read_csv(path, limit, offset)
    elif ext == ".xlsx":
        kind, sheets = read_xlsx(path, sheet, limit, offset)
    elif ext == ".xls":
        kind, sheets = read_xls(path, sheet, limit, offset)
    else:
        fail("只支持 .xlsx、.xls、.csv")
    print(json.dumps({
        "ok": True,
        "path": str(path),
        "format": kind,
        "offset": offset,
        "truncated": any(s["total_rows"] > offset + len(s["rows"]) for s in sheets),
        "sheets": sheets,
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)