#!/usr/bin/env python3
"""把 doc、docx、pdf、html、odt、rtf、md、txt 转成纯文本段落。"""
from raven_runtime import cli, result_entry, workspace
import json
import re
import struct
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import pydeps_boot


W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
ODT_NS = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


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


def paragraphs_from_text(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    parts = re.split(r"\n\s*\n", text)
    out = []
    for part in parts:
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in part.split("\n")]
        lines = [line for line in lines if line]
        if lines:
            out.append("\n".join(lines))
    return out


def read_docx(path):
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
    except (KeyError, zipfile.BadZipFile) as exc:
        fail("无法读取 docx: " + str(exc))
    root = ElementTree.fromstring(xml)
    out = []
    for para in root.iter(W_NS + "p"):
        chunks = []
        for node in para.iter():
            if node.tag == W_NS + "t" and node.text:
                chunks.append(node.text)
            elif node.tag == W_NS + "tab":
                chunks.append("\t")
            elif node.tag == W_NS + "br":
                chunks.append("\n")
        text = "".join(chunks).strip()
        if text:
            out.append(text)
    return out


def read_odt(path):
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("content.xml")
    except (KeyError, zipfile.BadZipFile) as exc:
        fail("无法读取 odt: " + str(exc))
    root = ElementTree.fromstring(xml)
    out = []
    for para in root.iter(ODT_NS + "p"):
        text = "".join(para.itertext()).strip()
        if text:
            out.append(text)
    return out


def read_pdf(path):
    PdfReader = pydeps_boot.ensure("pypdf").PdfReader
    try:
        reader = PdfReader(str(path))
    except Exception as exc:
        fail("无法读取 PDF: " + str(exc))
    out = []
    for page in reader.pages:
        out.extend(paragraphs_from_text(page.extract_text() or ""))
    return out


class HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts = []
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        if tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section", "article"):
            self.flush()

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1
        if tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "section", "article"):
            self.flush()

    def handle_data(self, data):
        if self.skip == 0:
            self.buf.append(data)

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        self.buf = []
        if text:
            self.parts.append(text)

    def paragraphs(self):
        self.flush()
        return self.parts


def read_html(path):
    raw = path.read_bytes()
    parser = HTMLText()
    parser.feed(decode_text(raw))
    return parser.paragraphs()


def decode_text(raw):
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeError:
            continue
    return raw.decode("utf-8", "replace")


def clean_word_text(text):
    text = text.replace("\x0b", "\n").replace("\x0c", "\n").replace("\x07", "\n").replace("\r", "\n")
    text = "".join(ch if ch in "\n\t" or ord(ch) >= 32 else "" for ch in text)
    return paragraphs_from_text(text)


def piece_text(word, plc, limit):
    if len(plc) < 12 or (len(plc) - 4) % 12 != 0:
        return ""
    count = (len(plc) - 4) // 12
    cps = struct.unpack_from("<" + "I" * (count + 1), plc, 0)
    parts = []
    taken = 0
    for index in range(count):
        chars = cps[index + 1] - cps[index]
        if chars <= 0 or taken >= limit:
            continue
        fc = struct.unpack_from("<I", plc, 4 * (count + 1) + index * 8 + 2)[0]
        compressed = bool(fc & 0x40000000)
        fc &= 0x3FFFFFFF
        if compressed:
            fc //= 2
            raw = word[fc:fc + chars]
            chunk = raw.decode("gb18030", "replace")
        else:
            raw = word[fc:fc + chars * 2]
            chunk = raw.decode("utf-16-le", "replace")
        if taken + len(chunk) > limit:
            chunk = chunk[:limit - taken]
        parts.append(chunk)
        taken += len(chunk)
    return "".join(parts)


def clx_text(word, clx, limit):
    offset = 0
    while offset < len(clx):
        marker = clx[offset]
        if marker == 1:
            if offset + 3 > len(clx):
                return ""
            size = struct.unpack_from("<H", clx, offset + 1)[0]
            offset += 3 + size
            continue
        if marker != 2 or offset + 5 > len(clx):
            return ""
        size = struct.unpack_from("<I", clx, offset + 1)[0]
        return piece_text(word, clx[offset + 5:offset + 5 + size], limit)
    return ""


def read_doc(path):
    raw = path.read_bytes()
    if raw.startswith(b"{\\rtf"):
        return read_rtf(path)
    if raw.startswith(b"PK"):
        return read_docx(path)
    olefile = pydeps_boot.ensure("olefile")
    if not olefile.isOleFile(str(path)):
        fail("这个 .doc 不是 Word 文档")
    try:
        ole = olefile.OleFileIO(str(path))
    except Exception as exc:
        fail("无法打开 doc: " + str(exc))
    try:
        if not ole.exists("WordDocument"):
            fail("文档里没有正文")
        word = ole.openstream("WordDocument").read()
        if len(word) < 0x22 or struct.unpack_from("<H", word, 0)[0] != 0xA5EC:
            fail("无法识别这个 Word 文档")
        flags = struct.unpack_from("<H", word, 0x0A)[0]
        if flags & 0x0100:
            fail("文档已加密，无法读取")
        table_name = "1Table" if flags & 0x0200 else "0Table"
        table = ole.openstream(table_name).read() if ole.exists(table_name) else b""
    finally:
        ole.close()
    csw = struct.unpack_from("<H", word, 0x20)[0]
    pos = 0x22 + csw * 2
    if pos + 2 > len(word):
        fail("文档结构不完整")
    cslw = struct.unpack_from("<H", word, pos)[0]
    pos += 2
    if cslw < 4 or pos + cslw * 4 + 2 > len(word):
        fail("文档结构不完整")
    ccp_text = struct.unpack_from("<I", word, pos + 12)[0]
    pos += cslw * 4
    pair_count = struct.unpack_from("<H", word, pos)[0]
    pos += 2
    text = ""
    if pair_count > 33 and pos + 34 * 8 <= len(word) and table:
        fc, size = struct.unpack_from("<II", word, pos + 33 * 8)
        if size and fc + size <= len(table):
            text = clx_text(word, table[fc:fc + size], ccp_text)
    if not text and ccp_text:
        fc_min = struct.unpack_from("<I", word, 0x18)[0]
        nbytes = ccp_text * 2
        if fc_min + nbytes <= len(word):
            text = word[fc_min:fc_min + nbytes].decode("utf-16-le", "replace")
    paragraphs = clean_word_text(text)
    if not paragraphs:
        fail("没有从 doc 里提取到文字")
    return paragraphs


def read_rtf(path):
    text = decode_text(path.read_bytes())
    text = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes.fromhex(m.group(1)).decode("cp1252", "replace"), text)

    def u_escape(match):
        value = int(match.group(1))
        if value < 0:
            value += 65536
        return chr(value)

    text = re.sub(r"\\u(-?\d+)\??", u_escape, text)
    text = text.replace("\\par", "\n\n").replace("\\line", "\n")
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", text)
    text = text.replace("{", "").replace("}", "")
    return paragraphs_from_text(text)


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    path = resolve_path(args.get("path"))
    if not path.is_file():
        fail(f"文件不存在: {path}")
    ext = path.suffix.lower()
    readers = {
        ".doc": read_doc,
        ".docx": read_docx,
        ".pdf": read_pdf,
        ".html": read_html,
        ".htm": read_html,
        ".odt": read_odt,
        ".rtf": read_rtf,
        ".md": lambda p: paragraphs_from_text(decode_text(p.read_bytes())),
        ".markdown": lambda p: paragraphs_from_text(decode_text(p.read_bytes())),
        ".txt": lambda p: paragraphs_from_text(decode_text(p.read_bytes())),
    }
    reader = readers.get(ext)
    if reader is None:
        fail("只支持 doc、docx、pdf、html、odt、rtf、md、txt")
    paragraphs = reader(path)
    print(json.dumps({
        "ok": True,
        "path": str(path),
        "format": ext.lstrip("."),
        "paragraphs": paragraphs,
        "text": "\n\n".join(paragraphs),
    }, ensure_ascii=False))


if __name__ == "__main__":
    cli(main)
