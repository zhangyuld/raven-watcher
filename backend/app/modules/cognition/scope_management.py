"""Explicit classification and provenance-only ownership backfill for existing local data."""
from __future__ import annotations
import time
from uuid import uuid4
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from app.modules.cognition.service import CognitionService


class ScopeManagement:
    """Keep scope maintenance separate from matching and never infer owners from document names."""

    def __init__(self, service: CognitionService) -> None:
        self.service, self.repo, self.storage = service, service.repo, service.repo.storage
        self.scopes = service.repo.scopes
        self.previews: dict[str, dict] = {}

    def records(self, kind: str) -> list[dict]:
        """Return lightweight labels for account-owned live resources."""
        if kind in {'entity', 'relation'}:
            return [{'id': item['id'], 'label': f"{item['name']} · {item['entity_type']}" if kind == 'entity' else f"{item['subject']} → {item['predicate']} → {item['object']}"} for item in self.repo.summaries(kind)]
        if kind not in {'library', 'document'}:
            raise ValueError('归属资源类型无效')
        table = 'knowledge_libraries' if kind == 'library' else 'knowledge_documents'
        if kind == 'document':
            return [dict(row) for row in self.storage.db.execute("SELECT d.id,l.name || ' / ' || d.name AS label FROM knowledge_documents d JOIN knowledge_libraries l ON l.id=d.library_id ORDER BY d.rowid DESC")]
        return [dict(row) for row in self.storage.db.execute(f'SELECT id,name AS label FROM {table} ORDER BY rowid DESC')]

    def suggestion(self, kind: str, identity: str) -> list[str] | None:
        """Only consistent, explicit source ownership can propose a legacy graph assignment."""
        if kind not in {'entity', 'relation'}:
            return None
        fact = self.repo.get(identity, kind)
        values = [self.scopes.source_owners(source) for source in fact['sources'] if not (source['kind'] == 'manual' and source['origin_id'].startswith('retention:'))]
        if not values or any(value is None or not value for value in values):
            return None
        normalized = {tuple(sorted(value)) for value in values}
        return list(next(iter(normalized))) if len(normalized) == 1 else None

    def list(self, kind: str, query: str, page: int, page_size: int, unassigned: bool) -> dict:
        """Paginate assignment metadata independently of the graph's drawing and list filters."""
        rows = []
        for item in self.records(kind):
            owners = self.scopes.owners(kind, item['id'])
            if query.casefold() not in item['label'].casefold() or unassigned and owners is not None:
                continue
            inherited = kind == 'document' and not self.storage.db.execute('SELECT 1 FROM recall_scopes WHERE kind=? AND identity=?', (kind, item['id'])).fetchone()
            rows.append({**item, 'owners': owners, 'inherited': bool(inherited)})
        total = len(rows); page = min(page, max(1, (total + page_size - 1) // page_size))
        return {'items': rows[(page-1)*page_size:page*page_size], 'total': total, 'page': page, 'page_size': page_size}

    def assign(self, kind: str, identities: list[str], owners: list[str] | None, inherit: bool = False) -> dict:
        """Apply an explicit batch choice without modifying document indexes or graph assertions."""
        if kind in {'entity', 'relation'} and owners is None:
            raise ValueError('图谱记录必须指定归属')
        known = {profile.id for profile in self.service.preferences.get().personas}
        if owners is not None and set(owners) - known:
            raise ValueError('所选人格已删除，请重新选择')
        live = {item['id'] for item in self.records(kind)}
        if set(identities) - live:
            raise ValueError('部分记录已删除，请刷新后重试')
        if inherit and kind != 'document':
            raise ValueError('只有文档支持继承知识库归属')
        with self.repo.transaction():
            for identity in identities:
                if inherit:
                    self.storage.db.execute('DELETE FROM recall_scopes WHERE kind=? AND identity=?', (kind, identity))
                else:
                    self.scopes.write(kind, identity, owners, explicit=True)
        return {'updated': len(set(identities))}

    def backfill_graph_owners(self) -> None:
        """Fill legacy scopes only when live sources agree on known persona IDs."""
        rows = self.storage.db.execute("""SELECT r.kind,r.id FROM cognition_records r
            LEFT JOIN recall_scopes s ON s.kind=r.kind AND s.identity=r.id
            WHERE r.kind IN ('entity','relation') AND s.owners IS NULL AND coalesce(s.explicit,0)=0""").fetchall()
        if not rows:
            return
        known = {profile.id for profile in self.service.preferences.get().personas}
        with self.repo.transaction():
            for kind, identity in rows:
                owners = self.suggestion(kind, identity)
                if owners and set(owners) <= known:
                    self.scopes.write(kind, identity, owners)

    def preview(self) -> dict:
        """Prepare only unclassified legacy graph suggestions; no record is changed."""
        self.repo.reconcile()
        candidates = []
        for kind in ('entity', 'relation'):
            for item in self.records(kind):
                if self.scopes.owners(kind, item['id']) is not None:
                    continue
                owners = self.suggestion(kind, item['id'])
                if owners:
                    candidates.append({'kind': kind, **item, 'owners': owners})
                if len(candidates) >= 2000:
                    break
            if len(candidates) >= 2000:
                break
        identity = uuid4().hex
        self.previews = {key: value for key, value in self.previews.items() if value['expires'] > time.monotonic()}
        if len(self.previews) >= 5: self.previews.pop(next(iter(self.previews)))
        self.previews[identity] = {'items': candidates, 'expires': time.monotonic() + 900}
        return {'preview_id': identity, 'items': candidates}

    def confirm(self, identity: str) -> dict:
        """Revalidate captured provenance before explicitly accepting a backfill proposal."""
        self.repo.reconcile()
        preview = self.previews.get(identity)
        if not preview or preview['expires'] <= time.monotonic():
            raise ValueError('归属预览已过期，请重新生成')
        known = {profile.id for profile in self.service.preferences.get().personas}
        for item in preview['items']:
            if self.scopes.owners(item['kind'], item['id']) is not None or self.suggestion(item['kind'], item['id']) != item['owners'] or set(item['owners']) - known:
                raise ValueError('来源或归属已变化，请重新生成预览')
        with self.repo.transaction():
            for item in preview['items']:
                self.scopes.write(item['kind'], item['id'], item['owners'], explicit=True)
        self.previews.pop(identity)
        return {'updated': len(preview['items'])}
