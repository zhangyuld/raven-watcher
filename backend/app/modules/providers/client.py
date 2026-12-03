"""OpenAI-compatible Chat Completions adapter and incremental SSE parser."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import httpx
from app.contracts import Connection
from app.modules.providers.usage import observe_request, request_stream_usage
from app.contracts import ModelGroup, ModelItem


def provider_error(status: int) -> str:
    """Map upstream failures without leaking credentials or response bodies."""
    return {401: "密钥无效或已失效", 403: "模型访问被拒绝", 404: "接口路径或模型不存在", 429: "请求限流或额度不足"}.get(status, f"模型服务请求失败（HTTP {status}）")


class Provider:
    """Cancelable provider client whose lifetime is scoped to one request."""

    def __init__(self, connection: Connection, api_key: str) -> None:
        """Keep provider credentials in process memory only."""
        self.connection = connection
        self.api_key = api_key
        self._stream_usage_supported = True

    def client(self) -> httpx.AsyncClient:
        """Create a client with explicit timeouts and no implicit environment proxy."""
        return httpx.AsyncClient(base_url=self.connection.base_url + "/", timeout=httpx.Timeout(self.connection.timeout, connect=15), headers={"Authorization": f"Bearer {self.api_key}"}, trust_env=False, follow_redirects=False)

    async def test(self) -> dict:
        """Verify authentication and the configured model with a minimal call."""
        async with self.client() as client:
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
            return {"message": "连接、鉴权及模型调用成功"}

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
            async with client.stream('POST', 'chat/completions', json=options) as response:
                if response.status_code not in (400, 422):
                    yield response
                    return
            self._stream_usage_supported = False
        async with client.stream('POST', 'chat/completions', json=payload) as response:
            yield response

    async def stream(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[dict]:
        """Yield decoded data events, preserving fragmented tool-call arguments."""
        payload: dict = {"model": self.connection.model, "messages": messages, "stream": True}
        if tools:
            payload["tools"] = tools
        with observe_request(payload) as observe:
            async with self.client() as client:
                async with self._completion_stream(client, payload) as response:
                    if not response.is_success:
                        raise ValueError(provider_error(response.status_code))
                    pending: list[str] = []
                    async for line in response.aiter_lines():
                        if line.startswith("data:"):
                            pending.append(line[5:].lstrip())
                        elif not line and pending:
                            data = "\n".join(pending)
                            pending.clear()
                            if data == "[DONE]":
                                return
                            event=json.loads(data)
                            observe(event)
                            yield event
                    if pending and "\n".join(pending) != "[DONE]":
                        event=json.loads("\n".join(pending))
                        observe(event)
                        yield event
