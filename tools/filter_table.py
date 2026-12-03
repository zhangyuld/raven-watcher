#!/usr/bin/env python3
"""筛选表格：按条件挑出符合的行，另存为新表（保留所有列，不做聚合）。

入参（JSON）：
  path        必填，源表格路径；相对路径解析到工作空间 渡鸦工作目录
  where       必填，过滤条件列表（全部满足才保留），
              如 [{"column":"金额","op":"gt","value":100}]，
              op 支持 eq / ne / contains / gt / gte / lt / lte / not_empty
  columns     可选，只保留这些列（列名或列标数组），不传则保留所有列
  out_path    可选，结果保存路径；不传则存到工作空间，文件名为「源名_筛选.xlsx」
  out_sheet   可选，结果工作表名，默认「筛选结果」（csv 忽略）
  sheet       可选，源工作表名，默认第一个
  header_row  可选，表头行号（从 1 数），不传自动探测
  limit       可选，最多写出多少行（保护上限），默认 100000

出参（JSON）：
  ok, path, sheet, header_row, matched, written, out_path, out_sheet, truncated, warn
"""
from raven_runtime import cli, result_entry, workspace
import json
import sys

import table_io
import write_spreadsheet as ws


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def write_out(path, sheet, rows):
    """按 out_path 后缀写出，复用 write_spreadsheet 的写入实现。"""
    ext = path.suffix.lower()
    if ext == ".csv":
        ws.write_csv(path, rows)
    elif ext == ".xlsx":
        ws.write_xlsx(path, sheet, rows)
    elif ext == ".xls":
        ws.write_xls(path, sheet, rows)
    else:
        fail("out_path 必须以 .xlsx、.xls 或 .csv 结尾")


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

    conds = table_io.as_list(args.get("where"))
    if not conds:
        fail("where 不能为空：请给出至少一个筛选条件")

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

    try:
        preds = table_io.build_where(conds, colmap, headers)
    except ValueError as e:
        fail(str(e))

    keep_idx = None
    if args.get("columns"):
        keep_idx = []
        for c in table_io.as_list(args.get("columns")):
            idx = table_io.resolve_column(colmap, c, len(headers))
            if idx is None:
                fail(f"columns 里找不到这一列: {c}（现有列: {table_io.cols_preview(headers)}）")
            keep_idx.append(idx)

    try:
        limit = int(args.get("limit") or 100000)
    except (TypeError, ValueError):
        fail("limit 必须是数字")
    limit = max(1, limit)

    def project(row):
        if keep_idx is None:
            return list(row)
        return [row[i] if i < len(row) else "" for i in keep_idx]

    out_header = project(headers)
    out_data = []
    matched = 0
    truncated = False
    for row in data:
        if all(p(row) for p in preds):
            matched += 1
            if len(out_data) < limit:
                out_data.append(project(row))
            else:
                truncated = True

    out_sheet = str(args.get("out_sheet") or "筛选结果").strip() or "筛选结果"
    if args.get("out_path"):
        out_path = ws.resolve_path(args.get("out_path"))
    else:
        out_path = table_io.resolve_path(f"{path.stem}_筛选{path.suffix or '.xlsx'}")
    write_out(out_path, out_sheet, [out_header] + out_data)

    warn = ""
    if truncated:
        warn = f"命中 {matched} 行，超过 limit={limit}，只写出前 {limit} 行"

    print(json.dumps({
        "ok": True,
        "path": str(path),
        "sheet": sheet or "(第一个工作表)",
        "header_row": hi + 1,
        "matched": matched,
        "written": len(out_data),
        "out_path": str(out_path),
        "out_sheet": out_sheet,
        "truncated": truncated,
        "warn": warn,
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)
