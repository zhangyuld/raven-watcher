"""Provider-specific image requests and a single validated image result."""

import base64
import hashlib
import json
import re
from dataclasses import dataclass
from collections.abc import Callable

import httpx

from app.modules.providers.responses import NATIVE_TOOLS, response_events

MAX_IMAGE = 32 * 1024 * 1024


class ImageUpstreamError(ValueError):
    """Expose only bounded structured diagnostics from the provider."""

    def __init__(self, event: str, request_id: str | None, details: dict, message: str) -> None:
        self.diagnostics = {"event": event}
        for field, value in {"code": details.get("code"), "reason": details.get("reason"), "request_id": request_id}.items():
            if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value):
                self.diagnostics[field] = value
        super().__init__(f"{message}（{'，'.join(f'{key}={value}' for key, value in self.diagnostics.items())}）")


async def http_error_details(response: httpx.Response) -> dict:
    """Read a small JSON error envelope without retaining provider text."""
    body = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=4096):
        if len(body) + len(chunk) > 16384:
            return {}
        body.extend(chunk)
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError):
        return {}
    return data if isinstance(data, dict) else {}


@dataclass(frozen=True)
class GeneratedImage:
    """A bounded raster image with a file type determined from its content."""

    content: bytes
    extension: str


def read_image(content: bytes) -> GeneratedImage:
    """Recognize raster formats supported by the existing artifact viewer."""
    if not content or len(content) > MAX_IMAGE:
        raise ValueError("图片为空或超过 32 MB")
    if content.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and content.endswith(b"IEND\xaeB`\x82"):
        return GeneratedImage(content, "png")
    if content.startswith(b"\xff\xd8\xff") and content.endswith(b"\xff\xd9"):
        return GeneratedImage(content, "jpg")
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP" and int.from_bytes(content[4:8], "little") + 8 == len(content):
        return GeneratedImage(content, "webp")
    raise ValueError("上游未返回有效的 PNG、JPEG 或 WebP 图片")


def decode_image(value: str) -> GeneratedImage:
    """Decode inline bytes with a size limit before allocating the decoded data."""
    data = value.split(",", 1)[-1] if value.startswith("data:image/") else value
    if len(data) > (MAX_IMAGE + 2) // 3 * 4:
        raise ValueError("上游图片超过 32 MB")
    try:
        content = base64.b64decode(data, validate=True)
    except ValueError as error:
        raise ValueError("上游返回的图片编码无效") from error
    return read_image(content)


def image_prompt(question: str, messages: list[dict], use_context: bool) -> str:
    """Supply recent visible turns only when the classified request refers to them."""
    if not use_context:
        return question
    previous = []
    for item in messages[:-1]:
        content = item.get("content")
        if item["role"] in {"user", "assistant"} and isinstance(content, str) and content.strip():
            previous.append(content[-900:])
    context = "\n".join(previous[-4:])
    return f"近期对话背景，仅用于理解指代：\n{context}\n\n当前生图要求：\n{question}" if context else question


async def native_images(client: httpx.AsyncClient, model: str, prompt: str, error_for: Callable[[int], str]) -> list[GeneratedImage]:
    """Require hosted generation and merge final and item-level outputs by image content."""
    payload = {"model": model, "input": prompt, "store": False, "stream": True,
               "tools": [NATIVE_TOOLS["image_generation"]], "tool_choice": {"type": "image_generation"}}
    images: dict[bytes, GeneratedImage] = {}
    completed = False
    async with client.stream("POST", "responses", json=payload) as response:
        request_id = response.headers.get("x-request-id") or response.headers.get("request-id")
        if not response.is_success:
            data = await http_error_details(response)
            error = data.get("error")
            raise ImageUpstreamError(f"http.{response.status_code}", request_id, error if isinstance(error, dict) else data,
                                     f"原生生图请求失败：{error_for(response.status_code)}")
        async for event in response_events(response):
            kind = event.get("type")
            body = event.get("response") or {}
            if kind in {"error", "response.failed", "response.incomplete"}:
                error = body.get("error") or event.get("error") or event
                incomplete = body.get("incomplete_details") or {}
                details = {"code": error.get("code") if isinstance(error, dict) else None,
                           "reason": incomplete.get("reason") if isinstance(incomplete, dict) else None}
                raise ImageUpstreamError(kind, request_id or event.get("request_id"), details, "上游未能完成原生生图")
            items = body.get("output", []) if kind == "response.completed" else (
                [event.get("item") or {}] if kind == "response.output_item.done" else []
            )
            for item in items:
                value = item.get("result")
                if item.get("type") == "image_generation_call" and isinstance(value, str) and value:
                    add_image(images, decode_image(value))
            if kind == "response.completed":
                completed = True
                break
    if not completed:
        raise ImageUpstreamError("stream.disconnected", request_id, {}, "生图连接提前中断")
    if not images:
        raise ImageUpstreamError("response.completed", request_id, {}, "上游没有返回图片。本次生图失败，可以重试。")
    return list(images.values())


def add_image(images: dict[bytes, GeneratedImage], image: GeneratedImage) -> None:
    """Keep each distinct image once and bound the number of saved artifacts."""
    key = hashlib.sha256(image.content).digest()
    if key not in images and len(images) >= 4:
        raise ValueError("上游返回的图片数量超过限制")
    images[key] = image



