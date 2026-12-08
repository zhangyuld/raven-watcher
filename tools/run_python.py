# -*- coding: utf-8 -*-
"""运行本地 Python 脚本并返回输出。
入参（stdin JSON）：{"path": "...", "args": [...], "timeout": 55}
出参（stdout JSON）：{"ok": bool, "exit_code": int, "stdout": str, "stderr": str}

安全限制：聊天任务的目标脚本通过 raven_guard 限制文件读取和枚举范围；
聊天任务的写入和删除限制为后端指定的工作区。
聊天任务启动的子进程通过后端校验工作目录和显式目录参数。
审计钩子不是完整沙箱，仅运行可信脚本。
"""
from raven_runtime import cli, result_entry, workspace
import json
import os
from pathlib import Path
import subprocess
import sys
from raven_process import run_script

MAX_OUT = 15000   # 目标脚本 stdout 字符上限；整个工具响应另受后端字节限制
MAX_ERR = 4000

# 目标脚本用 -c 引导执行：先装 raven_guard 审计钩子，再用 runpy 按正常脚本语义运行。
# python -c CODE arg1 arg2 时 sys.argv = ['-c', 'arg1', 'arg2']，
# 故这里把 argv 重排成 [脚本路径, ...参数] 再交给 runpy。
BOOTSTRAP = (
    "import runpy, sys\n"
    "from pathlib import Path\n"
    "import raven_guard, raven_command\n"
    "sys.argv = sys.argv[1:]\n"
    "raven_guard.install_scoped_read_guard(sys.argv[0])\n"
    "approve = raven_command.install_command_approval(Path(sys.argv[0]))\n"
    "raven_guard.install_skill_write_guard()\n"
    "raven_guard.install(approve_command=approve, track_output=raven_command.track_output)\n"
    "runpy.run_path(sys.argv[0], run_name='__main__')\n"
)

def clip(s, limit):
    if len(s) <= limit:
        return s, False
    half = limit // 2
    return s[:half] + "\n...[中间输出已省略]...\n" + s[-half:], True

def fail(msg):
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    return 0


def failure_detail(stdout: str, stderr: str) -> str:
    """Recover a concise reason from stderr or a structured CLI result."""
    if detail := next((line.strip() for line in reversed(stderr.splitlines()) if line.strip()), ""):
        return detail[:1000]
    try:
        payload = json.loads(stdout)
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        for key in ("problem", "error", "message", "detail"):
            detail = payload.get(key)
            if isinstance(detail, str) and detail.strip():
                return detail.strip()[:1000]
    return next((line.strip()[:1000] for line in reversed(stdout.splitlines()) if line.strip()), "没有输出")

@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        req = params
    except Exception as e:
        return fail("入参不是合法 JSON：%s" % e)

    path = str(req.get("path") or "").strip()
    if not path:
        return fail("缺少 path 参数")
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = str(workspace() / path)
    if not os.path.isfile(path):
        return fail("文件不存在：%s" % path)
    script = Path(path).resolve(strict=True)

    try:
        timeout = int(req.get("timeout") or (900 if os.environ.get("RAVEN_COMMAND_APPROVAL") else 55))
    except Exception:
        timeout = 55
    timeout = max(5, min(timeout, 1800 if os.environ.get("RAVEN_COMMAND_APPROVAL") else 55))

    args = [str(a) for a in (req.get("args") or [])]

    here = os.path.dirname(os.path.abspath(__file__))
    env = dict(os.environ)
    pydeps = os.path.join(here, "pydeps")
    paths = []
    if os.path.isdir(pydeps):
        paths.append(pydeps)
    paths.append(here)  # 让引导代码能 import 到 raven_guard
    paths.extend(value for value in sys.path if value and value.endswith("site-packages"))
    env["PYTHONPATH"] = os.pathsep.join(paths) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"

    try:
        p = run_script(
            [sys.executable, "-I", "-S", "-X", "utf8", "-u", "-c", "import sys\nsys.path[:0] = " + repr(paths) + "\n" + BOOTSTRAP,
             str(script), *args],
             timeout=timeout, env=env, cwd=os.environ.get("RAVEN_COMMAND_WORKSPACE") or str(script.parent),
        )
    except subprocess.TimeoutExpired:
        return fail("脚本执行超过 %d 秒，已被终止" % timeout)
    except Exception as e:
        return fail("启动失败：%s" % e)

    out, out_cut = clip(p.stdout or "", MAX_OUT)
    err, err_cut = clip(p.stderr or "", MAX_ERR)
    res = {"ok": p.returncode == 0, "exit_code": p.returncode,
           "stdout": out, "stderr": err}
    if out_cut:
        res["stdout_truncated"] = True
    if err_cut:
        res["stderr_truncated"] = True
    if p.returncode != 0:
        detail = failure_detail(p.stdout or "", p.stderr or "")
        res["error"] = "脚本以退出码 %d 结束：%s" % (p.returncode, detail)
    print(json.dumps(res, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    cli(main)
