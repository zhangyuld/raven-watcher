"""Conservative detection of dictionary results unrelated to a complete query."""

import re
from urllib.parse import unquote


def query_subjects(query: str) -> set[str]:
    """Keep complete query words for matching without rewriting outbound queries."""
    return set(re.findall(r'[\u4e00-\u9fff]{2,}|[a-zA-Z][a-zA-Z0-9_-]+', query.lower()))


def unrelated_definition(row: dict, subjects: set[str], query: str) -> bool:
    """Reject obvious dictionary noise while allowing deliberate character lookups."""
    if not subjects or re.search(r'拼音|读音|怎么读|汉字|部首|笔顺|字义|释义|字典|词典|什么意思', query):
        return False
    title = str(row.get('title', ''))
    text = (title + ' ' + str(row.get('content', ''))).lower()
    if any(subject in text for subject in subjects):
        return False
    url = unquote(str(row.get('url', ''))).lower()
    return bool(re.search(r'汉语汉字|汉语文字|汉典|字典|拼音|笔顺|部首|字的意思', title)
                or re.search(r'/zidian/|/hans/|/zishi/', url))
