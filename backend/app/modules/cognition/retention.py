"""Explicit human retention independent of disposable conversation evidence."""
import json
from app.modules.cognition.repository import CognitionRepository


class GraphRetention:
    """Protect facts and required graph endpoints with independent human evidence."""

    def __init__(self, repo: CognitionRepository) -> None:
        self.repo, self.db = repo, repo.db

    def set(self, kind: str, identity: str, enabled: bool, *, reconcile: bool = True) -> dict:
        """Toggle only this root's protection; other retained relations keep their endpoints."""
        if kind not in {'memory', 'entity', 'relation'}:
            raise ValueError('记录类型不支持长久保留')
        fact = self.repo.get(identity, kind)
        eligible = {'confirmed', 'expired', 'superseded'} if kind == 'memory' else {'confirmed'}
        if enabled and fact['status'] not in eligible:
            raise ValueError('请先确认记录')
        origin = 'retention:' + identity
        with self.repo.transaction():
            self.db.execute("DELETE FROM cognition_sources WHERE kind='manual' AND origin_id=?", (origin,))
            if enabled:
                targets = [fact]
                if kind == 'relation':
                    targets += [self.repo.get(fact[key], 'entity') for key in ('subject_id', 'object_id')]
                for target in targets:
                    if target['status'] not in eligible:
                        raise ValueError('请先确认关系两端实体')
                    fields = ('persona_id', 'category', 'key', 'content', 'expires_at') if target['kind'] == 'memory' else ('name', 'entity_type', 'aliases') if target['kind'] == 'entity' else ('subject_id', 'predicate', 'object_id', 'note', 'valid_from', 'valid_until')
                    source = {'kind': 'manual', 'origin_id': origin, 'title': '用户确认长久保留' if target['id'] == identity else '长久保留关系所需端点', 'text': json.dumps({key: target[key] for key in fields}, ensure_ascii=False), 'locator': target['id']}
                    self.repo.attach(target['id'], self.repo.evidence(source))
            self.repo.audit(identity, kind, 'retain' if enabled else 'release_retention', {}, {'retained': enabled}, {'kind': 'manual', 'origin_id': origin})
        if reconcile:
            self.repo.reconcile()
        return {'saved': True, 'exists': self.repo.find(identity) is not None}
