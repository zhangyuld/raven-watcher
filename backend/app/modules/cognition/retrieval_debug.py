"""Read-only diagnostics for the automatic recall selectors used by chat."""

import asyncio
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, field_validator

from app.modules.cognition.recall import RecallTrace, graph_marks, meaningful_terms, understand
from app.modules.cognition.graph_ranking import rank_graph
from app.modules.cognition.retrieval_marks import retrieval_marks
from app.modules.cognition.repository import CognitionRepository
from app.modules.cognition.service import CognitionService
from app.modules.knowledge.service import KnowledgeService
from app.modules.memory.service import MemoryService
from app.modules.settings.service import SettingsService


class RetrievalTestInput(BaseModel):
    """A standalone question and persona, optionally with an explicit knowledge scope."""

    domain: Literal['knowledge', 'graph', 'memory']
    persona_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=1000)
    library_ids: list[str] | None = Field(default=None, max_length=100)

    @field_validator('question')
    @classmethod
    def nonblank(cls, value: str) -> str:
        """Reject empty test questions before a provider can be called."""
        if not value.strip():
            raise ValueError('请输入测试问题')
        return value.strip()


class GraphExample(BaseModel):
    """Expected visibility in the returned top results for a question and persona."""

    persona_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=1000)
    relation_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    expected: bool


class GraphRankingOptions(BaseModel):
    """Explicit opt-in to sending eligible graph facts to the configured provider."""

    embedding: bool


class ItemMark(BaseModel):
    """A correction to a knowledge chunk or memory record."""

    persona_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=1000)
    item_id: str = Field(pattern=r'^(?:[a-f0-9]{32}|summary-[a-f0-9]{64})$')
    action: Literal['prefer', 'demote', 'exclude', 'clear']


class GraphMark(GraphExample):
    """Persist an active correction separately from older regression expectations."""

    expected: bool = False
    action: Literal['prefer', 'demote', 'exclude', 'clear']


def visible_evidence(repo: CognitionRepository, sources: list[dict], owner: str) -> list[dict]:
    """Keep evidence from another persona out even when the parent fact is shared."""
    evidence = []
    for source in sources:
        owners = repo.scopes.source_owners(source)
        if owners is not None and (not owners or owner in owners):
            evidence.append({'title': source['title'], 'text': source['text'][:400]})
        if len(evidence) == 3:
            break
    return evidence


def retrieval_debug_router(preferences: SettingsService, cognition: CognitionService, knowledge: KnowledgeService, memory: MemoryService) -> APIRouter:
    """Expose a desktop settings diagnostic using the active account's services."""
    router = APIRouter()
    storage = cognition.storage

    def mark_title(domain: str, identity: str, owner: str) -> str | None:
        """Resolve a label only while the record remains visible to the persona."""
        if domain == 'knowledge':
            row = storage.db.execute("SELECT d.id,d.name,c.locator FROM knowledge_chunks c JOIN knowledge_documents d ON d.id=c.document_id WHERE c.id=?", (identity,)).fetchone()
            if row and knowledge.repo.scopes.visible('document', row['id'], owner):
                return f"{row['name']} · {row['locator']}"
        else:
            row = next((item for item in memory.records() if item['id'] == identity and not item['deleted'] and item['persona_id'] in {'', owner}), None)
            if row:
                return row['payload'].get('key') or '跨会话摘要'
        return None

    @router.put('/retrieval/{domain}/item-mark')
    async def save_item_mark(domain: Literal['knowledge', 'memory'], value: ItemMark) -> dict:
        """Persist or undo one correction without changing graph or index data."""
        owner, question = value.persona_id, value.question.strip()
        if not question or not any(profile.id == owner for profile in preferences.get().personas):
            raise ValueError('请选择有效人格并输入测试问题')
        if value.action != 'clear' and mark_title(domain, value.item_id, owner) is None:
            raise ValueError('当前人格不可见该条目')
        key = f'{domain}_retrieval_marks'
        items = storage.document(key, {}).get('items', [])
        retained = [item for item in items if (item['persona_id'], item['question'], item['item_id']) != (owner, question, value.item_id)]
        if value.action != 'clear':
            retained.append({**value.model_dump(), 'question': question})
        storage.save_document(key, {'items': retained})
        return {'saved': True}

    @router.put('/retrieval/graph/mark')
    async def save_mark(value: GraphMark) -> dict:
        """Set or undo a correction for a single persona, question and relation."""
        owner, question = value.persona_id, value.question.strip()
        if not question or not any(profile.id == owner for profile in preferences.get().personas):
            raise ValueError('请选择有效人格并输入测试问题')
        repo = cognition.repo
        if value.action != 'clear':
            relation = repo.get(value.relation_id, 'relation')
            if not repo.scopes.visible('relation', value.relation_id, owner) or not all(
                repo.scopes.visible('entity', relation[key], owner) for key in ('subject_id', 'object_id')
            ):
                raise ValueError('当前人格不可见该关系')
        items = storage.document('graph_retrieval_marks', {}).get('items', [])
        retained = [item for item in items if (item['persona_id'], item['question'], item['relation_id']) != (owner, question, value.relation_id)]
        if value.action != 'clear':
            retained.append({'persona_id': owner, 'question': question, 'relation_id': value.relation_id, 'action': value.action})
        storage.save_document('graph_retrieval_marks', {'items': retained})
        return {'saved': True}

    @router.get('/retrieval/graph/options')
    async def graph_options() -> dict:
        """Read this account's graph reranking preference."""
        return {'embedding': bool(storage.document('graph_retrieval_options', {}).get('embedding'))}

    @router.put('/retrieval/graph/options')
    async def save_graph_options(value: GraphRankingOptions) -> dict:
        """Persist the explicit graph data sharing choice."""
        if value.embedding:
            knowledge.current_config()
        storage.save_document('graph_retrieval_options', value.model_dump())
        return value.model_dump()

    @router.put('/retrieval/graph/example')
    async def save_example(value: GraphExample) -> dict:
        """Upsert one bounded example without changing production retrieval."""
        owner, question = value.persona_id, value.question.strip()
        repo = cognition.repo
        if not question or not any(profile.id == owner for profile in preferences.get().personas):
            raise ValueError('请选择有效人格并输入测试问题')
        relation = repo.get(value.relation_id, 'relation')
        if not repo.scopes.visible('relation', relation['id'], owner) or not all(
            repo.scopes.visible('entity', relation[key], owner) for key in ('subject_id', 'object_id')
        ):
            raise ValueError('当前人格不可见该关系')
        examples = storage.document('graph_retrieval_examples', {}).get('items', [])
        example = {**value.model_dump(), 'question': question}
        retained = [item for item in examples if any(item[key] != example[key] for key in ('persona_id', 'question', 'relation_id'))]
        storage.save_document('graph_retrieval_examples', {'items': [example, *retained][:200]})
        return {'saved': True}

    @router.get('/retrieval/graph/examples')
    async def graph_examples(persona_id: str) -> list[str]:
        """List previously saved questions for the selected persona."""
        examples = storage.document('graph_retrieval_examples', {}).get('items', [])
        return list(dict.fromkeys(item['question'] for item in examples if item['persona_id'] == persona_id))

    @router.post('/retrieval/test')
    async def test_retrieval(value: RetrievalTestInput) -> dict:
        """Rank one question without saving citations, messages or memory."""
        owner = value.persona_id
        if not any(profile.id == owner for profile in preferences.get().personas):
            raise ValueError('所选人格已删除，请重新选择')
        settings = cognition.settings()
        repo = cognition.repo
        entities = []
        if value.domain == 'graph' or settings['graph_enabled']:
            entities = [item for item in repo.all('entity') if repo.active(item) and repo.scopes.visible('entity', item['id'], owner)]
        plan = understand(value.question, [], entities)
        trace = RecallTrace()
        hits, notices, checks, marks = [], [], [], []
        if value.domain == 'knowledge':
            try:
                result = await asyncio.wait_for(
                    knowledge.search(plan.expanded, knowledge.scope(value.library_ids), None, 3, queries=list(plan.queries), persona_id=owner, trace=trace, mark_question=value.question),
                    timeout=8,
                )
            except TimeoutError as error:
                raise ValueError('向量检索超过 8 秒，请检查 Embedding 服务后重试') from error
            hits = result['results']
            if not hits:
                notices.append(result['message'])
        elif value.domain == 'graph':
            if not settings['graph_enabled']:
                notices.append('聊天的图谱检索开关已关闭，本次仍运行检索规则供排查。')
            ranked, notice = await rank_graph(repo, knowledge, plan, owner, trace=trace)
            if notice:
                notices.append(notice)
            for result in ranked:
                fact = result['fact']
                title = fact['name'] if fact['kind'] == 'entity' else f"{fact['subject']} —{fact['predicate']}→ {fact['object']}"
                hits.append({
                    'id': fact['id'], 'title': title, 'text': fact.get('note', '') or fact.get('entity_type', ''),
                    'score': result['score'], 'matches': result['matches'], 'kind': fact['kind'],
                    'evidence': visible_evidence(repo, result['evidence'], owner),
                })
            if plan.entities and plan.topics and not hits:
                notices.append('已识别主体，但未找到符合主题的图谱关系。')
            titles = {hit['id']: hit['title'] for hit in hits}
            for identity, action in graph_marks(repo, owner, value.question).items():
                relation = repo.find(identity)
                title = '关系已删除或对当前人格不可见'
                status = title
                if relation and relation['kind'] == 'relation' and repo.scopes.visible('relation', identity, owner):
                    endpoints = [repo.find(relation[key]) for key in ('subject_id', 'object_id')]
                    if all(node and repo.scopes.visible('entity', node['id'], owner) for node in endpoints):
                        title = f"{relation['subject']} —{relation['predicate']}→ {relation['object']}"
                        if action == 'exclude':
                            status = '已排除'
                        elif not repo.active(relation) or not all(repo.active(node) for node in endpoints):
                            status = '关系或端点未确认，或不在有效期内'
                        else:
                            status = '已命中' if identity in titles else '未进入结果，可能重复或超出条数'
                marks.append({'id': identity, 'title': title, 'action': action, 'status': status})
            for example in storage.document('graph_retrieval_examples', {}).get('items', []):
                if example['persona_id'] != owner or example['question'] != value.question:
                    continue
                identity = example['relation_id']
                relation = repo.find(identity)
                if not relation or relation['kind'] != 'relation' or not repo.scopes.visible('relation', identity, owner) or not all(
                    repo.scopes.visible('entity', relation[key], owner) for key in ('subject_id', 'object_id')
                ):
                    continue
                title = f"{relation['subject']} —{relation['predicate']}→ {relation['object']}"
                if not any(mark['id'] == identity for mark in marks):
                    checks.append({'id': identity, 'title': title, 'expected': example['expected'], 'returned': identity in titles})
        else:
            if not settings['memory_enabled']:
                notices.append('聊天的记忆检索开关已关闭，本次仍运行检索规则供排查。')
            for item in await memory.rank_context(owner, '', plan.expanded, trace, mark_question=value.question):
                payload = item['payload']
                evidence = visible_evidence(repo, payload.get('sources', []), owner)
                if item['kind'] == 'summary':
                    evidence = [{'title': '此前对话用户原话', 'text': payload['text'][:400]}]
                hits.append({
                    'id': item['id'],
                    'title': payload.get('key') or '跨会话摘要', 'text': item['text'][:600],
                    'score': item['score'], 'matches': item['matches'], 'semantic': item['semantic'],
                    'kind': item['kind'], 'evidence': evidence,
                })
        if value.domain != 'graph':
            returned = {hit['id'] for hit in hits}
            for identity, action in retrieval_marks(storage, value.domain, owner, value.question).items():
                title = mark_title(value.domain, identity, owner)
                if title is None:
                    status = '条目已删除或对当前人格不可见'
                elif action == 'exclude':
                    status = '已排除'
                elif identity in returned:
                    status = '已命中'
                else:
                    status = '未命中，请检查范围、有效状态、索引或返回上限' if value.domain == 'knowledge' else '未命中，请检查有效状态、去重或返回上限'
                marks.append({'id': identity, 'title': title or '条目不可用', 'action': action, 'status': status})
        return {
            'hits': hits, 'notices': notices, 'queries': plan.queries, 'entities': plan.entities,
            'terms': meaningful_terms(plan.expanded),
            'topics': plan.topics if value.domain == 'graph' else [],
            'counts': {reason: count for reason, count in trace.counts.items() if count},
            'filtered': trace.filtered,
            'checks': checks,
            'marks': marks,
        }

    return router
