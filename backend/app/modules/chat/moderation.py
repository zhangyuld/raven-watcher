"""Account-owned admission policy and a dedicated content classifier."""

import json
import os
from pathlib import Path

import httpx


class ModerationUnavailable(ValueError):
    """A protected turn cannot proceed without a valid classifier decision."""

    def __init__(self) -> None:
        super().__init__("内容校验服务暂不可用，请联系管理员或稍后重试。")


class ModerationRejected(ValueError):
    """The classifier rejected user or assistant content."""

    def __init__(self) -> None:
        super().__init__("内容未通过安全检查。")


def account_requires_moderation(registry: Path | None, account_id: str) -> bool:
    """Read the latest host-owned account policy, including defaults for older records."""
    if registry is None:
        return False
    try:
        accounts = json.loads(registry.read_text(encoding="utf-8"))["accounts"]
        account = next(item for item in accounts if item["id"] == account_id)
        enabled = account.get("moderationEnabled", not account["admin"])
        if not isinstance(enabled, bool):
            raise ValueError
        return enabled
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as error:
        raise ModerationUnavailable() from error


async def check_content(text: str, images: list[str] | None = None) -> None:
    """Check overlapping text segments and any attached images before releasing content."""
    url = os.environ.get("RAVEN_MODERATION_URL", "").strip()
    key = os.environ.get("RAVEN_MODERATION_KEY", "")
    if not url:
        raise ModerationUnavailable()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    model = os.environ.get("RAVEN_MODERATION_MODEL", "omni-moderation-latest")
    segments = [text[index:index + 6000] for index in range(0, len(text), 5500)] if text.strip() else []
    try:
        async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
            async def classify(payload, count: int) -> None:
                response = await client.post(url, headers=headers, json={"model": model, "input": payload})
                response.raise_for_status()
                results = response.json()["results"]
                if not isinstance(results, list) or len(results) != count:
                    raise ModerationUnavailable()
                for result in results:
                    categories = result["categories"]
                    flags = [categories["sexual"], categories["sexual/minors"]]
                    if any(type(flag) is not bool for flag in flags):
                        raise ModerationUnavailable()
                    if any(flags):
                        raise ModerationRejected()

            for index in range(0, len(segments), 16):
                batch = segments[index:index + 16]
                await classify(batch, len(batch))
            for image in images or []:
                await classify([{"type": "image_url", "image_url": {"url": image}}], 1)
            if not segments and not images:
                await classify([" "], 1)
    except (ModerationRejected, ModerationUnavailable):
        raise
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        raise ModerationUnavailable() from error
