"""Account-local persona scopes enforced before graph and knowledge recall."""
import json
from app.infrastructure.storage import Storage


class RecallScopes:
    """None means unclassified, an empty list means shared, and document absence inherits."""

    def __init__(self, storage: Storage) -> None:
        self.storage, self.db = storage, storage.db
        self.db.execute('CREATE TABLE IF NOT EXISTS recall_scopes(kind TEXT NOT NULL,identity TEXT NOT NULL,owners TEXT,explicit INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(kind,identity))')
        self.db.commit()

    def owners(self, kind: str, identity: str) -> list[str] | None:
        """Resolve a document override or its library's default; missing legacy data stays unknown."""
        row = self.db.execute('SELECT owners FROM recall_scopes WHERE kind=? AND identity=?', (kind, identity)).fetchone()
        if row:
            return json.loads(row[0]) if row[0] is not None else None
        if kind == 'document':
            document = self.db.execute('SELECT library_id FROM knowledge_documents WHERE id=?', (identity,)).fetchone()
            return self.owners('library', document[0]) if document else None
        return None

    def visible(self, kind: str, identity: str, owner: str) -> bool:
        """Only shared or explicitly matching owners can enter a persona's recall."""
        owners = self.owners(kind, identity)
        return owners is not None and (not owners or owner in owners)

    def write(self, kind: str, identity: str, owners: list[str] | None, *, explicit: bool = False) -> None:
        """Persist scope independently of fact edits and source deletion."""
        self.db.execute('INSERT INTO recall_scopes VALUES (?,?,?,?) ON CONFLICT(kind,identity) DO UPDATE SET owners=excluded.owners,explicit=excluded.explicit', (kind, identity, json.dumps(sorted(set(owners))) if owners is not None else None, int(explicit)))

    def source_owners(self, source: dict) -> list[str] | None:
        """Use captured provenance only, never infer ownership from names in the text."""
        if source['kind'] == 'message':
            row = self.db.execute("SELECT memory_personas FROM messages WHERE id=? AND role='user'", (source['origin_id'],)).fetchone()
            owners = json.loads(row[0]) if row else []
            return owners or None
        if source['kind'] == 'document':
            row = self.db.execute('SELECT document_id FROM knowledge_chunks WHERE id=?', (source['origin_id'],)).fetchone()
            return self.owners('document', row[0]) if row else None
        if source['kind'] == 'memory':
            row = self.db.execute("SELECT value FROM cognition_records WHERE id=? AND kind='memory'", (source['origin_id'],)).fetchone()
            owner = json.loads(row[0]).get('persona_id', '') if row else None
            return [owner] if owner else [] if row else None
        return [] if source['kind'] == 'manual' else None

    def same_source(self, kind: str, identity: str, source: dict) -> bool:
        """Do not combine same-named private assertions from different ownership namespaces."""
        existing, incoming = self.owners(kind, identity), self.source_owners(source)
        if existing is None and incoming is None:
            return True  # Both remain unclassified and therefore unavailable to every persona.
        return existing is not None and incoming is not None and sorted(existing) == sorted(incoming)
