"""Bounded subprocess capture for explicitly enabled trusted Python scripts."""
from __future__ import annotations

import subprocess
import os
import threading
from typing import Any


def terminate_script(process: subprocess.Popen[bytes]) -> None:
    """Terminate the script and its descendants on the Windows host."""
    if os.name == "nt" and process.poll() is None:
        taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        try:
            subprocess.run([taskkill, "/PID", str(process.pid), "/T", "/F"], timeout=2,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=0x08000000, check=True)
            return
        except (OSError, subprocess.SubprocessError):
            pass
    process.kill()


def run_script(command: list[str], *, timeout: int, env: dict[str, str], cwd: str | None) -> subprocess.CompletedProcess[str]:
    """Terminate scripts on timeout or excessive output instead of buffering indefinitely."""
    buffers = [bytearray(), bytearray()]
    exceeded = threading.Event()
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=cwd, creationflags=0x08000000 if os.name == 'nt' else 0)

    def drain(stream: Any, index: int, limit: int) -> None:
        """Read both pipes concurrently with a fixed byte budget."""
        while chunk := stream.read(4096):
            remaining = limit - len(buffers[index])
            buffers[index].extend(chunk[:max(0, remaining)])
            if len(chunk) > remaining:
                exceeded.set()
                try:
                    terminate_script(process)
                except OSError:
                    pass
                break
        stream.close()

    readers = [threading.Thread(target=drain, args=(process.stdout, 0, 60000), daemon=True), threading.Thread(target=drain, args=(process.stderr, 1, 16000), daemon=True)]
    for reader in readers:
        reader.start()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        terminate_script(process)
        process.wait()
        raise
    finally:
        for reader in readers:
            reader.join(timeout=2)
    if exceeded.is_set():
        raise ValueError("脚本输出超过限制，已终止")
    return subprocess.CompletedProcess(command, process.returncode, buffers[0].decode('utf-8', 'replace'), buffers[1].decode('utf-8', 'replace'))
