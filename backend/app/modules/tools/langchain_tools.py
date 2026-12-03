"""Adapt the local capability registry to LangChain's typed async tool interface."""

from typing import Any
from collections.abc import Callable, Awaitable
from langchain.tools import tool
from langchain_core.tools import BaseTool
from app.modules.tools.service import ToolRegistry
from app.modules.web.service import WebService


def build_tool(registry: ToolRegistry, schema: dict, web: WebService | None, knowledge: Callable[..., Awaitable[str]] | None = None, handlers: dict[str, Callable[..., Awaitable[str]]] | None = None) -> BaseTool:
    """Bind one schema to an async registry call while keeping keys outside tool arguments."""
    definition = schema["function"]
    name = definition["name"]

    async def execute(**arguments: Any) -> str:
        """Execute a validated capability using its run-scoped web connection."""
        if name == "knowledge_search" and knowledge:
            return await knowledge(**arguments)
        if handlers and name in handlers:
            return await handlers[name](**arguments)
        return await registry.execute(name, arguments, web) if web else await registry.execute(name, arguments)

    return tool(name, description=definition["description"], args_schema=definition["parameters"])(execute)


def build_tools(registry: ToolRegistry, schemas: list[dict], web: WebService | None, knowledge: Callable[..., Awaitable[str]] | None = None, handlers: dict[str, Callable[..., Awaitable[str]]] | None = None) -> dict[str, BaseTool]:
    """Refresh the available LangChain tools after a workflow is registered during this run."""
    return {schema["function"]["name"]: build_tool(registry, schema, web, knowledge, handlers) for schema in schemas}
