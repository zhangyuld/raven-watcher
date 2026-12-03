#!/usr/bin/env python3
"""table_io —— 表格读取公共库（calc_table / probe_table 共用），不是工具入口。

统一处理三种格式的逐行读取：
- .xlsx 用 openpyxl 只读模式流式迭代，并清掉错误的 dimension（部分导出工具会写错）；
- .xls 用 xlrd；
- .csv 依次尝试 utf-8-sig / utf-8 / gb18030 解码。
"""
import csv
import datetime as _dt
from raven_runtime import workspace
from pathlib import Path

import pydeps_boot


def resolve_path(raw):
    """~ 与绝对路径原样返回；相对路径解析到工作空间 渡鸦工作目录。"""
    p = Path(str(raw or "").strip())
    if not str(p):
        return p
    if p.is_absolute() or str(p).startswith("~"):
        return p.expanduser()
    return workspace() / p


def iter_csv(path):
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with Path(path).open("r", encoding=encoding, newline="") as fh:
                for row in csv.reader(fh):
                    yield row
            return
        except UnicodeError:
            continue


def iter_xlsx(path, sheet):
    openpyxl = pydeps_boot.ensure("openpyxl")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        names = [sheet] if sheet else wb.sheetnames[:1]
        for name in names:
            if name not in wb.sheetnames:
                raise KeyError(name)
            ws = wb[name]
            # 部分导出工具把 dimension 写成只有 A 列，只读模式会按这个范围截断，读之前清掉。
            if hasattr(ws, "reset_dimensions"):
                ws.reset_dimensions()
            for row in ws.iter_rows(values_only=True):
                yield ["" if v is None else v for v in row]
    finally:
        wb.close()


def iter_xls(path, sheet):
    xlrd = pydeps_boot.ensure("xlrd")
    book = xlrd.open_workbook(str(path))
    name = sheet or book.sheet_names()[0]
    ws = book.sheet_by_name(name)  # 找不到时抛 XLRDError，由调用方翻译
    for i in range(ws.nrows):
        yield [ws.cell_value(i, j) for j in range(ws.ncols)]


def iter_rows(path, sheet=None):
    """按扩展名选择读取器，逐行产出 list。sheet 不给时用第一个工作表。"""
    ext = Path(path).suffix.lower()
    if ext == ".csv":
        yield from iter_csv(path)
    elif ext == ".xlsx":
        yield from iter_xlsx(path, sheet)
    elif ext == ".xls":
        yield from iter_xls(path, sheet)
    else:
        raise ValueError("只支持 .xlsx、.xls、.csv")


def read_all(path, sheet=None):
    """整表读入内存（统计用），返回行数组；文件级错误在此翻译成中文。"""
    try:
        return list(iter_rows(path, sheet))
    except KeyError as e:
        raise ValueError(f"工作表不存在: {e.args[0]}") from None
    except ValueError:
        raise
    except Exception as e:
        msg = str(e).strip() or e.__class__.__name__
        if "XLRDError" in e.__class__.__name__ or "No sheet" in msg:
            raise ValueError(f"工作表不存在: {sheet}") from None
        raise ValueError(f"读取表格失败: {msg}") from None


_CURRENCY = " ￥$¥€£"


def to_number(v):
    """尽力把单元格转成 float；转不了返回 None。
    支持千分位、货币符号、百分号、括号负数（会计格式）。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if not s:
        return None
    percent = s.endswith("%") or s.endswith("％")
    if percent:
        s = s[:-1]
    # 货币符可能出现在括号内外（￥(39.9) / (￥39.9)），反复剥到剥不动为止
    prev = None
    while prev != s:
        prev = s
        s = s.strip(_CURRENCY)
    neg = len(s) > 2 and s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1].strip(_CURRENCY)
    s = s.replace(",", "").replace("，", "").strip()
    if not s:
        return None
    try:
        n = float(s)
    except ValueError:
        return None
    if percent:
        n /= 100.0
    return -n if neg else n


def find_header(rows, scan=20):
    """在前 scan 行里找表头行：返回 (0-based 行号, 表头单元格列表)。

    表头特征：非空格数 >= 2，且至少一半是非数字文本（"9月账单" 这类标题行
    通常只有一个非空格，纯数字行会被排除）。找不到就退回第一个非空行。
    """
    first_filled = 0
    for i, row in enumerate(rows[:scan]):
        cells = ["" if c is None else str(c).strip() for c in row]
        filled = [c for c in cells if c != ""]
        if not filled:
            continue
        if first_filled == 0 and i > 0:
            first_filled = i
        textish = sum(1 for c in filled if to_number(c) is None)
        if len(filled) >= 2 and textish * 2 >= len(filled):
            return i, cells
    if not rows:
        return 0, []
    return first_filled, ["" if c is None else str(c).strip() for c in rows[first_filled]]


def column_letter(idx):
    """0-based 列号转 Excel 列标（0 -> A）。"""
    s = ""
    idx += 1
    while idx:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s


# —— 以下为多个表格工具共用的列名解析 / 条件过滤 / 日期归桶助手 ——
# calc_table / filter_table / pivot_table / lookup_table / dedupe_table / clean_table
# 都依赖这里，保证「列名怎么认、where 怎么比、日期怎么分桶」全仓库口径一致。


def as_list(v):
    """把标量包成单元素列表，None 变空列表。"""
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def build_colmap(headers):
    """列名 -> 列号；同名取第一个。"""
    colmap = {}
    for i, h in enumerate(headers):
        name = str(h).strip()
        if name and name not in colmap:
            colmap[name] = i
    return colmap


def resolve_column(colmap, raw, ncols=0):
    """按列名找列；找不到时接受 Excel 列标（A / B / AA）。"""
    name = str(raw or "").strip()
    if not name:
        return None
    if name in colmap:
        return colmap[name]
    up = name.upper()
    if up.isalpha():
        idx = 0
        for ch in up:
            idx = idx * 26 + (ord(ch) - 64)
        idx -= 1
        if 0 <= idx < max(ncols, 1):
            return idx
    return None


def cols_preview(headers, limit=20):
    """报错时用来提示「现有列」的字符串。"""
    return ", ".join([str(h).strip() for h in headers if str(h).strip()][:limit])


def build_where(conds, colmap, headers):
    """把 where 条件编译成断言列表；条件本身有问题时抛 ValueError（由调用方翻成 fail）。

    op 支持 eq / ne / contains / gt / gte / lt / lte / not_empty；
    数值列按数值比较，比不了退回文本比较。"""
    preds = []
    for c in conds:
        if not isinstance(c, dict):
            raise ValueError('where 的每一项都必须是对象，如 {"column": "类型", "op": "ne", "value": "退款"}')
        idx = resolve_column(colmap, c.get("column"), len(headers))
        if idx is None:
            raise ValueError(f"where 里找不到这一列: {c.get('column')}（现有列: {cols_preview(headers)}）")
        op = str(c.get("op") or "eq").strip().lower()
        if op not in ("eq", "ne", "contains", "gt", "gte", "lt", "lte", "not_empty"):
            raise ValueError(f"where 的 op 不认识: {op}（支持 eq / ne / contains / gt / gte / lt / lte / not_empty）")
        want = c.get("value")
        want_num = to_number(want)
        want_str = "" if want is None else str(want).strip()

        def pred(row, idx=idx, op=op, want_num=want_num, want_str=want_str):
            cell = row[idx] if idx < len(row) else ""
            if op == "not_empty":
                return str(cell).strip() != ""
            if op in ("gt", "gte", "lt", "lte"):
                a, b = to_number(cell), want_num
                if a is not None and b is not None:
                    return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
                a, b = str(cell).strip(), want_str
                return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
            cell_num = to_number(cell)
            if op == "eq":
                if cell_num is not None and want_num is not None:
                    return cell_num == want_num
                return str(cell).strip() == want_str
            if op == "ne":
                if cell_num is not None and want_num is not None:
                    return cell_num != want_num
                return str(cell).strip() != want_str
            # contains
            return want_str != "" and want_str in str(cell)

        preds.append(pred)
    return preds


def parse_date(value):
    """尽力把单元格解析成 date；失败返回 None。
    支持 datetime/date 对象、Excel 日期序列号、常见字符串（含中文年月日）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    if isinstance(value, (int, float)):
        n = float(value)
        if 1 <= n <= 2958465:  # Excel 序列号范围（1900-01-01 ~ 9999-12-31）
            try:
                # 1899-12-30 为起点，天然吸收 Excel 著名的 1900 闰年偏移
                return _dt.date(1899, 12, 30) + _dt.timedelta(days=int(n))
            except (ValueError, OverflowError):
                return None
        return None
    s = str(value).strip()
    if not s:
        return None
    s = s.split("T")[0].split(" ")[0]  # 丢掉时间部分
    for ch in ("/", ".", "年", "月"):
        s = s.replace(ch, "-")
    s = s.replace("日", "").strip("-")
    parts = [p for p in s.split("-") if p != ""]
    try:
        if len(parts) >= 3:
            return _dt.date(int(parts[0]), int(parts[1]), int(parts[2]))
        if len(parts) == 2:
            return _dt.date(int(parts[0]), int(parts[1]), 1)
        if len(parts) == 1 and len(parts[0]) == 4:
            return _dt.date(int(parts[0]), 1, 1)
    except (ValueError, TypeError):
        return None
    return None


def bucket_date(value, unit):
    """把日期单元格归入 年/季/月/周/日 桶，返回展示字符串；无法识别为日期返回 None。"""
    d = parse_date(value)
    if d is None:
        return None
    unit = str(unit or "month").strip().lower()
    if unit in ("year", "年"):
        return f"{d.year}年"
    if unit in ("quarter", "季", "季度"):
        return f"{d.year}年Q{(d.month - 1) // 3 + 1}"
    if unit in ("week", "周", "星期"):
        iso = d.isocalendar()
        return f"{iso[0]}年第{iso[1]:02d}周"
    if unit in ("day", "date", "日", "天"):
        return f"{d.year}-{d.month:02d}-{d.day:02d}"
    # 其余（含 month / 月 / 未知）一律按月
    return f"{d.year}-{d.month:02d}"
