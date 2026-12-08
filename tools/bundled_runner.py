"""Load curated tools without changing the isolated generated-tool runner."""
import contextlib
import io
import os
import runpy
from pathlib import Path
import sys


def main() -> None:
    """Add explicit bundled helper and dependency paths, then invoke main(params)."""
    root = Path(__file__).resolve().parent
    sys.path.insert(0, str(root))
    sys.path.insert(1, sys.argv[2] if len(sys.argv) > 2 else str(root / "pydeps"))
    from raven_runtime import cli
    from raven_guard import install, install_scoped_read_guard, install_skill_write_guard
    script = (root / sys.argv[1]).resolve()
    if script.parent != root or script.suffix != ".py":
        raise ValueError("无效的内置工具入口")
    install_skill_write_guard()
    if os.environ.get("RAVEN_WRITE_ROOTS"):
        install_scoped_read_guard(str(script))
        install(enforce_processes=False)
    with contextlib.redirect_stdout(io.StringIO()):
        module = runpy.run_path(str(script), run_name="raven_tool")
    cli(module["main"])


if __name__ == "__main__":
    main()
