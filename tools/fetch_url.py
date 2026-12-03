#!/usr/bin/env python3
"""用浏览器请求头访问网页，提取标题和正文。"""
import json
import os
import re
import ssl
import sys
import urllib.request
from html.parser import HTMLParser


UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)
SKIP = {"script", "style", "noscript", "svg", "canvas", "iframe", "template"}
BLOCKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "section", "article", "blockquote"}


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def url_context():
    for path in ("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem"):
        if os.path.isfile(path):
            return ssl.create_default_context(cafile=path)
    return ssl.create_default_context()


def as_int(value, default):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = []
        self.in_title = False
        self.description = ""
        self.skip = 0
        self.parts = []
        self._buf = []

    def handle_starttag(self, tag, attrs):
        ad = dict(attrs)
        if tag == "title":
            self.in_title = True
        if tag in SKIP:
            self.skip += 1
        if tag == "meta":
            name = (ad.get("name") or ad.get("property") or "").lower()
            if name in ("description", "og:description") and not self.description:
                self.description = ad.get("content") or ""
        if tag in BLOCKS and self.skip == 0:
            self.flush()
        if tag == "br" and self.skip == 0:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in SKIP and self.skip:
            self.skip -= 1
        if tag in BLOCKS and self.skip == 0:
            self.flush()

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.skip == 0 and not self.in_title:
            self._buf.append(data)

    def flush(self):
        text = re.sub(r"[ \t\r\f\v]+", " ", "".join(self._buf)).strip()
        self._buf = []
        if text:
            self.parts.append(text)

    def text(self):
        self.flush()
        lines = []
        for part in self.parts:
            if part == "\n":
                if lines and lines[-1] != "":
                    lines.append("")
                continue
            lines.append(part)
        body = "\n".join(lines)
        return re.sub(r"\n{3,}", "\n\n", body).strip()


def decode_body(raw, content_type):
    charset = ""
    match = re.search(r"charset=([\w.-]+)", content_type or "", re.I)
    if match:
        charset = match.group(1)
    if not charset:
        head = raw[:4000]
        meta = re.search(br"charset=[\"']?([\w.-]+)", head, re.I)
        if meta:
            charset = meta.group(1).decode("ascii", "ignore")
    return raw.decode(charset or "utf-8", "replace")


def main():
    try:
        args = json.load(sys.stdin)
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    url = str(args.get("url") or "").strip()
    if not re.match(r"https?://", url, re.I):
        fail("url 需要以 http:// 或 https:// 开头")
    if len(url) > 2000:
        fail("url 过长")
    limit = min(16000, max(2000, as_int(args.get("max_chars"), 12000)))
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.5",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })
    try:
        with urllib.request.urlopen(req, timeout=20, context=url_context()) as resp:
            final_url = resp.geturl()
            content_type = resp.headers.get("Content-Type") or ""
            raw = resp.read(1_500_000)
    except Exception as exc:
        fail("打开网页失败: " + str(exc))
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind and kind not in ("text/html", "application/xhtml+xml", "text/plain", "application/json", "text/xml", "application/xml", ""):
        print(json.dumps({
            "ok": True,
            "url": final_url,
            "content_type": content_type,
            "content": "这个地址返回的不是网页正文。",
        }, ensure_ascii=False))
        return
    text = decode_body(raw, content_type)
    title = ""
    description = ""
    if "html" in kind or "<html" in text[:500].lower() or "<!doctype" in text[:200].lower():
        parser = PageParser()
        parser.feed(text)
        title = re.sub(r"\s+", " ", "".join(parser.title)).strip()
        description = re.sub(r"\s+", " ", parser.description).strip()
        text = parser.text()
    truncated = len(text) > limit
    if truncated:
        text = text[:limit].rstrip() + "\n…[正文已截断]"
    print(json.dumps({
        "ok": True,
        "url": final_url,
        "title": title,
        "description": description,
        "content": text,
        "truncated": truncated,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
