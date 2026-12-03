"""Stage exact curated dependencies from the prepared project virtual environment."""
import importlib.metadata
import importlib.util
from pathlib import Path
import shutil
import sys


def main() -> None:
    """Copy reviewed packages without requiring pip in the runtime or venv."""
    destination = Path(sys.argv[1]).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    requirements = Path(__file__).resolve().parents[1] / "backend/requirements-tools.txt"
    for line in requirements.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        name, version = line.split("==")
        if importlib.metadata.version(name) != version:
            raise ValueError(f"工具依赖版本不匹配：{name}，请重新安装 requirements-lock.txt")
        module = importlib.util.find_spec(name)
        if module is None or module.origin is None:
            raise ValueError(f"缺少工具依赖 {name}")
        source = Path(module.origin).parent
        shutil.copytree(source, destination / source.name, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    print("Curated tool dependencies staged")


if __name__ == "__main__":
    main()
