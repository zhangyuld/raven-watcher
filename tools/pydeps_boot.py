"""Load dependencies prepared by the desktop initializer."""
import importlib
from types import ModuleType


def ensure(module: str) -> ModuleType:
    """Load a dependency or report an actionable packaging error."""
    try:
        return importlib.import_module(module)
    except ImportError as error:
        raise ValueError(f"缺少工具依赖 {module}，请检查渡鸦的 Python 环境是否已初始化") from error
