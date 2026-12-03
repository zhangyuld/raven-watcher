#!/usr/bin/env python3
"""查询当前公网 IPv4。"""
from raven_runtime import cli, result_entry, workspace
import json
import os
import ssl
import sys
import urllib.request


def url_context():
    for path in ("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem"):
        if os.path.isfile(path):
            return ssl.create_default_context(cafile=path)
    return ssl.create_default_context()


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(1)


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        params
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")
    req = urllib.request.Request("https://ipv4.jsonip.com/", headers={"User-Agent": "Raven-Watcher", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15, context=url_context()) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as exc:
        fail("查询 IP 失败: " + str(exc))
    ip = str((data or {}).get("ip") or "").strip()
    if not ip:
        fail("接口没有返回 IP")
    print(json.dumps({"ok": True, "ip": ip}, ensure_ascii=False))


if __name__ == "__main__":
    cli(main)
