"""Read authenticated documents as fixed pages or bounded spreadsheet grids."""
import csv
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, time
from pathlib import Path

from fastapi.responses import FileResponse
from openpyxl import load_workbook
import xlrd

from app.modules.knowledge.documents import decode_text

MAX_SOURCE = 20 * 1024 * 1024
ROWS = 100
COLUMNS = 80
PRESENTATION_EXTENSIONS = {".ppt", ".pptx"}


def read_office_archive(path: Path) -> bytes:
    """Bound decompressed XML before passing an Office archive to a parser."""
    data = path.read_bytes()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 64 * 1024 * 1024:
                raise ValueError("文档解压后过大，可下载原文件查看")
    except zipfile.BadZipFile as error:
        raise ValueError("Office 文件格式无效") from error
    return data


def presentation_text(data: bytes) -> list[dict]:
    """Extract PPTX slide text in presentation order without starting an Office process."""
    drawing = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    slides = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
    relationship = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(item.file_size for item in archive.infolist()) > 64 * 1024 * 1024:
            raise ValueError("PPTX 解压体积过大")

        def xml(name: str) -> ET.Element:
            """Read only presentation parts and reject DTD declarations."""
            value = archive.read(name)
            if b"<!DOCTYPE" in value.replace(b"\0", b"").upper():
                raise ValueError("PPTX 包含不支持的 XML 声明")
            return ET.fromstring(value)

        order = xml("ppt/presentation.xml").findall(f"{slides}sldIdLst/{slides}sldId")
        relations = {item.get("Id"): item.get("Target", "") for item in xml("ppt/_rels/presentation.xml.rels")
                     if item.get("Type", "").endswith("/slide") and item.get("TargetMode") != "External"}
        if len(order) > 2000:
            raise ValueError("PPTX 超过 2000 页")
        sections, total = [], 0
        for index, item in enumerate(order, 1):
            target = relations.get(item.get(relationship), "")
            name = target.lstrip("/") if target.startswith("/") else f"ppt/{target}"
            if not re.fullmatch(r"ppt/slides/[^/]+\.xml", name):
                raise ValueError("PPTX 幻灯片引用无效")
            text = "\n".join("".join(node.text or "" for node in paragraph.iter(f"{drawing}t"))
                             for paragraph in xml(name).iter(f"{drawing}p")).strip()
            total += len(text)
            if total > 2_000_000:
                raise ValueError("解析正文超过 200 万字符")
            if text:
                sections.append({"text": text, "locator": f"第 {index} 张幻灯片"})
        return sections


def display_cell(value: object, number_format: str = "") -> str:
    """Format common numeric and date cells without evaluating formulas."""
    if value is None:
        return ""
    if isinstance(value, (date, datetime, time)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (float, int)):
        formatted = re.fullmatch(r'([#0,]+)(?:\.(0+))?(%)?', number_format.partition(";")[0])
        if formatted:
            digits = len(formatted[2] or "")
            separator = "," if "," in formatted[1] else ""
            if formatted[3]:
                return format(value, f"{separator}.{digits}%")
            return format(value, f"{separator}.{digits}f").zfill(formatted[1].count("0") if not digits else 0)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)[:1000]


def grid_view(path: Path, extension: str, sheet_index: int, offset: int) -> dict:
    """Return one page with widths, formatted values and merged ranges."""
    widths, merges = [], []
    if extension == ".xlsx":
        book = load_workbook(io.BytesIO(read_office_archive(path)), data_only=True, keep_links=False)
        try:
            names = book.sheetnames
            if not 0 <= sheet_index < len(names):
                raise ValueError("工作表不存在")
            sheet = book[names[sheet_index]]
            row_count, column_count = sheet.max_row, sheet.max_column
            rows = [[display_cell(cell.value, cell.number_format or "") for cell in row]
                    for row in sheet.iter_rows(min_row=offset + 1, max_row=min(offset + ROWS, row_count),
                                               max_col=min(column_count, COLUMNS))]
            for index in range(1, min(column_count, COLUMNS) + 1):
                dimension = next((entry for entry in sheet.column_dimensions.values()
                                  if (entry.min or 0) <= index <= (entry.max or 0)), None)
                widths.append((dimension.width if dimension else 13) * 7)
            merges = [(cell.min_row - 1, cell.min_col - 1, cell.max_row, cell.max_col)
                      for cell in sheet.merged_cells.ranges if cell.max_row > offset
                      and cell.min_row <= offset + ROWS and cell.min_col <= COLUMNS]
        finally:
            book.close()
    elif extension == ".xls":
        book = xlrd.open_workbook(file_contents=path.read_bytes(), formatting_info=True, on_demand=True)
        try:
            names = book.sheet_names()
            if not 0 <= sheet_index < len(names):
                raise ValueError("工作表不存在")
            sheet = book.sheet_by_index(sheet_index)
            row_count, column_count = sheet.nrows, sheet.ncols
            rows = []
            for row in range(offset, min(offset + ROWS, row_count)):
                cells = []
                for col in range(min(column_count, COLUMNS)):
                    cell = sheet.cell(row, col)
                    number_format = book.format_map.get(book.xf_list[cell.xf_index].format_key)
                    value = (xlrd.xldate_as_datetime(cell.value, book.datemode) if cell.ctype == xlrd.XL_CELL_DATE
                             else bool(cell.value) if cell.ctype == xlrd.XL_CELL_BOOLEAN else cell.value)
                    cells.append(display_cell(value, number_format.format_str if number_format else ""))
                rows.append(cells)
            widths = [sheet.computed_column_width(col) / 256 * 7 for col in range(min(column_count, COLUMNS))]
            merges = [(start, left, end, right) for start, end, left, right in sheet.merged_cells
                      if left < COLUMNS and end > offset and start < offset + ROWS]
        finally:
            book.release_resources()
    else:
        names = ["数据"]
        if sheet_index:
            raise ValueError("工作表不存在")
        rows, row_count, column_count = [], 0, 0
        for index, row in enumerate(csv.reader(io.StringIO(decode_text(path.read_bytes())), delimiter="\t" if extension == ".tsv" else ",")):
            row_count = index + 1
            column_count = max(column_count, len(row))
            if offset <= index < offset + ROWS:
                rows.append([display_cell(value) for value in row[:COLUMNS]])
    return {"kind": "grid", "sheets": names, "rows": rows, "row_count": row_count,
            "columns": min(column_count, COLUMNS), "columns_truncated": column_count > COLUMNS,
            "widths": widths, "merges": merges, "page_size": ROWS}


def document_layout(path: Path, name: str, sheet: int, offset: int) -> FileResponse | dict:
    """Open the original PDF or serve a bounded page of tabular cells."""
    if path.stat().st_size > MAX_SOURCE:
        raise ValueError("文件超过 20 MB 版式预览上限，可下载原文件查看")
    extension = Path(name).suffix.lower()
    if extension == ".pdf":
        return FileResponse(path, media_type="application/pdf", headers={"X-Content-Type-Options": "nosniff"})
    if extension in {".xlsx", ".xls", ".csv", ".tsv"}:
        try:
            return grid_view(path, extension, sheet, offset)
        except (csv.Error, OSError, zipfile.BadZipFile, xlrd.XLRDError, KeyError) as error:
            raise ValueError("无法读取表格版式，可下载原文件查看") from error
    raise ValueError("该文件没有版式预览")
