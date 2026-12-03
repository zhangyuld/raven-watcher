#!/usr/bin/env python3
"""表格统计汇总：对 xlsx / xls / csv 做分组聚合，不用把整张表读进对话。

入参（JSON）：
  path       必填，表格路径；相对路径解析到工作空间 渡鸦工作目录
  sheet      可选，工作表名，默认第一个
  header_row 可选，表头所在行号（从 1 数起），不传自动探测
  group_by   可选，分组列：列名或列名数组，如 ["类别"] 或 ["月份","品类"]；
             也可写成对象按日期归桶：{"column":"日期","date_bucket":"month"}，
             date_bucket 支持 year/quarter/month/week/day（认中文 年/季/月/周/日）；
             不传则整表汇总成一行
  metrics    可选，聚合指标列表 [{"column": "金额", "func": "sum", "as": "总金额"}]，
             func 支持 sum / avg / max / min / count / distinct_count，
             as 是输出列名（不传默认「列名_func」）；不传 metrics 时只统计行数
  where      可选，过滤条件列表（全部满足才计入）：
             [{"column": "类型", "op": "ne", "value": "退款"}]
             op 支持 eq / ne / contains / gt / gte / lt / lte / not_empty
  sort_by    可选，结果按哪个输出列排序（分组列名或指标名）
  order      可选，asc / desc，默认 desc（数值列按数值比，文本列按拼音/字典序）
  top        可选，只返回排序后的前 N 组

出参（JSON）：
  ok, path, sheet, total_rows, header_row, group_count, rows, truncated, warn
  rows 每行形如 {"类别": "餐饮", "总金额": 1234.5, "行数": 88}

本地调试：
  echo '{"path":"样例.xlsx","group_by":"类别","metrics":[{"column":"金额","func":"sum","as":"总金额"}],"sort_by":"总金额"}' | python3 -X utf8 calc_table.py
"""
from raven_runtime import cli, result_entry, workspace
import json
import sys

import table_io


MAX_OUT_GROUPS = 100  # 限制返回分组数，避免超出后端工具响应字节上限


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def aggregate(values, func):
    """对一组单元格做聚合，返回 (数值, 参与统计的个数, 被跳过的非空格数)。"""
    if func == "count":
        return float(len(values)), len(values), 0
    if func == "distinct_count":
        return float(len({str(v).strip() for v in values if str(v).strip() != ""})), len(values), 0
    nums, skipped = [], 0
    for v in values:
        n = table_io.to_number(v)
        if n is None:
            if str(v).strip() != "":
                skipped += 1
            continue
        nums.append(n)
    if not nums:
        return None, 0, skipped
    if func == "sum":
        return float(sum(nums)), len(nums), skipped
    if func == "avg":
        return sum(nums) / len(nums), len(nums), skipped
    if func == "max":
        return max(nums), len(nums), skipped
    if func == "min":
        return min(nums), len(nums), skipped
    fail(f"metrics 里的 func 不认识: {func}（支持 sum / avg / max / min / count / distinct_count）")


def round_out(n):
    if n is None:
        return None
    n = round(n, 2)
    return int(n) if float(n).is_integer() else n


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

    # group_by 每项可为列名，或 {"column":"日期","date_bucket":"month"} 按日期归桶
    # （bucket 支持 year/quarter/month/week/day，也认中文 年/季/月/周/日）。
    group_cols = []  # (label, idx, bucket)
    for g in table_io.as_list(args.get("group_by")):
        if isinstance(g, dict):
            col = g.get("column")
            bucket = str(g.get("date_bucket") or g.get("bucket") or "").strip() or None
            label = str(g.get("as") or "").strip() or str(col or "").strip()
        else:
            col, bucket, label = g, None, str(g).strip()
        idx = table_io.resolve_column(colmap, col, len(headers))
        if idx is None:
            fail(f"group_by 找不到这一列: {col}（现有列: {table_io.cols_preview(headers)}）")
        group_cols.append((label, idx, bucket))

    metrics = []
    for m in table_io.as_list(args.get("metrics")):
        if not isinstance(m, dict):
            fail("metrics 的每一项都必须是对象，如 {\"column\": \"金额\", \"func\": \"sum\"}")
        idx = table_io.resolve_column(colmap, m.get("column"), len(headers))
        if idx is None and str(m.get("func")).strip().lower() not in ("count", "distinct_count"):
            fail(f"metrics 找不到这一列: {m.get('column')}")
        func = str(m.get("func") or "sum").strip().lower()
        label = str(m.get("as") or "").strip() or (
            "行数" if func in ("count", "distinct_count") and idx is None
            else f"{str(m.get('column') or '').strip()}_{func}")
        metrics.append((label, idx, func))
    if not metrics:
        metrics.append(("行数", None, "count"))

    try:
        preds = table_io.build_where(table_io.as_list(args.get("where")), colmap, headers)
    except ValueError as e:
        fail(str(e))

    bad_date = False

    def group_key(row):
        nonlocal bad_date
        parts = []
        for _label, idx, bucket in group_cols:
            raw = row[idx] if idx < len(row) else ""
            if bucket:
                b = table_io.bucket_date(raw, bucket)
                if b is None:
                    bad_date = True
                    b = "(日期无法识别)"
                parts.append(b)
            else:
                parts.append((str(raw)).strip() or "(空)")
        return tuple(parts)

    groups = {}
    skipped_total = {}
    for row in data:
        if all(p(row) for p in preds):
            key = group_key(row)
            g = groups.setdefault(key, [])
            g.append(row)
            for label, idx, func in metrics:
                if idx is not None and func in ("sum", "avg", "max", "min"):
                    cell = row[idx] if idx < len(row) else ""
                    if str(cell).strip() != "" and table_io.to_number(cell) is None:
                        skipped_total[label] = skipped_total.get(label, 0) + 1

    out_rows = []
    for key, grows in groups.items():
        item = {}
        for (label, _idx, _bucket), v in zip(group_cols, key):
            item[label] = v
        for label, idx, func in metrics:
            vals = [r[idx] if idx < len(r) else "" for r in grows] if idx is not None else grows
            val, _, _ = aggregate(vals, func)
            item[label] = round_out(val)
        item["行数"] = len(grows)
        out_rows.append(item)

    if args.get("sort_by"):
        key_col = str(args.get("sort_by")).strip()
        if out_rows and key_col not in out_rows[0]:
            fail(f"sort_by 只能是输出里已有的列: {', '.join(out_rows[0].keys())}")
        desc = str(args.get("order") or "desc").strip().lower() != "asc"
        with_val = [r for r in out_rows if r.get(key_col) is not None]
        no_val = [r for r in out_rows if r.get(key_col) is None]
        with_val.sort(key=lambda r: r.get(key_col), reverse=desc)
        out_rows = with_val + no_val

    top = args.get("top")
    if top is not None:
        try:
            top = int(top)
        except (TypeError, ValueError):
            fail("top 必须是数字")
        if top <= 0:
            fail("top 必须是正整数")
    if top:
        shown = out_rows[:top]
    else:
        shown = out_rows[:MAX_OUT_GROUPS]

    warn = ""
    if skipped_total:
        warn = "；".join(f"「{k}」有 {n} 个非空单元格不是数字，已跳过" for k, n in sorted(skipped_total.items()))
    if bad_date:
        warn = (warn + "；" if warn else "") + "部分日期无法识别，已归入「(日期无法识别)」一组"
    if args.get("group_by") is None and len(groups) > 1:
        warn = (warn + "；" if warn else "") + "未指定 group_by，已对全表汇总"

    print(json.dumps({
        "ok": True,
        "path": str(path),
        "sheet": sheet or "(第一个工作表)",
        "total_rows": total_rows,
        "header_row": hi + 1,
        "group_count": len(groups),
        "rows": shown,
        "truncated": len(shown) < len(out_rows),
        "warn": warn,
    }, ensure_ascii=False, default=str))


if __name__ == "__main__":
    cli(main)
