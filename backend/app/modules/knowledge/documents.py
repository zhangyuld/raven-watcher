"""Bounded format parsing, traceable LangChain Documents and Chinese search terms."""

import io
import re
import zipfile
import logging
import csv
from openpyxl import load_workbook
import xlrd
import jieba
from pypdf import PdfReader
from docx import Document as WordDocument
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

jieba.setLogLevel(logging.WARNING)
MAX_FILE = 20 * 1024 * 1024
MAX_TEXT = 2_000_000
EXTENSIONS = {".md", ".markdown", ".txt", ".pdf", ".docx", ".xlsx", ".xls", ".csv", ".tsv"}
FORMAT_MESSAGE = "支持 MD、TXT、PDF、DOCX、XLSX、XLS、CSV、TSV，单文件不超过 20 MB"


def decode_text(data: bytes) -> str:
    """Read Chinese text and delimited tables without guessing binary content."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return data.decode("gb18030")
        except UnicodeDecodeError as error:
            raise ValueError("文本编码无法识别，请另存为 UTF-8") from error


def table_sections(data: bytes, extension: str) -> list[dict]:
    """Extract worksheet rows with stable names and row coordinates, without running formulas."""
    sections, total = [], 0

    def append(sheet: str, number: int, values) -> None:
        """Bound text and retain row identity before collecting searchable sections."""
        nonlocal total
        text = " | ".join(str(value) if value is not None else "" for value in values)
        total += len(text)
        if total > MAX_TEXT or len(sections) >= 100000:
            raise ValueError("表格正文或行数过多，请拆分后导入")
        if text.strip(" |"):
            sections.append({"text": text, "locator": f"工作表 {sheet} · 第 {number} 行"})

    if extension == ".xlsx":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 80 * 1024 * 1024:
                raise ValueError("XLSX 解压体积过大，请拆分后导入")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in book:
                if sheet.max_row and sheet.max_row > 100000 or sheet.max_column and sheet.max_column > 1000:
                    raise ValueError("工作表行列过多，请拆分后导入")
                for number, values in enumerate(sheet.iter_rows(values_only=True), 1):
                    append(sheet.title, number, values)
        finally:
            book.close()
    elif extension == ".xls":
        book = xlrd.open_workbook(file_contents=data, on_demand=True)
        try:
            for sheet in book.sheets():
                if sheet.nrows > 100000 or sheet.ncols > 1000:
                    raise ValueError("工作表行列过多，请拆分后导入")
                for number in range(sheet.nrows):
                    append(sheet.name, number + 1, sheet.row_values(number))
        finally:
            book.release_resources()
    else:
        text = decode_text(data)
        if "\x00" in text:
            raise ValueError("文件不是有效文本表格")
        csv.field_size_limit(MAX_TEXT)
        for number, values in enumerate(csv.reader(io.StringIO(text), delimiter="\t" if extension == ".tsv" else ","), 1):
            append("文本表格", number, values)
    return sections


def parse_document(data: bytes, extension: str, *, max_file: int = MAX_FILE, allow_empty_pdf: bool = False) -> list[dict]:
    """Extract plain source sections without executing macros, HTML or PDF actions."""
    if extension not in EXTENSIONS or not data or len(data) > max_file:
        raise ValueError(FORMAT_MESSAGE)
    sections: list[dict] = []
    if extension in {".xlsx", ".xls", ".csv", ".tsv"}:
        sections = table_sections(data, extension)
    elif extension == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("请先解密 PDF 后重新导入")
        if len(reader.pages) > 2000:
            raise ValueError("PDF 超过 2000 页，请拆分后导入")
        total = 0
        for index, page in enumerate(reader.pages):
            text = page.extract_text() or ""
            total += len(text)
            if total > MAX_TEXT:
                raise ValueError("解析正文超过 200 万字符，请拆分后导入")
            if text.strip():
                sections.append({"text": text, "locator": f"第 {index + 1} 页"})
    elif extension == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 80 * 1024 * 1024:
                raise ValueError("DOCX 解压体积过大，请拆分后导入")
        document = WordDocument(io.BytesIO(data))
        # iter_inner_content retains paragraph/table order from the original document.
        for index, block in enumerate(document.iter_inner_content()):
            text = block.text if hasattr(block, "text") else "\n".join(" | ".join(cell.text for cell in row.cells) for row in block.rows)
            if text.strip():
                sections.append({"text": text, "locator": f"第 {index + 1} 段/表"})
    else:
        text = decode_text(data)
        if "\x00" in text:
            raise ValueError("文件不是有效文本")
        heading = ""
        for index, paragraph in enumerate(re.split(r"\n\s*\n", text)):
            if paragraph.strip():
                titles = re.findall(r"^#{1,6}\s+(.+)$", paragraph, re.M)
                if titles:
                    heading = titles[-1][:100]
                sections.append({"text": paragraph.strip(), "locator": f"{heading + ' · ' if heading else ''}第 {index + 1} 段"})
    if not sections and not (extension == ".pdf" and allow_empty_pdf):
        raise ValueError("未提取到文字；扫描 PDF 暂不支持 OCR，请导入带文本层的文件")
    if sum(len(section["text"]) for section in sections) > MAX_TEXT:
        raise ValueError("解析正文超过 200 万字符，请拆分后导入")
    return sections


def split_sections(sections: list[dict]) -> list[Document]:
    """Keep page/paragraph identity while splitting Chinese and code-heavy text."""
    splitter = RecursiveCharacterTextSplitter(chunk_size=900, chunk_overlap=150, separators=["\n\n", "\n", "。", "！", "？", "；", " ", ""])
    return splitter.split_documents([Document(page_content=section["text"], metadata={"locator": section["locator"]}) for section in sections])


def search_terms(text: str) -> list[str]:
    """Index complete words and Chinese phrases without single characters or synthetic bigrams."""
    text = text[:MAX_TEXT].lower()
    words = [word for word in jieba.cut(text) if len(word) >= 2 and re.fullmatch(r"[\w]+", word)]
    for group in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(group) >= 2:
            words.append(group)
    return list(dict.fromkeys(words))
