from pathlib import Path
import subprocess
import sys

DEFAULT_SCRIPT = Path(__file__).resolve().parents[3] / "skills" / "git-workflow" / "scripts" / "git_workflow.py"

def main(params):
    repo = params["repo"]
    if not Path(repo).is_absolute():
        return {"error": "Repository path must be absolute"}
    message = params.get("message") or ""
    cmd = [sys.executable, str(DEFAULT_SCRIPT), "commit", "--repo", repo, "--message", message, "--all"]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout[-10000:],
        "stderr": proc.stderr[-4000:],
        "cmd": " ".join(cmd),
    }
