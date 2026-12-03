#!/usr/bin/env python3
"""透视表 / 交叉表：按行维度 × 列维度交叉汇总一个数值（二维分类汇总）。

入参（JSON）：
  path        必填，表格路径；相对路径解析到工作空间 渡鸦工作目录
  row         必填，行维度列（列名，或 {"column":"日期","date_bucket":"month"} 按日期归桶）
  col         必填，列维度列（写法同 row）
  value       可选，被聚合的数值列；func 为 count 时可省略
  func        可选，聚合方式 sum/avg/max/min/count/distinct_count，默认 sum
  where       可选，过滤条件（写法同 calc_table）
  sheet       可选，工作表名，默认第一个
  header_row  可选，表头行号（从 1 数），不传自动探测
  out_path    可选，把透视结果连同行/列合计另存为表格

出参（JSON）：
  ok, path, sheet, total_rows, header_row, row_field, col_field, value_field, func,
  columns, rows（每行含各列值与「合计」）, col_totals, grand_total,
  row_count, col_count, truncated, warn, out_path?
"""
from raven_runtime import cli, result_entry, workspace
import json
import sys

import table_io
import write_spreadsheet as ws


MAX_ROWS = 100   # 输出行维度上限（超出按合计取前 N）
MAX_COLS = 60    # 输出列维度上限
NUMERIC = ("sum", "avg", "max", "min")


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def parse_dim(spec):
    """行/列维度：列名字符串，或 {"column","date_bucket"} 对象。返回 (column, bucket)。"""
    if isinstance(spec, dict):
        return spec.get("column"), (str(spec.get("date_bucket") or spec.get("bucket") or "").strip() or None)
    return spec, None


def aggregate(values, func):
    if func == "count":
        return float(len(values))
    if func == "distinct_count":
        return float(len({str(v).strip() for v in values if str(v).strip() != ""}))
    nums = [n for n in (table_io.to_number(v) for v in values) if n is not None]
    if not nums:
        return None
    if func == "sum":
        return float(sum(nums))
    if func == "avg":
        return sum(nums) / len(nums)
    if func == "max":
        return max(nums)
    if func == "min":
        return min(nums)
    fail(f"func 不认识: {func}（支持 sum / avg / max / min / count / distinct_count）")


def round_out(n):
    if n is None:
        return None
    n = round(n, 2)
    return int(n) if float(n).is_integer() else n


def sort_key(v):
    """输出维度排序：能转数值的按数值，否则按文本。"""
    n = table_io.to_number(v)
    return (0, n, "") if n is not None else (1, 0.0, str(v))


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

    func = str(args.get("func") or "sum").strip().lower()
    if func not in NUMERIC + ("count", "distinct_count"):
        fail(f"func 不认识: {func}（支持 sum / avg / max / min / count / distinct_count）")

    row_col, row_bucket = parse_dim(args.get("row"))
    col_col, col_bucket = parse_dim(args.get("col"))
    if not str(row_col or "").strip():
        fail("row 不能为空：请指定行维度列")
    if not str(col_col or "").strip():
        fail("col 不能为空：请指定列维度列")

    try:
        rows_all = table_io.read_all(path, sheet)
    except ValueError as e:
        fail(str(e))
    total_rows = len(rows_all)

    header_row = args.get("header_row")
    if header_row is not None:
        try:
            hi = int(header_row) - 1
        except (TypeError, ValueError):
            fail("header_row 必须是行号数字（从 1 数起）")
        if not 0 <= hi < total_rows:
            fail(f"header_row={header_row} 超出范围（表共 {total_rows} 行）")
    else:
        hi, _ = table_io.find_header(rows_all)
    headers = rows_all[hi] if rows_all else []
    data = rows_all[hi + 1:]
    colmap = table_io.build_colmap(headers)

    ridx = table_io.resolve_column(colmap, row_col, len(headers))
    if ridx is None:
        fail(f"row 找不到这一列: {row_col}（现有列: {table_io.cols_preview(headers)}）")
    cidx = table_io.resolve_column(colmap, col_col, len(headers))
    if cidx is None:
        fail(f"col 找不到这一列: {col_col}（现有列: {table_io.cols_preview(headers)}）")

    vidx = None
    value_field = ""
    if args.get("value") not in (None, ""):
        vidx = table_io.resolve_column(colmap, args.get("value"), len(headers))
        if vidx is None:
            fail(f"value 找不到这一列: {args.get('value')}（现有列: {table_io.cols_preview(headers)}）")
        value_field = str(args.get("value")).strip()
    if vidx is None and func != "count":
        fail(f"func={func} 需要指定 value 列（只有 count 可以不指定 value）")

    try:
        preds = table_io.build_where(table_io.as_list(args.get("where")), colmap, headers)
    except ValueError as e:
        fail(str(e))

    row_field = str(row_col).strip() or "行"
    col_field = str(col_col).strip() or "列"

    def dim_val(cell, bucket):
        if bucket:
            b = table_io.bucket_date(cell, bucket)
            return (b if b is not None else "(日期无法识别)"), (b is None)
        return (str(cell).strip() or "(空)"), False

    cell_vals, row_vals, col_vals, all_vals = {}, {}, {}, []
    row_keys, col_keys = [], []
    bad_date = False
    for row in data:
        if not all(p(row) for p in preds):
            continue
        rkey, rbad = dim_val(row[ridx] if ridx < len(row) else "", row_bucket)
        ckey, cbad = dim_val(row[cidx] if cidx < len(row) else "", col_bucket)
        bad_date = bad_date or rbad or cbad
        v = row[vidx] if (vidx is not None and vidx < len(row)) else ""
        if rkey not in row_vals:
            row_vals[rkey] = []
            row_keys.append(rkey)
        if ckey not in col_vals:
            col_vals[ckey] = []
            col_keys.append(ckey)
        cell_vals.setdefault((rkey, ckey), []).append(v)
        row_vals[rkey].append(v)
        col_vals[ckey].append(v)
        all_vals.append(v)

    def total_of(vals):
        t = aggregate(vals, func)
        return t if t is not None else float("-inf")

    truncated = False
    if len(col_keys) > MAX_COLS:
        col_keys = sorted(col_keys, key=lambda k: total_of(col_vals[k]), reverse=True)[:MAX_COLS]
        truncated = True
    if len(row_keys) > MAX_ROWS:
        row_keys = sorted(row_keys, key=lambda k: total_of(row_vals[k]), reverse=True)[:MAX_ROWS]
        truncated = True
    col_keys = sorted(col_keys, key=sort_key)
    row_keys = sorted(row_keys, key=sort_key)

    out_rows = []
    for rk in row_keys:
        item = {row_field: rk}
        for ck in col_keys:
            item[ck] = round_out(aggregate(cell_vals.get((rk, ck), []), func))
        item["合计"] = round_out(aggregate(row_vals[rk], func))
        out_rows.append(item)
    col_totals = {ck: round_out(aggregate(col_vals[ck], func)) for ck in col_keys}
    grand_total = round_out(aggregate(all_vals, func))

    result = {
        "ok": True,
        "path": str(path),
        "sheet": sheet or "(第一个工作表)",
        "total_rows": total_rows,
        "header_row": hi + 1,
        "row_field": row_field,
        "col_field": col_field,
        "value_field": value_field,
        "func": func,
        "columns": col_keys,
        "rows": out_rows,
        "col_totals": col_totals,
        "grand_total": grand_total,
        "row_count": len(row_keys),
        "col_count": len(col_keys),
        "truncated": truncated,
    }

    if args.get("out_path"):
        out_path = ws.resolve_path(args.get("out_path"))
    else:
        out_path = table_io.resolve_path(f"{path.stem}_透视.xlsx")
    sheet_rows = [[row_field] + col_keys + ["合计"]]
    for rk in row_keys:
        item = next(r for r in out_rows if r[row_field] == rk)
        sheet_rows.append([rk] + [item[ck] for ck in col_keys] + [item["合计"]])
    sheet_rows.append(["合计"] + [col_totals[ck] for ck in col_keys] + [grand_total])
    write_out(out_path, "透视表", sheet_rows)
    result["out_path"] = str(out_path)

    warn = ""
    if bad_date:
        warn = "部分日期无法识别，已归入「(日期无法识别)」"
    if truncated:
        warn = (warn + "；" if warn else "") + f"维度过多，已按合计只保留前 {MAX_ROWS} 行 / {MAX_COLS} 列"
    result["warn"] = warn

    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)

