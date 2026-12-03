"""Parse public Baidu/Bing result pages into the shared search result format."""

import base64
from urllib.parse import urljoin, urlsplit, parse_qs
from bs4 import BeautifulSoup


def result_url(value: str, base: str) -> str:
    """Normalize result URLs and decode Bing's public redirect wrapper when available."""
    url = urljoin(base, value)
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or len(url) > 4000:
            return ""
        if parsed.hostname.endswith("bing.com") and parsed.path.startswith("/ck/"):
            encoded = parse_qs(parsed.query).get("u", [""])[0]
            if encoded.startswith("a1"):
                decoded = base64.urlsafe_b64decode(encoded[2:] + "=" * (-len(encoded[2:]) % 4)).decode()
                return result_url(decoded, base)
        return url
    except (ValueError, UnicodeError):
        return ""


def parse_results(html: str, engine: str, base: str, limit: int) -> list[dict]:
    """Read organic result cards, skip duplicates and reject empty/challenge-only pages."""
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("li.b_algo") if engine == "bing" else soup.select("div.result, div.c-container")
    results: list[dict] = []
    seen: set[str] = set()
    for card in cards:
        heading = card.select_one("h2 a") if engine == "bing" else card.select_one("h3 a")
        if not heading:
            continue
        url = result_url(str(card.get("mu") or card.get("data-landurl") or heading.get("href", "")), base)
        title = heading.get_text(" ", strip=True)
        if not url or not title or url in seen:
            continue
        snippet = card.select_one(".b_caption p, .c-abstract, .content-right_8Zs40, .c-span-last")
        text = snippet.get_text(" ", strip=True) if snippet else card.get_text(" ", strip=True)
        results.append({"title": title[:500], "url": url, "content": text[:6000], "published_at": ""})
        seen.add(url)
        if len(results) >= limit:
            break
    if not results:
        raise ValueError(f"{engine} 未返回可解析结果，可能暂无匹配、访问受限或页面结构已变化")
    return results
