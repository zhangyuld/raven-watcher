#!/usr/bin/env python3
"""按快递网页面的方式查询单号：先取 cookie，再识别公司并提交查询。"""
from raven_runtime import cli, result_entry, workspace
import json
import os
import re
import ssl
import sys
import time
import urllib.request
from http.cookiejar import CookieJar


HOME = "https://www.kuaidi.com/"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
STATUS = {
    0: "暂无结果",
    1: "查询成功",
    2: "接口异常",
    3: "在途",
    4: "揽件",
    5: "疑难",
    6: "已签收",
    7: "退签",
    8: "派件",
    9: "退回",
}


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def url_context():
    for path in ("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem"):
        if os.path.isfile(path):
            return ssl.create_default_context(cafile=path)
    return ssl.create_default_context()


def opener():
    jar = CookieJar()
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar),
        urllib.request.HTTPSHandler(context=url_context()),
    )


def request(op, url, data=None):
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA,
        "Referer": HOME,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "*/*",
    })
    if data is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with op.open(req, timeout=20) as resp:
        return resp.read().decode("utf-8", "replace")


def encode_number(number):
    return number.replace("-", "[")


def detect(op, number):
    raw = request(op, HOME + "index-ajaxselectinfo-" + encode_number(number) + ".html")
    data = json.loads(raw)
    if not isinstance(data, dict) or not data:
        return []
    items = []
    for key, item in data.items():
        if not isinstance(item, dict) or not item.get("exname"):
            continue
        try:
            order = int(key)
        except ValueError:
            order = 999
        items.append((order, item))
    items.sort(key=lambda pair: pair[0])
    return [item for _, item in items]


def query_one(op, number, exname):
    stamp = str(int(time.time() * 1000))
    url = HOME + "index-ajaxselectcourierinfo-" + encode_number(number) + "-" + exname + "-KDQUERY" + stamp + ".html"
    raw = request(op, url, data=b"")
    return json.loads(raw)


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    number = re.sub(r"\s+", "", str(args.get("number") or ""))
    if not re.fullmatch(r"[A-Za-z0-9-]{5,40}", number):
        fail("快递单号只允许字母、数字和短横线，且不少于 5 位")
    company = re.sub(r"[^A-Za-z0-9]", "", str(args.get("company") or ""))
    op = opener()
    try:
        request(op, HOME)
        companies = detect(op, number)
    except Exception as exc:
        fail("访问快递网失败: " + str(exc))
    if company:
        chosen = [company]
    else:
        chosen = [item["exname"] for item in companies[:3]]
    if not chosen:
        fail("快递网没有识别出快递公司，可以在 company 里指定公司代码后重试")
    last = None
    for exname in chosen:
        try:
            last = query_one(op, number, exname)
        except Exception as exc:
            last = {"success": False, "reason": str(exc), "company": exname}
        if last.get("success"):
            events = []
            for row in last.get("data") or []:
                if isinstance(row, dict):
                    events.append({"time": row.get("time") or "", "context": row.get("context") or ""})
            status = STATUS.get(int(last.get("status") or 0), "未知")
            print(json.dumps({
                "ok": True,
                "number": last.get("nu") or number,
                "company": last.get("company") or exname,
                "company_code": last.get("companytype") or exname,
                "status": status,
                "phone": last.get("phone") or "",
                "events": events,
            }, ensure_ascii=False))
            return
    names = [{"code": item.get("exname"), "name": item.get("name")} for item in companies[:8]]
    print(json.dumps({
        "ok": False,
        "error": (last or {}).get("reason") or "没有查到物流信息",
        "number": number,
        "candidates": names,
    }, ensure_ascii=False))


if __name__ == "__main__":
    cli(main)
