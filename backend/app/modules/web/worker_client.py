"""Own the source/frozen DDGS worker and reclaim its process tree on stop."""

import asyncio
import json
import os
import signal
import sys
from pathlib import Path


def worker_command() -> list[str]:
    """Use a separately frozen worker in production and the project runtime in development."""
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).parent / "search" / "agent-search.exe")]
    return [sys.executable, "-I", str(Path(__file__).with_name("worker.py"))]


async def search_worker(query: str, backend: str, region: str, limit: int, timeout: int) -> list[dict]:
    """Execute DDGS with a real cancellation boundary rather than an uncancellable thread."""
    process = await asyncio.create_subprocess_exec(*worker_command(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env={key: value for key, value in os.environ.items() if not key.startswith("AGENT_")}, creationflags=0x08000200 if os.name == "nt" else 0, start_new_session=os.name != "nt")
    try:
        payload = {"query": query, "backend": backend, "region": region, "limit": limit, "timeout": timeout}
        output, _ = await asyncio.wait_for(process.communicate(json.dumps(payload).encode()), timeout=timeout + 3)
        if process.returncode != 0 or len(output) > 256000:
            raise ValueError("DDGS 搜索进程失败或输出过大")
        value = json.loads(output)
        if value.get("error"):
            raise ValueError(value["error"])
        return value.get("results", [])
    except (TimeoutError, json.JSONDecodeError) as error:
        raise ValueError("DDGS 搜索超时或返回格式无效") from error
    finally:
        if process.returncode is None:
            if os.name == "nt":
                killer = await asyncio.create_subprocess_exec(str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/taskkill.exe"), "/PID", str(process.pid), "/T", "/F", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, creationflags=0x08000000)
                await killer.wait()
            else:
                os.killpg(process.pid, signal.SIGKILL)
            if process.returncode is None:
                process.kill()
            await process.wait()
