#!/usr/bin/env python3
"""按公网 IP 查询所在省份和城市，默认查当前网络，也可指定 IPv4 地址。"""
from raven_runtime import cli, result_entry, workspace
import json
import os
import ssl
import sys
import urllib.parse
import urllib.request


def url_context():
    for path in ("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem"):
        if os.path.isfile(path):
            return ssl.create_default_context(cafile=path)
    return ssl.create_default_context()


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


def valid_ipv4(ip):
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    for p in parts:
        if not p.isdigit() or len(p) > 3:
            return False
        if int(p) > 255:
            return False
    return True


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        args = params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    ip = str(args.get("ip") or "").strip()
    url = "https://ip9.com.cn/get"
    if ip:
        if not valid_ipv4(ip):
            fail("ip 参数必须是合法的 IPv4 地址，如 223.5.5.5")
        url += "?" + urllib.parse.urlencode({"ip": ip})
    req = urllib.request.Request(url, headers={"User-Agent": "Raven-Watcher", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15, context=url_context()) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as exc:
        fail("查询位置失败: " + str(exc))
    info = (data or {}).get("data") or {}
    if data.get("ret") != 200 or not info.get("prov"):
        fail("位置接口没有返回省份和城市" + ("，可换一个 IP 重试" if ip else ""))
    print(json.dumps({
        "ok": True,
        "ip": info.get("ip") or "",
        "prov": info.get("prov") or "",
        "city": info.get("city") or "",
    }, ensure_ascii=False))


if __name__ == "__main__":
    cli(main)
