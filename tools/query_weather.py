#!/usr/bin/env python3
"""抓取天气网页面，用正则取出当前天气，多日预报再读取页面所用的数据接口。"""
from raven_runtime import cli, result_entry, workspace
import json
import os
import re
import ssl
import sys
import urllib.request


UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
RANGES = {"today": 0, "7": 7, "15": 15, "30": 30}


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def url_context():
    for path in ("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem"):
        if os.path.isfile(path):
            return ssl.create_default_context(cafile=path)
    return ssl.create_default_context()


def fetch(url, referer):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/json",
        "Referer": referer,
    })
    with urllib.request.urlopen(req, timeout=20, context=url_context()) as resp:
        return resp.read().decode("utf-8", "replace")


def text_of(pattern, html, flags=0):
    match = re.search(pattern, html, flags)
    return re.sub(r"\s+", " ", match.group(1)).strip() if match else ""


def parse_now(html):
    block = text_of(r'<dl class="weather_info">(.*?)<div class="right">', html, re.S)
    source = block or html
    name = text_of(r"<h1>([^<]+)</h1>", source)
    date = text_of(r'<dd class="week">([^<]+)</dd>', source)
    temp = text_of(r'<p class="now"><b>([^<]+)</b>', source)
    condition = text_of(r"<span><b>([^<]+)</b>", source)
    span = text_of(r"<span><b>[^<]+</b>([^<]*)</span>", source)
    humidity = text_of(r"湿度：([^<]+)", source)
    wind = text_of(r"风向：([^<]+)", source)
    uv = text_of(r"紫外线：([^<]+)", source)
    aqi = text_of(r"空气质量：([^<]+)", source)
    pm = text_of(r"PM:\s*([^<]+)", source)
    sunrise = text_of(r"日出:\s*([0-9:]+)", source)
    sunset = text_of(r"日落:\s*([0-9:]+)", source)
    summary = text_of(r'<div class="weaone_ba">([^<]+)</div>', html)
    if not (temp or condition or summary):
        return None
    return {
        "city": name.replace("天气", "").strip(),
        "date": date,
        "temp_c": temp,
        "condition": condition,
        "range": span.strip(),
        "humidity": humidity,
        "wind": wind,
        "uv": uv,
        "aqi": aqi,
        "pm": pm,
        "sunrise": sunrise,
        "sunset": sunset,
        "summary": summary,
    }


def parse_days(payload, limit):
    rows = []
    for item in (payload.get("data") or [])[:limit]:
        if not isinstance(item, dict):
            continue
        date = item.get("date") or ""
        if item.get("y") and item.get("m") and item.get("d"):
            date = f"{item['y']}-{item['m']}-{item['d']}"
        rows.append({
            "date": date,
            "week": item.get("week") or "",
            "weather": item.get("weather") or "",
            "low_c": item.get("ltemp") or "",
            "high_c": item.get("htemp") or "",
            "wind": " ".join(part for part in (item.get("WD") or "", item.get("WS") or "") if part),
            "humidity": item.get("SD") or "",
            "aqi": item.get("aqi") or "",
        })
    return rows


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    city = str(args.get("city") or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9]+", city):
        fail("city 需要天气网使用的城市拼音，例如 hefei、beijing")
    days = str(args.get("days") or "today").strip().lower()
    if days not in RANGES:
        fail("days 只能是 today、7、15、30")
    page = f"https://www.tianqi.com/{city}/" if days == "today" else f"https://www.tianqi.com/{city}/{days}/"
    try:
        html = fetch(page, "https://www.tianqi.com/")
    except Exception as exc:
        fail("打开天气页失败: " + str(exc))
    if "天气" not in html and "var prov" not in html:
        fail(f"没有找到城市 {city}，请确认拼音")
    now = {key: value for key, value in (parse_now(html) or {}).items() if value}
    if days == "today" and not now:
        fail("页面没有可识别的实时天气，请使用 web_search 查询并核验")
    if not now.get("city"):
        now["city"] = text_of(r"var city_name\s*=\s*'([^']+)'", html) or city
    result = {"ok": True, "city": now.get("city") or city, "city_pinyin": city, "days": days, "now": now}
    if RANGES[days]:
        prov = text_of(r"var prov\s*=\s*'(\d+)'", html)
        if not prov:
            fail("天气页里没有找到城市编号")
        try:
            payload = json.loads(fetch("https://www.tianqi.com/tianqi/tianqidata/" + prov, page))
        except Exception as exc:
            fail("读取天气预报数据失败: " + str(exc))
        if payload.get("code") != 200:
            fail("天气预报数据返回异常")
        result["forecast"] = parse_days(payload, RANGES[days])
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    cli(main)
