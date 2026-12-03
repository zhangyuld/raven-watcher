"""Bounded explicit fact operations reuse source-aware single-record lifecycle rules."""
from app.modules.cognition.contracts import FactBatchInput
from app.modules.cognition.retention import GraphRetention
from app.modules.cognition.service import CognitionService


class FactBatchOperations:
    """Report per-record outcomes without expanding selection to unselected facts."""

    def __init__(self, service: CognitionService) -> None:
        self.service, self.repo = service, service.repo
        self.retention = GraphRetention(self.repo)

    async def apply(self, value: FactBatchInput) -> dict:
        """Isolate each write and retain meaningful errors for partial completion."""
        result = {'succeeded': [], 'skipped': [], 'failed': []}
        self.repo.reconcile()
        for identity in value.identities:
            try:
                fact = self.repo.find(identity)
                if not fact:
                    if value.action == 'delete':
                        result['skipped'].append({'id': identity, 'reason': '记录已删除或由前序操作清理'})
                        continue
                    raise ValueError('记录不存在或已删除')
                if fact['kind'] != value.kind:
                    raise ValueError('记录类型与批量操作不一致')
                if value.action in {'confirm', 'reject'} and fact['status'] != 'pending':
                    result['skipped'].append({'id': identity, 'reason': '仅处理待审候选'})
                    continue
                if value.action == 'retain' and fact['status'] not in ({'confirmed', 'expired'} if value.kind == 'memory' else {'confirmed'}):
                    result['skipped'].append({'id': identity, 'reason': '请先确认记录，再设置长久保留'})
                    continue
                if value.action == 'release' and not fact.get('retained'):
                    result['skipped'].append({'id': identity, 'reason': '记录没有独立的长久保留标记'})
                    continue
                with self.repo.transaction():
                    if value.action == 'delete':
                        self.repo.delete(value.kind, identity)
                    elif value.action in {'confirm', 'reject'}:
                        decision = 'keep' if value.action == 'confirm' and value.kind == 'memory' else value.action
                        self.repo.review(value.kind, identity, decision)
                    elif value.action in {'retain', 'release'}:
                        self.retention.set(value.kind, identity, value.action == 'retain')
                    else:
                        before = self.service.governance.read(identity)
                        after = {**before, 'pinned': value.action == 'pin'}
                        self.service.governance.store(identity, after)
                        self.repo.audit(identity, value.kind, value.action, {'pinned': bool(before.get('pinned'))}, {'pinned': after['pinned']}, {'kind': 'manual', 'origin_id': identity})
                result['succeeded'].append(identity)
            except ValueError as error:
                result['failed'].append({'id': identity, 'reason': str(error)})
        await self.service.reconcile()
        if self.service.memory:
            self.service.memory.sync()
        return result
