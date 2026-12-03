"""Execute a user-approved standard-library tool in an isolated Python interpreter."""

import contextlib
import hashlib
import io
import json
from pathlib import Path
import runpy
import sys


def main() -> None:
    """Read JSON parameters and emit only the tool's JSON result."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from raven_guard import install_skill_write_guard
    install_skill_write_guard()
    arguments = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    with contextlib.redirect_stdout(io.StringIO()):
        if len(sys.argv) > 2:
            source = Path(sys.argv[1])
            content = source.read_bytes()
            if hashlib.sha256(content).hexdigest() != sys.argv[2]:
                raise ValueError("工具源码已变化，请重新审核")
            module = {"__name__": "tool", "__file__": str(source), "__package__": "", "__spec__": None}
            exec(compile(content, str(source), "exec"), module)
        else:
            module = runpy.run_path(sys.argv[1], run_name="tool")
        result = module["main"](arguments)
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8"))


if __name__ == "__main__":
    main()
