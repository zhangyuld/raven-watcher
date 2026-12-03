#!/usr/bin/env python3
"""查重 / 去重：按指定列（不给则整行）找出重复行，报告或另存去重后的表。

入参（JSON）：
  path        必填，表格路径；相对路径解析到工作空间 渡鸦工作目录
  keys        可选，判定重复看哪些列（列名/列标数组）；不传则按整行判重
  mode        可选，remove（默认，每组保留一条、导出去重表）/ report（只报告重复，不写文件）
  keep        remove：保留每组的 first（默认）还是 last
  out_path    可选，remove 的结果保存路径；不传存到工作空间「源名_去重.xlsx」
  sheet       可选，工作表名，默认第一个
  header_row  可选，表头行号（从 1 数），不传自动探测

出参（JSON，report）：ok, mode, total_rows, header_row, keys, duplicate_group_count,
  duplicate_row_count, groups（样例，含 key/count/rows 原始行号）, warn
出参（JSON，remove）：ok, mode, total_rows, header_row, keys, kept, removed,
  duplicate_group_count, out_path, warn
"""
from raven_runtime import cli, result_entry, workspace
import json
import sys

import table_io
import write_spreadsheet as ws

SAMPLE = 50   # report 模式返回的重复组样例上限
ROW_SAMPLE = 20  # 每组返回的原始行号上限


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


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

    mode = str(args.get("mode") or "remove").strip().lower()
    if mode not in ("remove", "report"):
        fail("mode 只能是 remove 或 report")
    keep = str(args.get("keep") or "first").strip().lower()
    if keep not in ("first", "last"):
        fail("keep 只能是 first 或 last")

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

    key_idx = None
    key_labels = "整行"
    if args.get("keys"):
        key_idx = []
        for c in table_io.as_list(args.get("keys")):
            idx = table_io.resolve_column(colmap, c, len(headers))
            if idx is None:
                fail(f"keys 里找不到这一列: {c}（现有列: {table_io.cols_preview(headers)}）")
            key_idx.append(idx)
        key_labels = "、".join(str(headers[i]).strip() or table_io.column_letter(i) for i in key_idx)

    width = len(headers) or max((len(r) for r in data), default=0)

    def make_key(row):
        if key_idx is None:
            return tuple(str(row[j]).strip() if j < len(row) else "" for j in range(width))
        return tuple(str(row[i]).strip() if i < len(row) else "" for i in key_idx)

    groups = {}  # key -> [0-based 位置]
    order = []
    for i, row in enumerate(data):
        k = make_key(row)
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(i)

    dup_keys = [k for k in order if len(groups[k]) > 1]
    dup_group_count = len(dup_keys)
    dup_row_count = sum(len(groups[k]) for k in dup_keys)

    if mode == "report":
        sample = []
        for k in dup_keys[:SAMPLE]:
            positions = groups[k]
            sample.append({
                "key": " | ".join(k) if key_idx is not None else " | ".join(k[:6]),
                "count": len(positions),
                "rows": [hi + 2 + p for p in positions[:ROW_SAMPLE]],
            })
        warn = "没有发现重复行" if dup_group_count == 0 else ""
        print(json.dumps({
            "ok": True, "mode": "report",
            "total_rows": total_rows, "header_row": hi + 1, "keys": key_labels,
            "duplicate_group_count": dup_group_count,
            "duplicate_row_count": dup_row_count,
            "groups": sample,
            "warn": warn,
        }, ensure_ascii=False, default=str))
        return

    keep_pos = set()
    for k in order:
        positions = groups[k]
        keep_pos.add(positions[0] if keep == "first" else positions[-1])
    out_rows = [list(headers)]
    for i, row in enumerate(data):
        if i in keep_pos:
            out_rows.append(list(row))
    kept = len(out_rows) - 1
    removed = len(data) - kept

    out_path = ws.resolve_path(args["out_path"]) if args.get("out_path") \
        else table_io.resolve_path(f"{path.stem}_去重.xlsx")
    write_out(out_path, "去重结果", out_rows)

    warn = "没有发现重复行，导出的表与原表内容一致" if removed == 0 else ""
    print(json.dumps({
        "ok": True, "mode": "remove",
        "total_rows": total_rows, "header_row": hi + 1, "keys": key_labels,
        "kept": kept, "removed": removed,
        "duplicate_group_count": dup_group_count,
        "out_path": str(out_path), "warn": warn,
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)
