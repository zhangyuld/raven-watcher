#!/usr/bin/env python3
"""用浏览器请求头访问搜索引擎解析结果。

引擎链（按顺序尝试，拿到结果即返回）：
1. 百度：先请求首页拿 BAIDUID cookie 再搜索，直连搜索会命中安全验证；
2. 360 搜索（so.com）。

本地调试样例：
echo '{"query": "盛习友"}' | python3 -X utf8 web_search.py
"""
import json
import html as html_mod
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from html.parser import HTMLParser


UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)

# HTML 空元素：没有结束标签，深度计数必须跳过，否则 depth 只增不减，
# 后续 </li> 无法闭合，结果块会成片丢失
VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img",
    "input", "link", "meta", "param", "source", "track", "wbr",
}


class FetchError(Exception):
    """单个引擎抓取失败，可换下一个引擎，不算致命。"""


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def curl_base():
    curl = shutil.which("curl")
    if not curl:
        raise FetchError("找不到 curl，无法按浏览器方式访问搜索引擎")
    return curl


def run_curl(args):
    proc = subprocess.run([curl_base()] + args, capture_output=True)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise FetchError(err or f"curl 退出码 {proc.returncode}")
    return proc.stdout.decode("utf-8", "replace")


def browser_args(referer, extra=()):
    # 搜索引擎会按客户端指纹返回不同结果。Python 自带请求拿到的是泛化结果，
    # curl 加上浏览器请求头才和浏览器一致。
    return [
        "-sL", "--compressed", "--http2",
        "-A", UA,
        "-H", "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "-H", "Accept-Language: zh-CN,zh;q=0.9",
        "-e", referer,
        "--max-time", "15",
        "--max-filesize", "2000000",
    ] + list(extra)


def fetch(url, referer="https://www.so.com/", extra=()):
    return run_curl(browser_args(referer, extra) + [url])


def clean(text):
    text = html_mod.unescape(text)
    text = text.replace("\xa0", " ").replace("​", "")
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------- 360

class SoParser(HTMLParser):
    """解析 360 搜索结果页：li.res-list 块里的 h3.res-title 与 p.res-desc。

    跳转链接 so.com/link 的真实地址放在 data-mdurl 属性里，优先取它。
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self.cur = None
        self.depth = 0
        self.skip = 0
        self.in_title = False
        self.in_snip = False

    def handle_starttag(self, tag, attrs):
        ad = dict(attrs)
        classes = (ad.get("class") or "").split()
        if self.cur is None:
            if tag == "li" and "res-list" in classes:
                self.cur = {"title": "", "url": "", "snippet": ""}
                self.depth = 1
            return
        if tag not in VOID_TAGS:
            self.depth += 1
        if tag in ("script", "style"):
            self.skip += 1
        if tag == "h3" and "res-title" in classes:
            self.in_title = True
        if tag == "p" and "res-desc" in classes:
            self.in_snip = True
        if tag == "a" and not self.cur["url"]:
            href = ad.get("data-mdurl") or ad.get("href") or ""
            if href.startswith("http"):
                self.cur["url"] = href

    def handle_endtag(self, tag):
        if self.cur is None:
            return
        if tag == "h3":
            self.in_title = False
        if tag == "p":
            self.in_snip = False
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        self.depth -= 1
        if tag == "li" and self.depth <= 0:
            self.items.append(self.cur)
            self.cur = None

    def handle_data(self, data):
        if self.cur is None or self.skip or not (self.in_title or self.in_snip):
            return
        if self.in_title:
            self.cur["title"] += data
        elif self.in_snip:
            self.cur["snippet"] += data


def collect(items, limit):
    results = []
    seen = set()
    for item in items:
        title = clean(item["title"])
        link = item["url"]
        # 丢掉没有标题、非直链的项（跳转链接解不出真实地址时没有保留价值）
        if not title or not link.startswith("http"):
            continue
        if "so.com/link" in link or "baidu.com/link" in link:
            continue
        if link in seen:
            continue
        seen.add(link)
        results.append({"title": title, "url": link, "snippet": clean(item["snippet"])})
        if len(results) >= limit:
            break
    return results


def search_so(query, limit):
    url = "https://www.so.com/s?" + urllib.parse.urlencode({"q": query, "pn": "1"})
    parser = SoParser()
    parser.feed(fetch(url))
    return collect(parser.items, limit)


# ---------------------------------------------------------------- 百度

# 结果块以 class="result"（含 result-op）开头的 div 划界，mu 属性是真实地址
BAIDU_BLOCK_RE = re.compile(r'<div[^>]*\bclass="result[^"]*"[^>]*>')


def parse_baidu(html):
    starts = [m.start() for m in BAIDU_BLOCK_RE.finditer(html)]
    starts.append(len(html))
    items = []
    for i in range(len(starts) - 1):
        block = html[starts[i]:starts[i + 1]]
        mu = re.search(r'\bmu="([^"]+)"', block)
        url = html_mod.unescape(mu.group(1)) if mu else ""
        if not url.startswith("http"):
            continue
        title = ""
        hm = re.search(r"<h3[^>]*>(.*?)</h3>", block, re.S)
        if hm:
            am = re.search(r"<a[^>]*>(.*?)</a>", hm.group(1), re.S)
            if am:
                title = clean(re.sub(r"<[^>]+>", "", am.group(1)))
        # 摘要藏在 summary-bottom 区域，页面没有统一 class，直接抽文本节点
        snippet = ""
        si = block.find("summary-bottom")
        if si != -1:
            tail = re.sub(r"<script.*?</script>", " ", block[si:si + 6000], flags=re.S)
            tail = re.sub(r"<!--.*?-->", " ", tail, flags=re.S)
            texts = [clean(t) for t in re.findall(r">([^<>]+)<", tail)]
            snippet = clean(" ".join(t for t in texts if t))
        items.append({"title": title, "url": url, "snippet": snippet})
    return items


def search_baidu(query, limit):
    # 直连 /s 会命中"安全验证"，必须先访问首页拿 BAIDUID cookie
    with tempfile.TemporaryDirectory() as tmp:
        jar = os.path.join(tmp, "cookies.txt")
        run_curl(browser_args("https://www.baidu.com/") + [
            "-c", jar, "-o", os.devnull, "--max-time", "10",
            "https://www.baidu.com/",
        ])
        html = run_curl(browser_args(
            "https://www.baidu.com/",
            extra=(
                "-b", jar,
                "-H", "Sec-Fetch-Dest: document",
                "-H", "Sec-Fetch-Mode: navigate",
                "-H", "Sec-Fetch-Site: same-origin",
            ),
        ) + ["https://www.baidu.com/s?" + urllib.parse.urlencode({"wd": query, "rn": "10"})])
    if "安全验证" in html and "<h3" not in html:
        raise FetchError("百度要求安全验证，本轮跳过")
    return collect(parse_baidu(html), limit)


# ---------------------------------------------------------------- 主流程

def as_int(value, default):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number


def main():
    try:
        args = json.load(sys.stdin)
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    query = clean(str(args.get("query") or ""))
    if not query:
        fail("query 不能为空")
    if len(query) > 200:
        fail("query 过长")
    limit = min(10, max(1, as_int(args.get("limit"), 8)))

    engines = [
        ("baidu", search_baidu),
        ("so-360", search_so),
    ]

    results = []
    engine = None
    errors = []
    for name, fn in engines:
        try:
            results = fn(query, limit)
        except Exception as exc:  # 单引擎失败换下一个，不算致命
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
            continue
        if results:
            engine = name
            break
    if not results:
        detail = "；".join(errors) if errors else "所有引擎都没有返回结果"
        fail("所有搜索引擎都没有返回结果（" + detail + "），请换个关键词或稍后再试")

    out = {
        "ok": True,
        "engine": engine,
        "query": query,
        "results": results,
    }
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
