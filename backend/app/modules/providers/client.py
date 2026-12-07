"""OpenAI-compatible Chat Completions adapter and incremental SSE parser."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
import httpx
from app.contracts import Connection
from app.modules.providers.images import GeneratedImage, native_images
from app.modules.providers.request_input import RequestStage
from app.modules.providers.usage import observe_request, request_stream_usage
from app.contracts import ModelGroup, ModelItem
from app.modules.providers.responses import NATIVE_TOOLS, ResponsesHTTPError, probe_responses, remember_verification, response_events, response_input, stream_responses


def provider_error(status: int) -> str:
    """Map upstream failures without leaking credentials or response bodies."""
    return {401: "密钥无效或已失效", 403: "模型访问被拒绝", 404: "接口路径或模型不存在", 429: "请求限流或额度不足"}.get(status, f"模型服务请求失败（HTTP {status}）")


def responses_probe_error(status: int) -> str:
    """Distinguish unsupported protocols from authentication or transient failures."""
    if status in {404, 405, 501}:
        return f"Responses 不受支持（HTTP {status}）"
    return provider_error(status)


def with_image_guidance(messages: list[dict], guidance: str) -> list[dict]:
    """Add image-format guidance without changing the order of chat turns."""
    if messages and messages[0]["role"] == "system" and isinstance(messages[0]["content"], str):
        return [{**messages[0], "content": f"{messages[0]['content']}\n\n{guidance}"}, *messages[1:]]
    return [{"role": "system", "content": guidance}, *messages]


class Provider:
    """Cancelable provider client whose lifetime is scoped to one request."""

    def __init__(self, connection: Connection, api_key: str) -> None:
        """Keep provider credentials in process memory only."""
        self.connection = connection
        self.api_key = api_key
        self._stream_usage_supported = True
        self.response_rounds: dict[str, list[dict]] = {}
        self.hosted_result: Callable[[dict], Awaitable[None]] | None = None
        self.configuration = connection.configuration()
        self.native_search_requested = False
        self.native_search_attempted = False
        self.request_stage: RequestStage = "reply"
        self.capture_input: Callable[[dict, RequestStage], None] | None = None

    def client(self) -> httpx.AsyncClient:
        """Create a client with explicit timeouts and no implicit environment proxy."""
        return httpx.AsyncClient(base_url=self.connection.base_url + "/", timeout=httpx.Timeout(self.connection.timeout, connect=15), headers={"Authorization": f"Bearer {self.api_key}"}, trust_env=False, follow_redirects=False)

    async def test(self) -> dict:
        """Verify authentication and the configured model with a minimal call."""
        async with self.client() as client:
            if self.connection.configuration().mode == "responses":
                await probe_responses(client, self.connection, responses_probe_error)
                remember_verification(self.connection, self.api_key, [])
                return {"message": "Responses 聊天验证成功", "capabilities": []}
            payload = {"model": self.connection.model, "messages": [{"role": "user", "content": "Reply OK"}], "stream": False, "max_tokens": 8}
            response = await client.post("chat/completions", json=payload)
            if response.status_code == 400:
                try:
                    unsupported = response.json().get("error", {}).get("param") == "max_tokens"
                except (ValueError, AttributeError):
                    unsupported = False
                if unsupported:
                    payload.pop("max_tokens")
                    payload["max_completion_tokens"] = 8
                    response = await client.post("chat/completions", json=payload)
            if not response.is_success:
                raise ValueError(provider_error(response.status_code))
            body = response.json()
            if not isinstance(body.get("choices"), list) or not body["choices"]:
                raise ValueError("服务返回格式不符合 Chat Completions 协议")
            remember_verification(self.connection, self.api_key, [])
            return {"message": "Chat Completions 验证成功", "capabilities": []}

    async def generate_images(self, prompt: str) -> list[GeneratedImage]:
        """Invoke the current Responses connection and return validated image bytes."""
        if self.configuration.mode != "responses":
            raise ValueError("原生生图需要使用 Responses 模式")
        async with self.client() as client:
            if self.capture_input:
                self.capture_input({"model": self.connection.model, "input": prompt}, "image")
            return await native_images(client, self.connection.model, prompt, provider_error)

    async def models(self) -> list[ModelGroup]:
        """Group deduplicated model IDs by their name prefix, ignoring provider ownership."""
        async with self.client() as client:
            response = await client.get("models")
            if not response.is_success:
                raise ValueError(provider_error(response.status_code))
            body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise ValueError("服务返回的模型列表格式无效，可手动填写模型 ID")
        groups: dict[str, list[ModelItem]] = {}
        seen: set[str] = set()
        for item in body["data"][:5000]:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            model_id = item["id"].strip()
            if not model_id or len(model_id) > 200 or model_id in seen:
                continue
            name = model_id.rsplit("/", 1)[-1]
            group = name.split("-", 1)[0] or name or "未分组"
            groups.setdefault(group, []).append(ModelItem(id=model_id))
            seen.add(model_id)
        return [ModelGroup(label=label, models=sorted(models, key=lambda model: model.id)) for label, models in sorted(groups.items())]

    @asynccontextmanager
    async def _completion_stream(self, client: httpx.AsyncClient, payload: dict) -> AsyncIterator[httpx.Response]:
        """Retry without optional usage reporting only when the initial HTTP request is rejected."""
        if request_stream_usage.get() and self._stream_usage_supported:
            options = {**payload, 'stream_options': {'include_usage': True}}
            if self.capture_input:
                self.capture_input(options, self.request_stage)
            async with client.stream('POST', 'chat/completions', json=options) as response:
                if response.status_code not in (400, 422):
                    yield response
                    return
            self._stream_usage_supported = False
        if self.capture_input:
            self.capture_input(payload, self.request_stage)
        async with client.stream('POST', 'chat/completions', json=payload) as response:
            yield response

    async def stream(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[dict]:
        """Yield decoded data events, preserving fragmented tool-call arguments."""
        if self.configuration.mode == "responses":
            native = [NATIVE_TOOLS["web_search"]] if self.hosted_result and self.native_search_requested else []
            if self.hosted_result:
                messages = with_image_guidance(messages, "只有实际收到图片时才能声称已生成。除非用户明确指定 SVG，否则勿用文件写入或 SVG 替代。")
                if native:
                    messages = with_image_guidance(messages, "需要搜索网页时，先使用供应商托管的 web_search；仅当该工具不可用或失败时，才加载适用技能或调用渡鸦的搜索工具。")
            payload = {"model": self.connection.model, "input": response_input(messages, self.response_rounds),
                       "stream": True, "store": False}
            declared = [*native, *({"type": "function", **tool["function"]} for tool in tools)]
            if declared:
                payload["tools"] = declared
            if native and not self.native_search_attempted:
                payload["tool_choice"] = {"type": "web_search"}
                self.native_search_attempted = True
            if tools:
                payload["include"] = ["reasoning.encrypted_content"]
            with observe_request({"model": self.connection.model, "messages": messages, "tools": declared}) as observe:
                async with self.client() as client:
                    try:
                        if self.capture_input:
                            self.capture_input(payload, self.request_stage)
                        async for event in stream_responses(client, payload, self.response_rounds, provider_error, self.hosted_result):
                            observe(event)
                            yield event
                    except ResponsesHTTPError as error:
                        if not native or error.status not in {400, 422, 501}:
                            raise
                        self.native_search_requested = False
                        fallback = with_image_guidance(messages, "本轮供应商原生搜索请求被拒绝。若需要联网，先加载适用技能，再使用渡鸦提供的工具。没有搜索结果时，请如实告知。")
                        async for event in self.stream(fallback, tools):
                            yield event
            return
        if self.hosted_result:
            messages = with_image_guidance(messages, "对于要求生成图片且未指定 SVG 的请求，只有实际收到图片时才能声称已生成。可提示用户使用已验证的生图配置。")
        payload: dict = {"model": self.connection.model, "messages": messages, "stream": True}
        if tools:
            payload["tools"] = tools
        with observe_request(payload) as observe:
            async with self.client() as client:
                async with self._completion_stream(client, payload) as response:
                    if not response.is_success:
                        raise ValueError(provider_error(response.status_code))
                    async for event in response_events(response):
                        observe(event)
                        yield event
