"""LangChain chat model for compatible gateways, preserving nonstandard reasoning fields."""

from collections.abc import AsyncIterator, Sequence
from typing import Any
from pydantic import Field, ConfigDict
from langchain_core.callbacks import (
    AsyncCallbackManagerForLLMRun,
    CallbackManagerForLLMRun,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, AIMessage, AIMessageChunk, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from app.modules.providers.client import Provider
from app.modules.providers.content_boundary import clean_spark_content, spark_boundary_enabled
import json


def wire_messages(messages: list[BaseMessage]) -> list[dict]:
    """Serialize LangChain messages without dropping tool IDs or provider reasoning."""
    output: list[dict] = []
    roles = {"human": "user", "system": "system", "ai": "assistant", "tool": "tool"}
    for message in messages:
        entry = {
            "role": roles.get(message.type, message.type),
            "content": message.content,
        }
        if isinstance(message, AIMessage):
            calls = [
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {
                        "name": call["name"],
                        "arguments": json.dumps(call["args"], ensure_ascii=False),
                    },
                }
                for call in message.tool_calls
            ]
            calls.extend(
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {"name": call["name"], "arguments": call["args"] or ""},
                }
                for call in message.invalid_tool_calls
            )
            if calls:
                entry["tool_calls"] = calls
                entry["content"] = message.content or None
            reasoning = message.additional_kwargs.get("reasoning_content")
            if reasoning:
                entry["reasoning_content"] = reasoning
        if isinstance(message, ToolMessage):
            entry["tool_call_id"] = message.tool_call_id
        output.append(entry)
    return output


def final_message(chunk: AIMessageChunk) -> AIMessage:
    """Require complete JSON at execution time instead of executing LangChain's partial-JSON preview."""
    calls, invalid = [], []
    for call in sorted(chunk.tool_call_chunks, key=lambda item: item.get("index") or 0):
        name, identifier, raw = (
            call.get("name") or "",
            call.get("id"),
            call.get("args") or "",
        )
        try:
            arguments = json.loads(raw)
            if not isinstance(arguments, dict):
                raise ValueError("工具参数必须为对象")
            calls.append(
                {"type": "tool_call", "name": name, "id": identifier, "args": arguments}
            )
        except (ValueError, TypeError):
            invalid.append(
                {
                    "type": "invalid_tool_call",
                    "name": name,
                    "id": identifier,
                    "args": raw,
                    "error": "工具参数需为完整 JSON 对象",
                }
            )
    return AIMessage(
        content=chunk.content,
        tool_calls=calls,
        invalid_tool_calls=invalid,
        additional_kwargs=chunk.additional_kwargs,
        response_metadata=chunk.response_metadata,
    )


def tool_deltas(delta: dict[str, Any], lengths: dict[int, int]) -> list[dict[str, Any]]:
    """Normalize nullable tool increments while rejecting malformed or oversized calls."""
    raw = delta.get("tool_calls")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("模型返回的 delta.tool_calls 必须为数组或 null")
    calls: list[dict[str, Any]] = []
    for call in raw:
        if (
            not isinstance(call, dict)
            or type(call.get("index")) is not int
            or call["index"] < 0
        ):
            raise ValueError("模型工具调用缺少有效的 tool_calls.index")
        index = call["index"]
        function = call.get("function")
        if function is None:
            function = {}
        if not isinstance(function, dict):
            raise ValueError("模型返回的 tool_calls.function 必须为对象或 null")
        identifier, name, arguments = (
            call.get("id"),
            function.get("name"),
            function.get("arguments"),
        )
        if any(
            value is not None and not isinstance(value, str)
            for value in (identifier, name)
        ):
            raise ValueError("模型工具调用的 id/name 必须为字符串或 null")
        if arguments is None:
            arguments = ""
        if not isinstance(arguments, str):
            raise ValueError("工具调用参数需为 JSON 字符串")
        lengths[index] = lengths.get(index, 0) + len(arguments)
        if lengths[index] > 100000 or len(lengths) > 16:
            raise ValueError("工具调用超出限制")
        calls.append(
            {"index": index, "id": identifier, "name": name, "args": arguments}
        )
    return calls


class CompatibleChatModel(BaseChatModel):
    """Native async LangChain model backed only by the existing gateway transport."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    provider: Provider = Field(exclude=True, repr=False)

    @property
    def _llm_type(self) -> str:
        """Identify this application-specific transport integration."""
        return "fool-compatible-chat"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        """Describe the model without serializing credentials or internal objects."""
        return {"model": self.provider.connection.model}

    def bind_tools(self, tools: Sequence[dict | BaseTool], **kwargs: Any) -> Runnable:
        """Bind LangChain tools to the compatible Chat Completions schema."""
        return self.bind(
            tools=[convert_to_openai_tool(item) for item in tools], **kwargs
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Require async invocation so requests remain cancellable on the backend loop."""
        raise NotImplementedError("请使用 ainvoke 或 astream 调用异步模型")

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Aggregate native streaming when a LangChain caller requests one complete reply."""
        aggregate: ChatGenerationChunk | None = None
        async for chunk in self._astream(messages, stop, run_manager, **kwargs):
            aggregate = chunk if aggregate is None else aggregate + chunk
        if aggregate is None:
            raise ValueError("模型未返回有效响应")
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=final_message(aggregate.message),
                    generation_info=aggregate.generation_info,
                )
            ]
        )

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        """Convert provider deltas into typed LangChain chunks with bounded tool arguments."""
        finish_reason: str | None = None
        lengths: dict[int, int] = {}
        buffered: list[str] = []
        buffered_length = 0
        filter_content = spark_boundary_enabled(self.provider.connection.model)
        async for chunk in self.provider.stream(
            wire_messages(messages), kwargs.get("tools", [])
        ):
            if not isinstance(chunk, dict):
                raise ValueError("模型流式响应必须为 JSON 对象")
            if "error" in chunk:
                raise ValueError("模型在流式响应中返回错误")
            choices = chunk.get("choices", [])
            if not choices:
                continue
            if not isinstance(choices, list) or not isinstance(choices[0], dict):
                raise ValueError("模型返回的 choices 格式无效")
            choice = choices[0]
            finish_reason = choice.get("finish_reason") or finish_reason
            delta = choice.get("delta")
            if delta is None:
                delta = {}
            if not isinstance(delta, dict):
                raise ValueError("模型返回的 choices.delta 必须为对象或 null")
            text = delta.get("content") or ""
            reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
            if not isinstance(text, str) or not isinstance(reasoning, str):
                raise ValueError("模型返回了不支持的内容格式")
            calls = tool_deltas(delta, lengths)
            raw_text = text if filter_content else ''
            if filter_content:
                buffered.append(text)
                buffered_length += len(text)
                if buffered_length > 300000:
                    raise ValueError('模型正文超出处理上限')
                text = ''
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=text,
                    additional_kwargs={**({"reasoning_content": reasoning} if reasoning else {}), **({"raw_content": raw_text} if raw_text else {})},
                    tool_call_chunks=calls,
                ),
                generation_info={"finish_reason": choice["finish_reason"]}
                if choice.get("finish_reason")
                else None,
            )
        if filter_content and buffered:
            text = clean_spark_content(''.join(buffered))
            yield ChatGenerationChunk(message=AIMessageChunk(content=text))
            if not text.strip() and buffered_length and finish_reason == 'stop':
                raise ValueError('模型仅返回草稿或思考内容，未取得有效正文')
        if finish_reason is None:
            raise ValueError("模型连接提前中断，已保留部分输出")
        if finish_reason == "length":
            raise ValueError("模型达到输出上限，已保留部分输出")
        if finish_reason == "content_filter":
            raise ValueError("模型服务拦截了本次响应")
