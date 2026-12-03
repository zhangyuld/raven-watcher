"""Build-time curated dependencies; never install packages at runtime."""
import importlib
from types import ModuleType


def ensure(module: str) -> ModuleType:
    """Load a dependency or report an actionable packaging error."""
    try:
        return importlib.import_module(module)
    except ImportError as error:
        raise ValueError(f"缺少工具依赖 {module}，请安装项目工具依赖或重新构建应用") from error
