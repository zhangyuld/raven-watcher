#!/usr/bin/env python3
"""按主键关联两张表：merge（VLOOKUP 式把右表的列带到左表）或 reconcile（对账）。

入参（JSON）：
  left_path / right_path              必填，两张表路径（相对路径解析到 渡鸦工作目录）
  left_key / right_key                必填，两表用来匹配的主键列（列名或列标）
  left_sheet / right_sheet            可选，工作表名，默认第一个
  left_header_row / right_header_row  可选，表头行号（从 1 数），不传自动探测
  mode        可选，merge（默认）/ reconcile（对账，找出多出与缺失的主键）
  bring       merge：从右表带哪些列（列名数组）；不传则带右表除主键外的全部列
  left_value / right_value  reconcile：要逐键比对的数值列（如两边各自的金额）
  out_path    可选，结果保存路径；不传存到工作空间（merge→源名_关联.xlsx，reconcile→源名_对账.xlsx）

出参（JSON，merge）：ok, mode, left_rows, right_rows, matched, unmatched,
  right_dup_keys, brought_columns, out_path, warn
出参（JSON，reconcile）：ok, mode, left_rows, right_rows, only_left, only_right,
  both, only_left_keys, only_right_keys, mismatch_count, mismatches, out_path, warn
"""
from raven_runtime import cli, result_entry, workspace
import json
import sys

import table_io
import write_spreadsheet as ws

SAMPLE = 50  # 返回给模型的样例键 / 差异条数上限（完整清单在导出的表里）


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def round_out(n):
    if n is None:
        return None
    n = round(n, 2)
    return int(n) if float(n).is_integer() else n


def cell(row, idx):
    return row[idx] if idx is not None and idx < len(row) else ""


def key_of(row, idx):
    return (str(row[idx]) if idx < len(row) else "").strip()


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


def load(path_key, sheet_key, header_key, args):
    path = table_io.resolve_path(args.get(path_key))
    if not path.is_file():
        fail(f"文件不存在: {path or f'({path_key} 为空)'}")
    sheet = str(args.get(sheet_key) or "").strip()
    try:
        rows = table_io.read_all(path, sheet)
    except ValueError as e:
        fail(str(e))
    hr = args.get(header_key)
    if hr is not None:
        try:
            hi = int(hr) - 1
        except (TypeError, ValueError):
            fail(f"{header_key} 必须是行号数字（从 1 数起）")
        if not 0 <= hi < len(rows):
            fail(f"{header_key}={hr} 超出范围（表共 {len(rows)} 行）")
    else:
        hi, _ = table_io.find_header(rows)
    headers = rows[hi] if rows else []
    data = rows[hi + 1:]
    return path, sheet, hi, headers, data


def do_merge(args, lpath, lheaders, ldata, lkey, rheaders, rdata, rkey, rcolmap):
    if args.get("bring"):
        bring_idx = []
        for c in table_io.as_list(args.get("bring")):
            idx = table_io.resolve_column(rcolmap, c, len(rheaders))
            if idx is None:
                fail(f"bring 里找不到这一列: {c}（右表列: {table_io.cols_preview(rheaders)}）")
            bring_idx.append(idx)
    else:
        bring_idx = [i for i in range(len(rheaders)) if i != rkey]
    bring_labels = [str(rheaders[i]).strip() or table_io.column_letter(i) for i in bring_idx]

    rindex, dup = {}, 0
    for row in rdata:
        k = key_of(row, rkey)
        if k == "":
            continue
        if k in rindex:
            dup += 1
        else:
            rindex[k] = row

    out_rows = [list(lheaders) + bring_labels]
    matched = unmatched = 0
    for row in ldata:
        rrow = rindex.get(key_of(row, lkey))
        if rrow is not None:
            matched += 1
            extra = [cell(rrow, i) for i in bring_idx]
        else:
            unmatched += 1
            extra = ["" for _ in bring_idx]
        out_rows.append(list(row) + extra)

    out_path = ws.resolve_path(args["out_path"]) if args.get("out_path") \
        else table_io.resolve_path(f"{lpath.stem}_关联.xlsx")
    write_out(out_path, "关联结果", out_rows)

    warn = ""
    if dup:
        warn = f"右表有 {dup} 个重复主键，关联时只取第一条"
    if unmatched:
        warn = (warn + "；" if warn else "") + f"左表有 {unmatched} 行在右表没匹配到，带过来的列留空"
    print(json.dumps({
        "ok": True, "mode": "merge",
        "left_rows": len(ldata), "right_rows": len(rdata),
        "matched": matched, "unmatched": unmatched, "right_dup_keys": dup,
        "brought_columns": bring_labels,
        "out_path": str(out_path), "warn": warn,
    }, ensure_ascii=False, default=str))


def do_reconcile(args, lpath, lheaders, ldata, lkey, lcolmap, rheaders, rdata, rkey, rcolmap):
    lval = rval = None
    if args.get("left_value") not in (None, ""):
        lval = table_io.resolve_column(lcolmap, args.get("left_value"), len(lheaders))
        if lval is None:
            fail(f"left_value 找不到这一列: {args.get('left_value')}（左表列: {table_io.cols_preview(lheaders)}）")
    if args.get("right_value") not in (None, ""):
        rval = table_io.resolve_column(rcolmap, args.get("right_value"), len(rheaders))
        if rval is None:
            fail(f"right_value 找不到这一列: {args.get('right_value')}（右表列: {table_io.cols_preview(rheaders)}）")
    compare = lval is not None and rval is not None

    lmap, rmap = {}, {}
    for row in ldata:
        k = key_of(row, lkey)
        if k != "":
            lmap.setdefault(k, row)
    for row in rdata:
        k = key_of(row, rkey)
        if k != "":
            rmap.setdefault(k, row)

    only_left = [k for k in lmap if k not in rmap]
    only_right = [k for k in rmap if k not in lmap]
    both = [k for k in lmap if k in rmap]

    mismatches = []
    if compare:
        for k in both:
            la, rb = cell(lmap[k], lval), cell(rmap[k], rval)
            a, b = table_io.to_number(la), table_io.to_number(rb)
            if a is not None and b is not None:
                if abs(a - b) > 1e-9:
                    mismatches.append({"key": k, "left": round_out(a), "right": round_out(b), "diff": round_out(a - b)})
            elif str(la).strip() != str(rb).strip():
                mismatches.append({"key": k, "left": la, "right": rb, "diff": None})
    mis_keys = {m["key"] for m in mismatches}

    header = ["主键", "状态"] + (["左值", "右值", "差异"] if compare else [])
    out_rows = [header]
    for k in only_left:
        out_rows.append([k, "仅左表"] + ([cell(lmap[k], lval), "", ""] if compare else []))
    for k in only_right:
        out_rows.append([k, "仅右表"] + (["", cell(rmap[k], rval), ""] if compare else []))
    for k in both:
        status = "双方不一致" if k in mis_keys else "双方一致"
        if compare:
            a, b = table_io.to_number(cell(lmap[k], lval)), table_io.to_number(cell(rmap[k], rval))
            diff = round_out(a - b) if (a is not None and b is not None) else ""
            out_rows.append([k, status, cell(lmap[k], lval), cell(rmap[k], rval), diff])
        else:
            out_rows.append([k, status])

    out_path = ws.resolve_path(args["out_path"]) if args.get("out_path") \
        else table_io.resolve_path(f"{lpath.stem}_对账.xlsx")
    write_out(out_path, "对账结果", out_rows)

    warn = "两表主键完全一致" if not only_left and not only_right and not mismatches else ""
    print(json.dumps({
        "ok": True, "mode": "reconcile",
        "left_rows": len(ldata), "right_rows": len(rdata),
        "only_left": len(only_left), "only_right": len(only_right), "both": len(both),
        "only_left_keys": only_left[:SAMPLE], "only_right_keys": only_right[:SAMPLE],
        "mismatch_count": len(mismatches), "mismatches": mismatches[:SAMPLE],
        "out_path": str(out_path), "warn": warn,
    }, ensure_ascii=False, default=str))


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")

    mode = str(args.get("mode") or "merge").strip().lower()
    if mode not in ("merge", "reconcile"):
        fail("mode 只能是 merge 或 reconcile")

    lpath, _lsheet, _lhi, lheaders, ldata = load("left_path", "left_sheet", "left_header_row", args)
    _rpath, _rsheet, _rhi, rheaders, rdata = load("right_path", "right_sheet", "right_header_row", args)
    lcolmap = table_io.build_colmap(lheaders)
    rcolmap = table_io.build_colmap(rheaders)

    lkey = table_io.resolve_column(lcolmap, args.get("left_key"), len(lheaders))
    if lkey is None:
        fail(f"left_key 找不到这一列: {args.get('left_key')}（左表列: {table_io.cols_preview(lheaders)}）")
    rkey = table_io.resolve_column(rcolmap, args.get("right_key"), len(rheaders))
    if rkey is None:
        fail(f"right_key 找不到这一列: {args.get('right_key')}（右表列: {table_io.cols_preview(rheaders)}）")

    if mode == "merge":
        do_merge(args, lpath, lheaders, ldata, lkey, rheaders, rdata, rkey, rcolmap)
    else:
        do_reconcile(args, lpath, lheaders, ldata, lkey, lcolmap, rheaders, rdata, rkey, rcolmap)


if __name__ == "__main__":
    cli(main)



