#!/usr/bin/env python3
"""把 JSON 行数据写入 xlsx / xls / csv。

mode=overwrite（默认）覆盖写入；mode=append 追加到已有表末尾
（xlsx 追加到目标工作表最后一行之后、csv 追加到文件末尾、
新文件或不存在的工作表直接整块写入；老格式 .xls 不支持追加）。
"""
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


def as_rows(value):
    if not isinstance(value, list) or not value:
        fail("rows 必须是非空的二维数组")
    rows = []
    for row in value:
        if not isinstance(row, list):
            fail("rows 的每一项都必须是数组")
        rows.append(row)
    return rows


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows(rows)


def write_xlsx(path, sheet, rows):
    openpyxl = pydeps_boot.ensure("openpyxl")
    Workbook = openpyxl.Workbook
    load_workbook = openpyxl.load_workbook
    if path.exists():
        wb = load_workbook(path)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        wb.active.title = sheet
    if sheet in wb.sheetnames:
        ws = wb[sheet]
        ws.delete_rows(1, ws.max_row or 1)
    else:
        ws = wb.create_sheet(sheet)
    for row in rows:
        ws.append(["" if cell is None else cell for cell in row])
    default = wb["Sheet"] if "Sheet" in wb.sheetnames else None
    if default is not None and default.title != sheet and default.max_row == 1 and default["A1"].value is None and len(wb.sheetnames) > 1:
        del wb[default.title]
    wb.save(path)


def write_xls(path, sheet, rows):
    xlwt = pydeps_boot.ensure("xlwt")
    path.parent.mkdir(parents=True, exist_ok=True)
    book = xlwt.Workbook(encoding="utf-8")
    ws = book.add_sheet(sheet[:31] or "Sheet1")
    width = max((len(row) for row in rows), default=0)
    for i, row in enumerate(rows):
        for j in range(width):
            value = row[j] if j < len(row) and row[j] is not None else ""
            ws.write(i, j, value)
    book.save(str(path))


def append_xlsx(path, sheet, rows):
    load_workbook = pydeps_boot.ensure("openpyxl").load_workbook
    if not path.exists():
        return write_xlsx(path, sheet, rows)
    wb = load_workbook(path)
    if sheet in wb.sheetnames:
        ws = wb[sheet]
    else:
        ws = wb.create_sheet(sheet)
    # 找真实最后一行：从 max_row 往回扫，跳过带样式但没有内容的行
    last = 0
    maxc = ws.max_column or 1
    for r in range(ws.max_row or 1, 0, -1):
        if any(ws.cell(r, c).value not in (None, "") for c in range(1, maxc + 1)):
            last = r
            break
    for row in rows:
        last += 1
        for c, v in enumerate(row, start=1):
            ws.cell(last, c, "" if v is None else v)
    wb.save(path)


def append_csv(path, rows):
    if not path.exists():
        return write_csv(path, rows)
    # 补末尾换行，避免上一行和追加的第一行粘在一起
    with path.open("rb+") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        if size:
            fh.seek(size - 1)
            if fh.read(1) != b"\n":
                fh.write(b"\r\n")
    # 追加必须用 utf-8：utf-8-sig 在追加模式下会把 BOM 写进文件中间
    with path.open("a", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows(rows)


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    path = resolve_path(args.get("path"))
    if path.suffix.lower() not in {".xlsx", ".xls", ".csv"}:
        fail("path 必须带 .xlsx、.xls 或 .csv 后缀")
    rows = as_rows(args.get("rows"))
    sheet = str(args.get("sheet") or "Sheet1").strip() or "Sheet1"
    mode = str(args.get("mode") or "overwrite").strip().lower()
    if mode not in ("overwrite", "append"):
        fail("mode 只能是 overwrite 或 append")
    ext = path.suffix.lower()
    if mode == "append":
        if ext == ".xls":
            fail("老格式 .xls 不支持追加，请改用 .xlsx 或另存一个新文件")
        if ext == ".csv":
            append_csv(path, rows)
        else:
            append_xlsx(path, sheet, rows)
    elif ext == ".csv":
        write_csv(path, rows)
    elif ext == ".xlsx":
        write_xlsx(path, sheet, rows)
    else:
        write_xls(path, sheet, rows)
    out = {
        "ok": True,
        "path": str(path),
        "format": ext.lstrip("."),
        "sheet": sheet,
        "mode": mode,
        "rows": len(rows),
    }
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    cli(main)
