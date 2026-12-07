"""LangGraph owns agent routing; LangChain owns model messages, chunks and tool invocations."""

import asyncio
import json
import re
import time
from collections.abc import Callable, Awaitable
from typing import Literal, TypedDict
from uuid import uuid4
from jsonschema.exceptions import ValidationError
from langchain_core.messages import BaseMessage, AIMessage, AIMessageChunk, ToolMessage, SystemMessage, convert_to_messages
from langchain_core.runnables import RunnableConfig
from langgraph.graph import StateGraph, START, END
from app.modules.providers.client import Provider
from app.modules.providers.langchain_model import CompatibleChatModel, final_message
from app.modules.prompts.context import byte_excerpt, text_cost
from app.modules.runs.workspace import WORKSPACE_COMMAND_BLOCKED
from app.modules.skills.service import LOAD_SKILL
from app.modules.tools.service import ToolRegistry
from app.modules.tools.langchain_tools import build_tools
from app.modules.web.service import WebService
from app.infrastructure.storage import now

TOOL_HISTORY_TOKENS = 8_000


def bounded_tool_history(messages: list[BaseMessage], budget: int) -> list[BaseMessage]:
    """Trim oversized older results in the outgoing copy; keep current call/result pairs intact."""
    latest_call = next((index for index in range(len(messages) - 1, -1, -1)
                        if isinstance(messages[index], AIMessage) and (messages[index].tool_calls or messages[index].invalid_tool_calls)), -1)
    tool_indexes = [index for index, message in enumerate(messages) if isinstance(message, ToolMessage) and isinstance(message.content, str)]
    remaining = budget - sum(text_cost(messages[index].content) for index in tool_indexes if index > latest_call)
    if sum(text_cost(messages[index].content) for index in tool_indexes if index < latest_call) <= remaining:
        return messages
    projected = list(messages)
    for index in reversed(tool_indexes):
        if index >= latest_call:
            continue
        message = messages[index]
        cost = text_cost(message.content)
        if cost <= remaining:
            remaining -= cost
            continue
        excerpt = byte_excerpt(message.content, min(600, max(0, remaining - 60)))
        content = "[较早工具结果已压缩]" + ("\n" + excerpt if excerpt else "")
        projected[index] = message.model_copy(update={"content": content})
        remaining -= text_cost(content)
    return projected


class AgentState(TypedDict):
    """Run-local graph state; credentials and service instances are never graph state."""

    messages: list[BaseMessage]
    schemas: list[dict]
    rounds: int
    replanned: bool
    capability_attempted: bool
    repetitions: dict[str, int]
    sources: dict[str, dict[str, str]]
    route: Literal["tools", "verify", "model", "finalize", "finished"]


def read_capability(name: str) -> bool:
    """Only known non-mutating capabilities can be shared by discussion participants."""
    return name in {'read_spreadsheet', 'read_document', 'read_text_file', 'query_express', 'query_ip', 'query_location', 'query_weather', 'web_search', 'web_fetch', 'current_time', 'list_dir', 'find_files', 'file_info', 'lunar_date', 'calc_table', 'probe_table', 'attachment_read', 'knowledge_search', 'memory_search', 'graph_search', LOAD_SKILL}


class AgentGraph:
    """Compile the model/tool/verification cycle with explicit routing and bounded execution."""

    def __init__(self, provider: Provider, tools: ToolRegistry, web: WebService | None, emit: Callable[[dict], None], knowledge: Callable[..., Awaitable[str]] | None = None, handlers: dict[str, Callable[..., Awaitable[str]]] | None = None) -> None:
        """Bind run-scoped services and the existing SSE projection callback."""
        self.model = CompatibleChatModel(provider=provider)
        self.tools, self.web, self.emit = tools, web, emit
        self.knowledge = knowledge
        self.handlers = handlers or {}
        self.registry_enabled = True
        self.automatic_tools = True
        self.workspace_scoped = False
        self.workspace_command_blocked = False
        self.workspace_command_notice_sent = False
        self.unavailable_tool: Callable[[str], Awaitable[None]] | None = None
        self.read_only = False
        self.allow_hosted = True
        self.confirm_tool: Callable[[dict, str], Awaitable[bool]] | None = None
        self.skipped_tools: set[str] = set()
        self.confirmed_tools: set[str] = set()
        self.read_cache: dict[str, str] | None = None
        builder = StateGraph(AgentState)
        builder.add_node("model", self.model_node)
        builder.add_node("tools", self.tools_node)
        builder.add_node("verify", self.verify_node)
        builder.add_node("finalize", self.finalize_node)
        builder.add_edge(START, "model")
        builder.add_conditional_edges("model", self.route, {"tools": "tools", "verify": "verify"})
        builder.add_edge("tools", "model")
        builder.add_conditional_edges("verify", self.route, {"model": "model", "finalize": "finalize"})
        builder.add_edge("finalize", END)
        self.graph = builder.compile(name="fool_agent", interrupt_after=["tools"])

    async def run(self, messages: list[dict], schemas: list[dict]) -> AgentState:
        """Execute the graph without persistent checkpoints or automatic side-effect replay."""
        self.registry_enabled = any(schema["function"]["name"] not in {"knowledge_search", *self.handlers} for schema in schemas)
        state: AgentState = {"messages": convert_to_messages(messages), "schemas": schemas, "rounds": 0, "replanned": False, "capability_attempted": False, "repetitions": {}, "sources": {}, "route": "model"}
        while state["route"] != "finished":
            state = await self.graph.ainvoke(state, config={"callbacks": []})
            # Each segment pauses after the tool node; restarting at model retains all state without a cumulative step ceiling.
            await asyncio.sleep(0)
        return state

    def route(self, state: AgentState) -> str:
        """Select only the next node explicitly returned by the preceding node."""
        return state["route"]

    def report_workspace_command_block(self) -> None:
        """Record the real execution restriction once without creating an approval."""
        if self.workspace_command_blocked and not self.workspace_command_notice_sent:
            self.workspace_command_notice_sent = True
            self.emit({"type": "tool", "text": WORKSPACE_COMMAND_BLOCKED, "level": "info",
                       "capability_notice": "workspace_command_blocked"})

    async def model_node(self, state: AgentState, config: RunnableConfig) -> dict:
        """Stream one LangChain model turn, then route tool calls or the final answer."""
        available = build_tools(self.tools, state["schemas"], self.web, self.knowledge, self.handlers)
        model = self.model.bind_tools(list(available.values())) if available else self.model
        aggregate: AIMessageChunk | None = None
        sources = dict(state["sources"])
        attempted = state["capability_attempted"]

        async def hosted_result(item: dict) -> None:
            """Persist hosted images and surface provider citations through existing events."""
            nonlocal attempted
            if item["type"] == "image_generation_call":
                attempted = True
                encoded = item.get("result")
                if isinstance(encoded, str) and encoded:
                    artifact = await asyncio.to_thread(self.tools.bundled.capture_hosted_image, encoded)
                    self.emit({"type": "tool", "execution_id": uuid4().hex, "execution_stage": "completed",
                               "text": "原生图片生成完成", "artifacts": [artifact]})
                else:
                    self.emit({"type": "tool", "level": "error", "text": "原生生图未返回图片"})
            elif item["type"] == "web_search_call":
                if item.get("status") == "failed":
                    self.emit({"type": "tool", "level": "error", "text": "原生网页搜索失败"})
                else:
                    attempted = True
                    self.emit({"type": "tool", "level": "info", "text": "原生网页搜索已返回"})
            else:
                stamp = now()
                for part in item.get("content", []):
                    collect_sources(part.get("annotations", []), sources, stamp)
                if sources != state["sources"]:
                    self.emit({"type": "sources", "sources": list(sources.values())})

        provider = self.model.provider
        provider.hosted_result = hosted_result if self.allow_hosted and not self.read_only else None
        try:
            window = provider.configuration.context_window_tokens
            tool_budget = min(TOOL_HISTORY_TOKENS, window // 4) if window is not None else TOOL_HISTORY_TOKENS
            async for chunk in model.astream(bounded_tool_history(state["messages"], tool_budget), config=config):
                aggregate = chunk if aggregate is None else aggregate + chunk
                if chunk.additional_kwargs.get('raw_content'):
                    self.emit({'type': 'raw_content', 'text': chunk.additional_kwargs['raw_content']})
                if chunk.content:
                    self.emit({"type": "text", "text": chunk.content})
                reasoning = chunk.additional_kwargs.get("reasoning_content")
                if reasoning:
                    self.emit({"type": "reasoning", "text": reasoning})
        finally:
            provider.hosted_result = None
        if aggregate is None:
            raise ValueError("模型未返回有效响应")
        answer = final_message(aggregate)
        has_calls = bool(answer.tool_calls or answer.invalid_tool_calls)
        if has_calls and not available:
            raise ValueError("模型请求调用工具，但工具能力未启用")
        return {"messages": [*state["messages"], answer], "rounds": state["rounds"] + 1,
                "sources": sources, "capability_attempted": attempted, "route": "tools" if has_calls else "verify"}

    async def tools_node(self, state: AgentState, config: RunnableConfig) -> dict:
        """Invoke LangChain tools, retain actionable failures and register generated capabilities."""
        answer = state["messages"][-1]
        if not isinstance(answer, AIMessage):
            raise ValueError("工具节点缺少模型调用消息")
        available = build_tools(self.tools, state["schemas"], self.web, self.knowledge, self.handlers)
        messages = list(state["messages"])
        repetitions, sources = dict(state["repetitions"]), dict(state["sources"])
        attempted = state["capability_attempted"]
        for call in [*answer.tool_calls, *answer.invalid_tool_calls]:
            name = call.get("name") or "unknown"
            diagnostic_name = name if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}', name) else 'invalid_tool_name'
            started = time.monotonic()
            execution_id = uuid4().hex
            attempted = attempted or name in {"web_search", "web_fetch", "create_tool_workflow"}
            self.emit({"type": "tool", "execution_id": execution_id, "execution_stage": "started", "_diagnostic": {"tool": diagnostic_name, "stage": "started"}, "text": {"memory_search": "正在检索长期记忆", "graph_search": "正在查询知识图谱", "knowledge_search": "正在检索个人知识库", "web_search": "正在联网搜索", "web_fetch": "正在读取网页", "create_tool_workflow": "正在生成并试运行可复用流程"}.get(name, f"正在执行 {name}")})
            try:
                arguments = call["args"]
                if not isinstance(arguments, dict):
                    raise ValueError("工具参数不是有效 JSON 对象，请按 Schema 修正后重试")
                if name not in available and self.registry_enabled and not self.read_only and self.confirm_tool:
                    if name in self.skipped_tools:
                        raise ValueError("用户已跳过未启用的工具，请考虑其他方案")
                    candidate = next((item for item in self.tools.list() if item["name"] == name and not item["enabled"]), None)
                    if candidate:
                        enabled = await self.confirm_tool(candidate, execution_id)
                        if not enabled:
                            self.skipped_tools.add(name)
                            raise ValueError("用户已跳过未启用的工具，请考虑其他方案")
                        self.confirmed_tools.add(name)
                        available = build_tools(self.tools, self.refreshed_schemas(state["schemas"]), self.web, self.knowledge, self.handlers)
                signature = name + json.dumps(arguments, sort_keys=True, ensure_ascii=False)
                repetitions[signature] = repetitions.get(signature, 0) + 1
                if name == "run_python" and name not in available and self.workspace_command_blocked:
                    self.report_workspace_command_block()
                    raise ValueError(WORKSPACE_COMMAND_BLOCKED)
                if name not in available and self.unavailable_tool and name not in self.skipped_tools and any(item["name"] == name for item in self.tools.list()):
                    await self.unavailable_tool(name)
                    self.skipped_tools.add(name)
                if name not in available:
                    raise ValueError("只能调用本轮提供且已启用的工具")
                cacheable = read_capability(name) and name not in {'knowledge_search', 'memory_search', 'graph_search', LOAD_SKILL}
                if self.read_cache is not None and cacheable and signature in self.read_cache:
                    result = self.read_cache[signature]
                else:
                    result = await available[name].ainvoke(arguments, config=config)
                    if self.read_cache is not None:
                        if not read_capability(name):
                            self.read_cache.clear()
                        elif cacheable and isinstance(result, str) and len(result) <= 64000 and len(self.read_cache) < 32 and not json.loads(result).get('error'):
                            self.read_cache[signature] = result
                if name in {"web_search", "web_fetch"} or any(item["name"] == name and item.get("kind") == "workflow" for item in self.tools.list()):
                    collect_sources(json.loads(result), sources)
                    self.emit({"type": "sources", "sources": list(sources.values())})
            except asyncio.CancelledError:
                raise
            except ValidationError:
                result = json.dumps({"error": "参数不符合工具 Schema，请核对参数类型、必填字段和流程引用后重试"}, ensure_ascii=False)
            except (ValueError, SyntaxError) as error:
                result = json.dumps({"error": str(error)[:1200], "next_action": "核对配置或调整参数/来源；不能将失败结果作为事实"}, ensure_ascii=False)
            except Exception:
                result = json.dumps({"error": "工具执行失败或参数不符合要求"}, ensure_ascii=False)
            error = json.loads(result).get("error") if isinstance(result, str) and result.startswith("{") else None
            diagnostics: dict = {}
            if name in {"web_search", "web_fetch"}:
                payload = json.loads(result) if isinstance(result, str) and result.startswith("{") else {}
                arguments = call.get("args")
                diagnostics = {"diagnostics": {"tool": name, "arguments": {key: value for key, value in arguments.items() if key in {"query", "engine", "max_results", "url"}} if isinstance(arguments, dict) else {}, "engine": payload.get("engine"), "duration_ms": round((time.monotonic() - started) * 1000), "error": error, "failures": payload.get("failures", [])}}
            if error:
                self.emit({"type": "tool", "execution_id": execution_id, "execution_stage": "failed", "text": "", "_diagnostic": {"tool": diagnostic_name, "stage": "failed", "duration_ms": round((time.monotonic()-started)*1000)}})
                self.emit({"type": "tool", "execution_id": execution_id, "execution_stage": "failed", "level": "error", "text": f"{name}：{error}", **diagnostics})
                if repetitions.get(name + json.dumps(call.get("args"), sort_keys=True, ensure_ascii=False), 0) > 1:
                    result = json.dumps({"error": error, "next_action": "此调用已重复失败，请更换参数或来源；不要将失败结果当成事实"}, ensure_ascii=False)
            else:
                payload = json.loads(result) if isinstance(result, str) and result.startswith("{") else {}
                summary = f"{name} 执行完成"
                if name == LOAD_SKILL:
                    summary = (f"自动加载技能：{payload['loaded_skill']}" if "loaded_skill" in payload
                               else f"技能已加载：{payload['already_loaded']}")
                self.emit({"type": "tool", "execution_id": execution_id, "execution_stage": "completed", "_diagnostic": {"tool": diagnostic_name, "stage": "completed", "duration_ms": round((time.monotonic()-started)*1000)}, "text": summary, "artifacts": payload.get("artifacts", []), **diagnostics})
            messages.append(ToolMessage(content=result, tool_call_id=call.get("id") or name))
            # A successfully generated workflow is callable even later in the same tool batch.
            available = build_tools(self.tools, self.refreshed_schemas(state["schemas"]), self.web, self.knowledge, self.handlers)
        return {"messages": messages, "repetitions": repetitions, "sources": sources, "capability_attempted": attempted, "schemas": self.refreshed_schemas(state["schemas"])}

    def refreshed_schemas(self, current: list[dict]) -> list[dict]:
        """Keep run-local knowledge scope while refreshing enabled reusable workflows."""
        if self.workspace_scoped:
            existing = {schema["function"]["name"] for schema in current}
            return [*current, *(schema for schema in self.tools.schemas()
                                if schema["function"]["name"] in self.confirmed_tools - existing)]
        local_schemas = [schema for schema in current if schema["function"]["name"] in {"knowledge_search", *self.handlers}]
        local_names = {schema["function"]["name"] for schema in local_schemas}
        registered = [schema for schema in self.tools.schemas() if schema["function"]["name"] not in local_names] if self.registry_enabled else []
        if not self.automatic_tools:
            allowed = {schema["function"]["name"] for schema in current} | self.confirmed_tools
            return [*(schema for schema in registered if schema["function"]["name"] in allowed), *local_schemas]
        result = [*registered, *local_schemas]
        return [schema for schema in result if not self.read_only or read_capability(schema['function']['name'])]

    async def verify_node(self, state: AgentState) -> dict:
        """Audit one premature capability refusal before accepting the answer."""
        answer = state["messages"][-1]
        text = answer.content if isinstance(answer.content, str) else ""
        command_decline = self.workspace_scoped and re.search(
            r"(?:没有|无法|不能|不具备|尚不可用|跑不了)[^。！？\n]{0,45}(?:终端|命令|子进程|隔离)"
            r"|(?:终端|命令|子进程)[^。！？\n]{0,45}(?:不可用|无法执行|不能执行|跑不了)"
            r"|(?:cannot|can't|unable to|no)[^.!?\n]{0,45}(?:command|terminal|shell|subprocess)", text, re.I,
        )
        gap = re.search(r"(?:没有|无法|不能|不具备|办不到).{0,45}(?:工具|联网|查询|搜索|能力)|(?:cannot|can't|unable|don't have).{0,50}(?:tool|search|internet|browse|access)", text, re.I)
        available = {schema["function"]["name"] for schema in state["schemas"]}
        if command_decline:
            if self.workspace_command_blocked:
                self.report_workspace_command_block()
            elif {"workspace_files", "run_python"} <= available and not state["replanned"] and not any(
                signature.startswith("run_python{") for signature in state["repetitions"]
            ):
                self.emit({"type": "reset", "text": ""})
                instruction = SystemMessage(content="本轮可通过 workspace_files、run_python 发起外部命令审批。用户明确要求执行时，请尝试现有能力。请等待命令结果，再判断是否已执行。")
                return {"messages": [*state["messages"], instruction], "replanned": True, "route": "model"}
        if {"web_search", "web_fetch", "create_tool_workflow"} <= available and self.web and self.web.settings.enabled and gap and not state["replanned"] and not state["capability_attempted"]:
            self.emit({"type": "reset", "text": ""})
            self.emit({"type": "tool", "text": "正在复核任务所需能力"})
            instruction = SystemMessage(content="进行一次能力缺口复核：已提供 web_search、web_fetch 和受控流程生成工具。检查原始任务，优先使用已有通用工具获取事实；只有实际调用确认失败或配置缺失才能报告能力限制。不要执行与用户任务无关的操作。")
            return {"messages": [*state["messages"], instruction], "replanned": True, "route": "model"}
        return {"route": "finalize"}

    async def finalize_node(self, state: AgentState) -> dict:
        """Finish without injecting retrieval metadata into the answer body."""
        return {"route": "finished"}


def collect_sources(value: object, sources: dict[str, dict[str, str]], stamp: str = "") -> None:
    """Collect observed search/page URLs, including nested workflow results."""
    if isinstance(value, dict):
        stamp = value.get("retrieved_at", stamp)
        url = value.get("url")
        if stamp and isinstance(url, str) and url.startswith(("http://", "https://")) and (url in sources or len(sources) < 30):
            previous = sources.get(url, {})
            title = value.get("title")
            record = {"url": url, "retrieved_at": stamp}
            if isinstance(title, str) and title.strip():
                record["title"] = title.strip()[:500]
            elif previous.get("title"):
                record["title"] = previous["title"]
            sources[url] = record
        for item in value.values():
            if isinstance(item, (dict, list)):
                collect_sources(item, sources, stamp)
    elif isinstance(value, list):
        for item in value:
            collect_sources(item, sources, stamp)
