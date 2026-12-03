"""Translate the hosted Responses protocol to the agent's streaming model interface."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from hashlib import sha256
from time import monotonic

import httpx

from app.contracts import Connection, NativeCapability

NATIVE_TOOLS = {"image_generation": {"type": "image_generation", "output_format": "png"},
                "web_search": {"type": "web_search"}}


class ResponsesHTTPError(ValueError):
    """A request rejected before the provider produced any stream events."""

    def __init__(self, status: int, message: str) -> None:
        self.status = status
        super().__init__(message)
_verified: dict[tuple, tuple[float, list[NativeCapability]]] = {}
PROBE_PNG = "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAJklEQVR4nO3NMQ0AAAwDoPo33arYsQQMkB6LQCAQCAQCgUAg+BIMi1X0pjxKe0gAAAAASUVORK5CYII="


def verification_key(connection: Connection, key: str) -> tuple:
    """Bind verification to the endpoint, model, mode and credential."""
    return (connection.base_url, connection.model, connection.configuration().mode, sha256(key.encode()).digest())


def remember_verification(connection: Connection, key: str, capabilities: list[NativeCapability]) -> None:
    """Retain a bounded cache for verified settings and conversation overrides."""
    if len(_verified) >= 256:
        _verified.pop(next(iter(_verified)))
    _verified[verification_key(connection, key)] = monotonic(), capabilities


def verified_capabilities(connection: Connection, key: str) -> list[NativeCapability] | None:
    """Return recently verified capabilities, including a valid empty result."""
    result = _verified.get(verification_key(connection, key))
    return result[1] if result and monotonic() - result[0] < 900 else None


async def probe_responses(client: httpx.AsyncClient, connection: Connection, error_for: Callable[[int], str]) -> None:
    """Verify only a streamed textual reply."""
    payload = {"model": connection.model, "input": "Respond with just OK.",
               "store": False, "max_output_tokens": 512}
    text_seen = completed = False
    async for event in stream_responses(client, {**payload, "stream": True}, {}, error_for, None):
        choice = event["choices"][0]
        text_seen |= bool(choice["delta"].get("content", "").strip())
        completed |= choice.get("finish_reason") == "stop"
    if not (text_seen and completed):
        raise ValueError("服务未返回有效的 Responses 流式文本响应")

def response_input(messages: list[dict], rounds: dict[str, list[dict]]) -> list[dict]:
    """Convert local messages and replay hosted output when returning local tool results."""
    items: list[dict] = []
    for message in messages:
        role, content = message["role"], message.get("content")
        if role == "tool":
            items.append({"type": "function_call_output", "call_id": message["tool_call_id"], "output": content})
            continue
        calls = message.get("tool_calls", [])
        replay = rounds.get(calls[0]["id"]) if calls else None
        if replay:
            items.extend(replay)
            continue
        if isinstance(content, list):
            content = [
                {"type": "input_image", "image_url": part["image_url"]["url"], "detail": part["image_url"].get("detail", "auto")}
                if part.get("type") == "image_url" else {"type": "input_text", "text": part["text"]}
                for part in content
            ]
        if content:
            items.append({"role": role, "content": content})
        items.extend({"type": "function_call", "call_id": call["id"], **call["function"]} for call in calls)
    return items


async def response_events(response: httpx.Response) -> AsyncIterator[dict]:
    """Read SSE data records, including the last record when its separator is absent."""
    lines: list[str] = []
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            lines.append(line[5:].lstrip())
        elif not line and lines:
            value = "\n".join(lines)
            lines.clear()
            if value == "[DONE]":
                return
            yield json.loads(value)
    if lines and "\n".join(lines) != "[DONE]":
        yield json.loads("\n".join(lines))


async def stream_responses(client: httpx.AsyncClient, payload: dict, rounds: dict[str, list[dict]],
                           error_for: Callable[[int], str], hosted: Callable[[dict], Awaitable[None]] | None) -> AsyncIterator[dict]:
    """Project hosted text, function calls, usage and native results onto the shared event stream."""
    async with client.stream("POST", "responses", json=payload) as response:
        if not response.is_success:
            raise ResponsesHTTPError(response.status_code, error_for(response.status_code))
        text_seen = False
        async for event in response_events(response):
            event_type = event.get("type")
            if event_type in {"error", "response.failed"}:
                raise ValueError("Responses 服务返回错误")
            if event_type in {"response.output_text.delta", "response.refusal.delta", "response.reasoning_summary_text.delta"}:
                key = "reasoning_content" if event_type == "response.reasoning_summary_text.delta" else "content"
                text_seen = text_seen or key == "content"
                yield {"choices": [{"delta": {key: event.get("delta", "")}}]}
            if event_type not in {"response.completed", "response.incomplete"}:
                continue
            body = event.get("response", {})
            items = body.get("output", [])
            calls = [{"index": index, "id": item["call_id"], "function": {"name": item["name"], "arguments": item.get("arguments", "")}}
                     for index, item in enumerate(items) if item.get("type") == "function_call"]
            if calls:
                replay = [item for item in items if item.get("type") not in {"image_generation_call", "reasoning"} or item.get("encrypted_content")]
                for call in calls:
                    rounds[call["id"]] = replay
            for item in items:
                if hosted and item.get("type") in {"image_generation_call", "web_search_call", "message"}:
                    await hosted(item)
            text = "" if text_seen else "".join(
                part.get("text", "") or part.get("refusal", "") for item in items if item.get("type") == "message"
                for part in item.get("content", []) if part.get("type") in {"output_text", "refusal"}
            )
            usage = body.get("usage") or {}
            yield {"choices": [{"delta": {"content": text, "tool_calls": calls},
                                "finish_reason": ("content_filter" if (body.get("incomplete_details") or {}).get("reason") == "content_filter" else "length")
                                if event_type == "response.incomplete" else "stop"}],
                   "usage": {"prompt_tokens": usage.get("input_tokens"), "completion_tokens": usage.get("output_tokens"),
                             "total_tokens": usage.get("total_tokens"), "prompt_tokens_details": usage.get("input_tokens_details"),
                             "completion_tokens_details": usage.get("output_tokens_details")}}
            return
