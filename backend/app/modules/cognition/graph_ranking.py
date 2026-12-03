"""Optional vector ranking after local graph eligibility checks."""

import asyncio
import math

from app.modules.cognition.recall import RecallQuery, RecallTrace, graph_candidates, graph_vector_text
from app.modules.knowledge.embedding import embed


async def rank_graph(repo, knowledge, plan: RecallQuery, owner: str, *, limit: int = 8, trace: RecallTrace | None = None) -> tuple[list[dict], str]:
    """Rerank eligible relations with a bounded online batch and fall back locally."""
    ranking = repo.storage.document('graph_retrieval_options', {})
    scores: dict[str, tuple[str, float]] = {}
    notice = ''
    if ranking.get('embedding') and knowledge and plan.topics:
        candidates = graph_candidates(repo, plan, 24, persona_id=owner)
        relations = {item['fact']['id']: graph_vector_text(item['fact']) for item in candidates if item['fact']['kind'] == 'relation'}
        if relations:
            try:
                config = knowledge.current_config()
                profile, key = knowledge.connection(config)
                query, *vectors = await asyncio.wait_for(
                    embed(profile, key, config['model'], [' '.join(plan.topics), *relations.values()], config['dimension']),
                    timeout=3,
                )
                if knowledge.current_config()['fingerprint'] != config['fingerprint']:
                    raise ValueError('Embedding 配置已变化')
                query_norm = math.hypot(*query)
                for (identity, text), vector in zip(relations.items(), vectors):
                    cosine = sum(a * b for a, b in zip(query, vector)) / query_norm / math.hypot(*vector)
                    scores[identity] = (text, min(1.0, cosine))
                notice = '已使用向量对通过主题检查的关系重新排序。'
            except Exception:
                scores.clear()
                notice = '图谱向量排序暂不可用，本次使用本地排序。'
    return graph_candidates(repo, plan, limit, persona_id=owner, trace=trace, semantic=scores), notice
