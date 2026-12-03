#!/usr/bin/env python3
"""清洗表格：去空格、文本数字转数值、统一日期、删空行空列，另存为干净的新表。

入参（JSON）：
  path        必填，源表格路径；相对路径解析到工作空间 渡鸦工作目录
  sheet       可选，工作表名，默认第一个
  header_row  可选，表头行号（从 1 数），不传自动探测
  trim        可选 bool，默认 true —— 去掉每个单元格首尾空格（含全角空格）
  to_number   可选 bool，默认 true —— 把「看起来就是数字」的文本保守地转成数值
                （去千分位/货币符；但身份证、卡号、编号 007 这类保持文本不动）
  date_columns 可选，列名/列标数组，把这些列的日期统一成 YYYY-MM-DD
  drop_empty_rows 可选 bool，默认 true —— 删掉整行皆空的行
  drop_empty_cols 可选 bool，默认 false —— 删掉表头与数据都空的整列
  out_path    可选，结果保存路径；不传存到工作空间「源名_清洗.xlsx」
  out_sheet   可选，结果工作表名，默认「清洗结果」（csv 忽略）

出参（JSON）：ok, path, out_path, out_sheet, header_row, total_rows, rows_written,
  cols_written, trimmed_cells, numbers_converted, dates_normalized,
  dropped_rows, dropped_cols, warn
"""
from raven_runtime import cli, result_entry, workspace
import json
import sys

import table_io
import write_spreadsheet as ws

_WS = " \t\r\n\x0b\x0c　\xa0"       # 含全角空格、不间断空格
_CURRENCY = " ￥$¥€£"


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def as_bool(v, default):
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "y", "是", "对")


def write_out(path, sheet, rows):
    ext = path.suffix.lower()
    if ext == ".csv":
        ws.write_csv(path, rows)
    elif ext == ".xlsx":
        ws.write_xlsx(path, sheet, rows)
    elif ext == ".xls":
        ws.write_xls(path, sheet, rows)
    else:
        fail("out_path 必须以 .xlsx、.xls 或 .csv 结尾")


def to_num_conservative(raw):
    """只在「明显就是一个数」时才转，避免毁掉编号/身份证/百分比。转不了返回 None。"""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s or "%" in s or "％" in s:
        return None
    if s[:1] in "(（":                      # 会计括号负数，保持文本
        return None
    core = s.replace(",", "").replace("，", "")
    prev = None
    while prev != core:                     # 反复剥货币符
        prev = core
        core = core.strip(_CURRENCY)
    core = core.strip()
    if not core:
        return None
    body = core[1:] if core[:1] in "+-" else core
    if len(body) > 1 and body[0] == "0" and not body.startswith("0."):
        return None                         # 前导零编号（007、0123）保持文本
    digits = body.replace(".", "")
    if not digits.isdigit() or len(digits) > 15:
        return None                         # 非纯数字，或超 15 位（保精度）不转
    try:
        n = float(core)
    except ValueError:
        return None
    return int(n) if n.is_integer() else n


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

    trim = as_bool(args.get("trim"), True)
    to_number = as_bool(args.get("to_number"), True)
    drop_rows = as_bool(args.get("drop_empty_rows"), True)
    drop_cols = as_bool(args.get("drop_empty_cols"), False)

    try:
        rows = table_io.read_all(path, sheet)
    except ValueError as e:
        fail(str(e))
    total_rows = len(rows)

    header_row = args.get("header_row")
    if header_row is not None:
        try:
            hi = int(header_row) - 1
        except (TypeError, ValueError):
            fail("header_row 必须是行号数字（从 1 数起）")
        if not 0 <= hi < total_rows:
            fail(f"header_row={header_row} 超出范围（表共 {total_rows} 行）")
    else:
        hi, _ = table_io.find_header(rows)
    headers = rows[hi] if rows else []
    data = rows[hi + 1:]
    colmap = table_io.build_colmap(headers)

    date_cols = set()
    for c in table_io.as_list(args.get("date_columns")):
        idx = table_io.resolve_column(colmap, c, len(headers))
        if idx is None:
            fail(f"date_columns 里找不到这一列: {c}（现有列: {table_io.cols_preview(headers)}）")
        date_cols.add(idx)

    width = len(headers)
    for r in data:
        width = max(width, len(r))

    def pad(row):
        return [row[j] if j < len(row) else "" for j in range(width)]

    trimmed = [0]

    def do_trim(v):
        if trim and isinstance(v, str):
            t = v.strip(_WS)
            if t != v:
                trimmed[0] += 1
            return t
        return v

    out_header = [do_trim(v) for v in pad(headers)]

    numbers = dates = 0
    bad_date = False
    out_data = []
    for row in data:
        cells = [do_trim(v) for v in pad(row)]
        for j in range(width):
            if j in date_cols:
                d = table_io.parse_date(cells[j])
                if d is not None:
                    norm = f"{d.year}-{d.month:02d}-{d.day:02d}"
                    if norm != cells[j]:
                        dates += 1
                    cells[j] = norm
                elif str(cells[j]).strip() != "":
                    bad_date = True
                continue
            if to_number:
                n = to_num_conservative(cells[j])
                if n is not None:
                    cells[j] = n
                    numbers += 1
        out_data.append(cells)

    dropped_rows = 0
    if drop_rows:
        kept = []
        for row in out_data:
            if any(str(c).strip() != "" for c in row):
                kept.append(row)
            else:
                dropped_rows += 1
        out_data = kept

    dropped_cols = 0
    keep_cols = list(range(width))
    if drop_cols:
        keep_cols = []
        for j in range(width):
            header_blank = str(out_header[j]).strip() == ""
            data_blank = all(str(row[j]).strip() == "" for row in out_data)
            if header_blank and data_blank:
                dropped_cols += 1
            else:
                keep_cols.append(j)

    def project(row):
        return [row[j] for j in keep_cols]

    out_rows = [project(out_header)] + [project(row) for row in out_data]

    out_sheet = str(args.get("out_sheet") or "清洗结果").strip() or "清洗结果"
    out_path = ws.resolve_path(args["out_path"]) if args.get("out_path") \
        else table_io.resolve_path(f"{path.stem}_清洗.xlsx")
    write_out(out_path, out_sheet, out_rows)

    warn_parts = []
    if date_cols and bad_date:
        warn_parts.append("部分日期无法识别，已按原值保留")
    if not any([trimmed[0], numbers, dates, dropped_rows, dropped_cols]):
        warn_parts.append("没有需要清洗的内容，导出的表与原表基本一致")
    print(json.dumps({
        "ok": True,
        "path": str(path),
        "out_path": str(out_path),
        "out_sheet": out_sheet,
        "header_row": hi + 1,
        "total_rows": total_rows,
        "rows_written": len(out_rows),
        "cols_written": len(keep_cols),
        "trimmed_cells": trimmed[0],
        "numbers_converted": numbers,
        "dates_normalized": dates,
        "dropped_rows": dropped_rows,
        "dropped_cols": dropped_cols,
        "warn": "；".join(warn_parts),
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)
