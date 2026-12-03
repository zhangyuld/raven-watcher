"""Standalone DDGS worker so cancellation can terminate synchronous search and its threads."""

import contextlib
import io
import json
import sys


def main() -> None:
    """Perform one bounded search and return only normalized JSON on stdout."""
    if "--check" in sys.argv:
        from ddgs.ddgs import DDGS
        from importlib.metadata import version
        DDGS(timeout=1)
        print(json.dumps({"status": "ready", "ddgs": version("ddgs")}))
        return
    try:
        params = json.loads(sys.stdin.buffer.read(16000))
        from ddgs import DDGS
        with contextlib.redirect_stdout(io.StringIO()):
            rows = DDGS(timeout=params["timeout"]).text(params["query"], region=params["region"], backend=params["backend"], max_results=params["limit"])
        results = [{"title": str(row.get("title", ""))[:500], "url": str(row.get("href", ""))[:4000], "content": str(row.get("body", ""))[:6000], "published_at": ""} for row in rows[:params["limit"]]]
        output = {"results": results}
    except Exception:
        output = {"error": "DDGS 搜索失败、超时或受到限流，可更换引擎后重试"}
    sys.stdout.buffer.write(json.dumps(output, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
