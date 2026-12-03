#!/usr/bin/env python3
"""把纯文本段落写成 Word 文档（.docx），支持标题与加粗样式。

样式用 Markdown 子集表达，写在 text 里即可：
- 行首 # 到 ###### 生成对应的 Word 标题样式（Heading1-6，带大纲级别，
  导航窗格/目录可识别）；
- **文字** 生成加粗。
其余文字为普通段落。空行分隔段落，段内换行保留。

mode=overwrite（默认）覆盖写入；mode=append 追加到已有文档末尾（读出旧段
落与样式后整体重写；目标文件不存在时直接新建）。长文建议分多次调用：首次
默认写入，之后每次传 mode=append 追加一段，避免单次参数过长写入失败。

每次写完都会把文件读回来校验，读回内容与传入内容不一致时明确报错，
避免静默截断或损坏。txt / md / html / 代码等文本文件请改用 write_text。

本地调试样例：
echo '{"path": "测试.docx", "text": "# 标题\\n\\n正文**加粗**一段\\n\\n## 小节"}' | python3 -X utf8 write_document.py
"""
from raven_runtime import cli, result_entry, workspace
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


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


def paragraphs_of(text):
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    parts = []
    for block in text.split("\n\n"):
        lines = [line.rstrip() for line in block.split("\n")]
        # 纯空白行一律丢弃：段内换行才是硬换行，空行代表分段，
        # 这样写出后无论按哪种格式读回都能逐字还原
        lines = [line for line in lines if line.strip()]
        if lines:
            parts.append("\n".join(lines))
    return parts


def split_bold(line):
    """把一行按 **加粗** 拆成 [(文字, 是否加粗)]。"""
    segs = []
    for i, part in enumerate(BOLD_RE.split(line)):
        if part:
            segs.append((part, i % 2 == 1))
    return segs


def parse_paragraph(para):
    """一段文字 -> (样式名, 行数组)；行 = [(文字, 是否加粗)]。"""
    lines = para.split("\n")
    style = None
    m = HEADING_RE.match(lines[0])
    if m:
        style = "Heading" + str(len(m.group(1)))
        lines = [m.group(2)] + lines[1:]
    return style, [split_bold(line) for line in lines]


def paragraph_plain(entry):
    """(样式, 行数组) -> 带 ** 标记的纯文本，供读回比对。"""
    style, lines = entry
    parts = []
    for line in lines:
        parts.append("".join(t if not b else "**" + t + "**" for t, b in line))
    return "\n".join(parts)


def canonical(paragraphs):
    """归一化成可比较的文本：段内去空白行、去行尾空白。"""
    out = []
    for para in paragraphs:
        lines = [line.rstrip() for line in para.split("\n")]
        lines = [line for line in lines if line.strip()]
        if lines:
            out.append("\n".join(lines))
    return "\n\n".join(out)


# 标题样式的字号（半磅）与颜色，按 Word 内置标题的观感
HEADING_SPECS = [
    (32, "2E74B5"), (28, "2E74B5"), (26, "1F4D78"),
    (24, "1F4D78"), (22, "1F4D78"), (22, "1F4D78"),
]

STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault><w:rPr>
      <w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="宋体"/>
      <w:sz w:val="22"/><w:szCs w:val="22"/>
    </w:rPr></w:rPrDefault>
    <w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>{headings}
</w:styles>
"""


def styles_xml():
    blocks = []
    for i, (size, color) in enumerate(HEADING_SPECS, start=1):
        blocks.append(
            f'<w:style w:type="paragraph" w:styleId="Heading{i}">'
            f'<w:name w:val="heading {i}"/>'
            f'<w:basedOn w:val="Normal"/>'
            f'<w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/>'
            f'<w:outlineLvl w:val="{i - 1}"/></w:pPr>'
            f'<w:rPr><w:b/><w:color w:val="{color}"/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr>'
            f"</w:style>"
        )
    return STYLES_XML.format(headings="".join(blocks))


CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>
"""

ROOT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""

DOC_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>
"""


def docx_xml(parsed):
    body = []
    for style, lines in parsed:
        ppr = ""
        if style:
            ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>'
        runs = []
        for index, line in enumerate(lines):
            if index:
                runs.append("<w:r><w:br/></w:r>")
            for text, bold in line:
                rpr = "<w:rPr><w:b/></w:rPr>" if bold else ""
                runs.append(
                    f"<w:r>{rpr}<w:t xml:space=\"preserve\">{escape(text)}</w:t></w:r>"
                )
        body.append("<w:p>" + ppr + "".join(runs) + "</w:p>")
    if not body:
        body.append("<w:p/>")
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>" + "".join(body) + "<w:sectPr/></w:body></w:document>"
    )


def write_docx(path, parsed):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES_XML)
        archive.writestr("_rels/.rels", ROOT_RELS_XML)
        archive.writestr("word/_rels/document.xml.rels", DOC_RELS_XML)
        archive.writestr("word/styles.xml", styles_xml())
        archive.writestr("word/document.xml", docx_xml(parsed))


def read_docx_paragraphs(path):
    """从 docx 读回 [(样式名, 文字)]；加粗 run 还原成 **文字**。"""
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
    except (KeyError, zipfile.BadZipFile, OSError) as exc:
        fail("要追加的文件不是可读的 docx: " + str(exc))
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        fail("要追加的 docx 内部结构损坏: " + str(exc))
    out = []
    for para in root.iter(W_NS + "p"):
        style = None
        ppr = para.find(W_NS + "pPr")
        if ppr is not None:
            ps = ppr.find(W_NS + "pStyle")
            if ps is not None and ps.get(W_NS + "val"):
                style = ps.get(W_NS + "val")
        parts = []
        for child in para:
            if child.tag != W_NS + "r":
                continue
            rpr = child.find(W_NS + "rPr")
            bold = rpr is not None and rpr.find(W_NS + "b") is not None
            for node in child.iter():
                if node.tag == W_NS + "t" and node.text:
                    parts.append("**" + node.text + "**" if bold else node.text)
                elif node.tag == W_NS + "br":
                    parts.append("\n")
        text = "".join(parts)
        if text.strip():
            out.append((style, text))
    return out


def append_docx(path, paragraphs):
    existing = []
    if path.exists():
        for style, text in read_docx_paragraphs(path):
            _, lines = parse_paragraph(text)
            existing.append((style, lines))
    parsed = [parse_paragraph(p) for p in paragraphs]
    write_docx(path, existing + parsed)
    return existing + parsed


def verify_written(path, full_paragraphs):
    """写完读回校验，不一致直接 fail，让调用方知道文件可能不完整。

    比对用带 ** 标记的文本：加粗在读回时会还原成 **文字**，
    因此两边口径一致，同时校验了内容与加粗标记。
    """
    try:
        expected = canonical([paragraph_plain(e) for e in full_paragraphs])
        actual = canonical([text for _, text in read_docx_paragraphs(path)])
        if expected != actual:
            fail(
                "写入后校验失败：读回内容与传入内容不一致"
                f"（期望 {expected.count(chr(10) + chr(10)) + 1} 段 {len(expected)} 字，"
                f"读回 {actual.count(chr(10) + chr(10)) + 1} 段 {len(actual)} 字），"
                "文件可能被截断或损坏，请重试或分多次追加写入"
            )
    except OSError as exc:
        fail("写入后校验时无法读回文件: " + str(exc))


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    mode = str(args.get("mode") or "overwrite").strip().lower()
    if mode not in ("overwrite", "append"):
        fail("mode 只能是 overwrite 或 append")
    path = resolve_path(args.get("path"))
    if not path.suffix:
        fail("path 需要带 .docx 后缀，例如 报告.docx；txt/md/代码等文本文件请改用 write_text")
    paragraphs = paragraphs_of(args.get("text"))
    if not paragraphs:
        fail("text 不能为空")
    ext = path.suffix.lower()
    if ext != ".docx":
        fail("write_document 只支持写 Word 文档（.docx）；txt/md/html/代码等文本文件请改用 write_text")
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode == "append":
        full_paragraphs = append_docx(path, paragraphs)
    else:
        full_paragraphs = [parse_paragraph(p) for p in paragraphs]
        write_docx(path, full_paragraphs)
    verify_written(path, full_paragraphs)
    out = {
        "ok": True,
        "path": str(path),
        "format": "docx",
        "mode": mode,
        "paragraphs": len(paragraphs),
        "chars": len("\n\n".join(paragraphs)),
        "verified": True,
    }
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    cli(main)
