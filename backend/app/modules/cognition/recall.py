"""Bounded local query planning and evidence ranking for automatic recall."""

from dataclasses import dataclass, field
import re
from app.modules.cognition.retrieval_marks import mark_rank


@dataclass
class RecallTrace:
    """Collect aggregate exclusions and bounded details for visible candidates."""

    counts: dict[str, int] = field(default_factory=dict)
    filtered: list[dict] = field(default_factory=list)

    def exclude(self, reason: str, title: str = "", identity: str = "", score: float | None = None) -> None:
        """Record a reason, using an empty title for scope and inventory exclusions."""
        self.counts[reason] = self.counts.get(reason, 0) + 1
        if title and len(self.filtered) < 30:
            self.filtered.append({"reason": reason, "title": title[:200], "id": identity, "score": score})


@dataclass(frozen=True)
class RecallQuery:
    """Keep the user's original question alongside bounded retrieval hints."""

    original: str
    queries: tuple[str, ...]
    entities: tuple[str, ...]
    intents: tuple[str, ...]
    topics: tuple[str, ...] = ()
    context: str = ""

    @property
    def expanded(self) -> str:
        """Include resolved names without replacing or rewriting the original question."""
        return (self.original + ' ' + ' '.join(self.entities) + (f' {self.context}' if self.context else ''))[:1000]


def meaningful_terms(text: str) -> list[str]:
    """Preserve query subjects such as 希灵; split questions and function words, never names."""
    text = text[:1000].casefold()
    boilerplate = r'帮我|请问|我要|我想|查找|查询|检索|搜索|介绍一下|介绍|了解一下|了解|告诉我|你还记得|还记得|记得|关于|什么|哪些|如何|怎么样|怎么|是否|为什么|多少|相关信息|相关资料|信息|资料|之前|上次|现在|使用|喜欢|关系|是谁|是什么'
    fragments = re.sub(boilerplate, ' ', text)
    terms = list(dict.fromkeys(term for term in re.findall(r'[\w-]+', fragments) if len(term) >= 2))[:32]
    return terms or [term for term in ('资料', '信息') if term in text]


def similar(left: str, right: str) -> bool:
    """Deduplicate formatting variants without merging distinct or conflicting claims."""
    clean = lambda text: re.sub(r'\s+', '', text).casefold()[:1200]
    a, b = clean(left), clean(right)
    return bool(a and a == b)


_OUTFIT_QUERY = re.compile(r'穿搭|衣着|着装|打扮|穿衣|穿什么|怎么搭配|服装风格')
_OUTFIT_PREDICATES = {'穿', '穿着', '身穿', '搭配', '穿搭', '着装', '衣着', '穿衣风格', '穿搭风格'}
_OUTFIT_EVIDENCE = re.compile(r'穿搭|衣着|着装|穿衣|服装风格|(?:喜欢|偏好|习惯|经常|通常|今天)(?:穿着?|搭配)[^，。！？\n]{1,20}')


def graph_topics(parts: list[str], aliases: list[str]) -> tuple[str, ...]:
    """Keep question subjects separate from requested attributes."""
    topics = []
    for part in parts:
        if _OUTFIT_QUERY.search(part):
            topics.append('穿搭')
            continue
        remainder = part.casefold()
        for alias in sorted(aliases, key=len, reverse=True):
            pattern = re.escape(alias.casefold())
            if re.fullmatch(r'[a-z0-9_-]+', alias.casefold()):
                pattern = r'(?<![a-z0-9_])' + pattern + r'(?![a-z0-9_])'
            remainder = re.sub(pattern, ' ', remainder)
        remainder = re.sub(r'她们|他们|她|他|它|的|和|与|以及|有没有|认识|关联|有关|相关|是|吗|呢|什么|怎么样|怎么', ' ', remainder)
        topics.extend(term for term in meaningful_terms(remainder) if term not in {'资料', '信息', '介绍', '情况', '一下', '哪些', '有哪些'})
    return tuple(dict.fromkeys(topics))


def graph_topic_matches(item: dict, nodes: dict, seeds: set[str], topics: tuple[str, ...], repo, owner: str | None) -> list[str]:
    """Match structured claims first and use attached evidence for ambiguous predicates."""
    predicate = item['predicate'].strip().casefold()
    note = item.get('note', '').casefold()
    other_names = ' '.join(nodes[identity]['name'].casefold() for identity in {item['subject_id'], item['object_id']} - seeds)
    matches = []
    for topic in topics:
        if topic == '穿搭':
            if predicate in _OUTFIT_PREDICATES or (
                predicate in {'喜欢', '偏好', '选择', '风格', '习惯'}
                and (_OUTFIT_EVIDENCE.search(note) or any(
                    _OUTFIT_EVIDENCE.search(source['text'])
                    and (owner is None or (scope := repo.scopes.source_owners(source)) is not None and (not scope or owner in scope))
                    for source in item.get('sources', [])
                ))
            ):
                matches.append(topic)
        elif topic in predicate or topic in note or (predicate in {'喜欢', '偏好', '选择', '擅长', '从事'} and topic in other_names):
            matches.append(topic)
    return matches


def understand(question: str, recent: list[str], entities: list[dict], *, context: str = "") -> RecallQuery:
    """Split questions and resolve only unambiguous, recently mentioned graph aliases."""
    question = question.strip()[:1000]
    names: list[tuple[str, str]] = []
    for item in entities:
        for name in [item.get('name', ''), *item.get('aliases', [])]:
            name = name.strip()
            if len(name) >= 2:
                names.append((name, item['name']))
    def matched(text: str) -> list[str]:
        found, spans = [], []
        for alias, canonical in sorted(names, key=lambda item: -len(item[0])):
            pattern = re.escape(alias.casefold())
            if re.fullmatch(r'[a-z0-9_-]+', alias.casefold()):
                pattern = r'(?<![a-z0-9_])' + pattern + r'(?![a-z0-9_])'
            for match in re.finditer(pattern, text.casefold()):
                if any(start <= match.start() and end >= match.end() for start, end in spans):
                    continue
                spans.append(match.span()); found.append(canonical)
        return list(dict.fromkeys(found))
    retrieval_text = context[:600] if context else question
    found = matched(question)
    if context:
        found.extend(name for name in matched(retrieval_text) if name not in found)
    if re.search(r'她|他|它|他们|她们|这个人|那个人', question):
        for text in reversed(recent[-3:]):
            candidates = matched(text[:1000])
            if len(candidates) == 1 and candidates[0] not in found:
                found.append(candidates[0])
            if candidates:
                break
    parts = [part.strip() for part in re.split(r'[？?！!；;\n]+', retrieval_text) if part.strip()]
    intents = []
    if re.search(r'关系|认识|朋友|家人|同事|是谁|关联', retrieval_text):
        intents.append('graph')
    if re.search(r'喜欢|偏好|记得|以前|之前|上次|习惯|住在', retrieval_text):
        intents.append('memory')
    if re.search(r'文档|资料|知识库|文件|说明|介绍|设定', retrieval_text):
        intents.append('knowledge')
    selected = [alias for alias, canonical in names if canonical in found]
    topics = graph_topics(parts[:4], selected) if found else ()
    return RecallQuery(question, tuple(parts[:4] or [question]), tuple(found[:6]), tuple(intents), topics, context[:600])


def graph_title(item: dict, nodes: dict) -> str:
    """Label a candidate only after its endpoints passed the persona filter."""
    return f"{nodes[item['subject_id']]['name']} —{item['predicate']}→ {nodes[item['object_id']]['name']}"


def graph_marks(repo, owner: str | None, question: str) -> dict[str, str]:
    """Read active overrides for the account, persona and exact trimmed question."""
    if owner is None:
        return {}
    items = repo.storage.document('graph_retrieval_marks', {}).get('items', [])
    return {item['relation_id']: item['action'] for item in items if item['persona_id'] == owner and item['question'] == question.strip()}


def graph_candidates(repo, plan: RecallQuery, limit: int = 8, *, persona_id: str | None = None, trace: RecallTrace | None = None, semantic: dict[str, tuple[str, float]] | None = None, mark_question: str | None = None) -> list[dict]:
    """Rank active one-hop facts by matched entities, relation terms and fact quality."""
    nodes, hidden = {}, set()
    for item in repo.all('entity'):
        if not repo.active(item):
            if trace is not None:
                trace.exclude('graph_inactive')
        elif persona_id is not None and not repo.scopes.visible('entity', item['id'], persona_id):
            hidden.add(item['id'])
            if trace is not None:
                trace.exclude('entity_scope')
        else:
            nodes[item['id']] = item
    if not nodes and trace is None:
        return []
    seeds = {identity for identity, item in nodes.items() if item['name'] in plan.entities}
    marks = graph_marks(repo, persona_id, mark_question if mark_question is not None else plan.original)
    term_groups = [meaningful_terms(part) for part in plan.queries]
    scored: list[tuple[float, dict, list[str]]] = []
    for item in repo.all('relation'):
        endpoints = {item['subject_id'], item['object_id']}
        if not repo.active(item):
            if trace is not None:
                trace.exclude('graph_inactive')
            continue
        if endpoints & hidden or (persona_id is not None and not repo.scopes.visible('relation', item['id'], persona_id)):
            if trace is not None:
                trace.exclude('relation_scope')
            continue
        if not endpoints.issubset(nodes):
            if trace is not None:
                trace.exclude('inactive_endpoint')
            continue
        hits = len(endpoints & seeds)
        action = marks.get(item['id'])
        if action == 'exclude':
            if trace is not None:
                trace.exclude('graph_mark_excluded')
            continue
        preferred = action == 'prefer'
        topic_matches = graph_topic_matches(item, nodes, seeds, plan.topics, repo, persona_id) if hits and plan.topics else []
        pair_question = hits == 2 and any(re.search(r'什么关系|有何关联', part) for part in plan.queries)
        if not preferred and plan.topics and not topic_matches and not pair_question:
            if trace is not None and hits:
                trace.exclude('graph_topic', graph_title(item, nodes), item['id'])
            continue
        relation_text = (item['predicate'] + ' ' + item.get('note', '')).casefold()
        lexical = max((sum(term.casefold() in relation_text for term in terms) for terms in term_groups), default=0)
        if not preferred and not hits and lexical < 2:
            if trace is not None:
                trace.exclude('graph_relevance', graph_title(item, nodes), item['id'])
            continue
        quality = max(0, min(100, item.get('quality', {}).get('score', 65))) / 100
        matches = []
        if trace is not None:
            matches = sorted({nodes[identity]['name'] for identity in endpoints & seeds})
            matches += list(dict.fromkeys(term for terms in term_groups for term in terms if term in relation_text))
            matches.extend(topic for topic in topic_matches if topic not in matches)
        ranked = (semantic or {}).get(item['id'])
        boost = max(0, ranked[1]) if ranked and ranked[0] == graph_vector_text(item, nodes) else 0
        scored.append((hits * 4 + len(topic_matches) * 3 + min(lexical, 3) + quality * .25 + (0.25 if 'graph' in plan.intents else 0) + boost, item, matches))
    for identity in seeds if not plan.topics else ():
        item = nodes[identity]
        names = [item['name'], *item.get('aliases', [])]
        matches = [name for name in names if name.casefold() in plan.original.casefold()] if trace is not None else []
        scored.append((2 + max(0, min(100, item.get('quality', {}).get('score', 65))) / 400, item, matches or [item['name']]))
    scored.sort(key=lambda pair: (mark_rank(marks.get(pair[1]['id'])), -pair[0], pair[1]['id']))
    selected, seen = [], set()
    for score, item, matches in scored:
        key = (item['kind'], item.get('subject_id'), item.get('predicate', '').casefold(), item.get('object_id')) if item['kind'] == 'relation' else ('entity', item['id'])
        if key in seen:
            if trace is not None:
                trace.exclude('duplicate', graph_title(item, nodes), item['id'], round(score, 3))
            continue
        seen.add(key)
        if trace is not None and len(selected) >= limit:
            if item['kind'] == 'relation':
                trace.exclude('result_limit', graph_title(item, nodes), item['id'], round(score, 3))
            else:
                trace.exclude('result_limit')
            continue
        fact = {key: value for key, value in item.items() if key not in {'sources', 'history'}}
        if item['kind'] == 'relation':
            fact['subject'] = nodes[item['subject_id']]['name']
            fact['object'] = nodes[item['object_id']]['name']
        result = {'fact': fact, 'score': round(score, 3)}
        if trace is not None:
            result.update(matches=matches, evidence=item.get('sources', []))
        selected.append(result)
        if len(selected) >= limit and trace is None:
            break
    return selected


def graph_vector_text(item: dict, nodes: dict | None = None) -> str:
    """Build the same bounded relation text before and after a provider request."""
    title = graph_title(item, nodes) if nodes is not None else f"{item['subject']} —{item['predicate']}→ {item['object']}"
    return (title + ' ' + item.get('note', ''))[:500]
