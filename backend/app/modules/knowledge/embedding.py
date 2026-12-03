"""Validated OpenAI-compatible embeddings over the existing cancelable Provider client."""

import hashlib
import json
import math
from app.contracts import ConnectionProfile
from app.modules.providers.client import Provider, provider_error


def fingerprint(connection: ConnectionProfile, model: str, dimension: int) -> str:
    """Identify an embedding space by endpoint, model and dimension rather than display name."""
    return hashlib.sha256(json.dumps([connection.base_url, model, dimension]).encode()).hexdigest()


async def embed(connection: ConnectionProfile, key: str, model: str, texts: list[str], dimension: int = 0) -> list[list[float]]:
    """Validate ordering, finite values and dimensions before vectors enter an index."""
    if not key:
        raise ValueError("所选 Embedding 连接没有可用密钥，请到模型设置中保存密钥")
    async with Provider(connection, key).client() as client:
        response = await client.post("embeddings", json={"model": model, "input": texts, "encoding_format": "float"})
    if not response.is_success:
        raise ValueError(provider_error(response.status_code))
    try:
        data = response.json()["data"]
        if not isinstance(data, list) or len(data) != len(texts) or {item["index"] for item in data} != set(range(len(texts))):
            raise ValueError()
        vectors = [item["embedding"] for item in sorted(data, key=lambda item: item["index"])]
        expected = dimension or len(vectors[0])
        if expected < 1 or expected > 65536:
            raise ValueError()
        for vector in vectors:
            if not isinstance(vector, list) or len(vector) != expected or not all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and abs(value) < 1e30 for value in vector) or not any(vector):
                raise ValueError()
        return vectors
    except (KeyError, TypeError, IndexError, ValueError) as error:
        raise ValueError("Embedding 返回格式、向量维度或数值无效；若更换模型请重新测试并保存配置、重建索引") from error
