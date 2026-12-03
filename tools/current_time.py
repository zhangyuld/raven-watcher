#!/usr/bin/env python3
"""获取当前时间。优先从网络取（HTTP Date 响应头），网络不可用时降级为本机时间。

入参：无。
出参：ok 为 true 时返回本地时区下的当前时间，以及来源（network / local）。
"""
import json
import os
import ssl
import sys
import urllib.request
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

UA = "xiling-assistant"
# 取这些站点的 HTTP Date 头即可，广泛可用、不需要任何接口密钥。
URLS = [
    "https://www.baidu.com",
    "https://www.qq.com",
    "https://www.bing.com",
    "https://www.taobao.com",
]

WEEKDAY = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    sys.stderr.write(message + "\n")
    raise SystemExit(1)


def url_context():
    """跨平台构造校验证书的 SSL 上下文。"""
    for path in ("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem"):
        if os.path.isfile(path):
            return ssl.create_default_context(cafile=path)
    try:
        import certifi  # Windows 上常用 certifi 提供证书
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    return ssl.create_default_context()


def fetch_network_time(timeout=4):
    """依次访问备选站点，读到 HTTP Date 头就转成 UTC。全部失败返回 None。"""
    ctx = url_context()
    for url in URLS:
        date = None
        try:  # 优先 HEAD，服务端不支持时退回 GET
            req = urllib.request.Request(url, method="HEAD",
                                         headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                date = resp.headers.get("Date")
        except Exception:
            try:
                req = urllib.request.Request(url,
                                             headers={"User-Agent": UA, "Accept": "*/*"})
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                    date = resp.headers.get("Date")
            except Exception:
                continue
        if not date:
            continue
        try:
            # HTTP Date 一律为 GMT，parsedate 得到的是 UTC 日期时间
            return parsedate_to_datetime(date).astimezone(timezone.utc)
        except (TypeError, ValueError):
            continue
    return None


def fmt_offset(off):
    if off is None:
        return ""
    total = int(off.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    h, m = total // 3600, (total % 3600) // 60
    return "%s%02d:%02d" % (sign, h, m)


def main():
    try:
        json.load(sys.stdin)  # 本工具无参数，仅校验入参是合法 JSON
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")

    offset = datetime.now().astimezone().utcoffset() or timedelta(0)

    utc = fetch_network_time()
    if utc is not None:
        source = "network"
        # 用网络校出的绝对时刻，换算到本机时区
        local = utc.astimezone(timezone(offset))
        # 本机时钟相对网络时钟的偏差（在同一时区口径下比较）
        clock_offset = int((datetime.now() - local.replace(tzinfo=None)).total_seconds())
    else:
        source = "local"
        local = datetime.now().astimezone()
        utc = local.astimezone(timezone.utc)
        clock_offset = 0

    print(json.dumps({
        "ok": True,
        "source": source,
        "time": local.strftime("%Y-%m-%d %H:%M:%S"),
        "iso": local.isoformat(sep="T", timespec="seconds"),
        "date": local.strftime("%Y-%m-%d"),
        "weekday": WEEKDAY[local.weekday()],
        "timezone": fmt_offset(local.utcoffset()),
        "utc": utc.strftime("%Y-%m-%d %H:%M:%S"),
        "timestamp": int(local.timestamp()),
        "clock_offset_seconds": clock_offset,  # 本机时钟相对网络时间的偏差（秒）
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()