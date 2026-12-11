"""Local fact lifecycle and provenance; no vector model or external graph server."""

from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Callable
import hashlib
import json
from uuid import uuid4
from app.infrastructure.storage import Storage, now
from app.modules.cognition.contracts import MemoryInput, EntityInput, RelationInput
from app.modules.cognition.guards import guard_keys
from app.modules.cognition.scopes import RecallScopes
from app.modules.cognition.graph_read import invalid_sources, canvas_graph


class CognitionRepository:
    """Keep assertions separate from immutable supporting sources."""

    def __init__(self, storage: Storage) -> None:
        """Apply additive tables and recover interrupted extraction jobs."""
        self.storage, self.db = storage, storage.db
        self.on_changed: Callable[[],None] | None = None
        self.scopes = RecallScopes(storage)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS cognition_facts (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, value TEXT NOT NULL,
                status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS cognition_kind_status ON cognition_facts(kind,status);
            CREATE TABLE IF NOT EXISTS cognition_sources (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, origin_id TEXT NOT NULL,
                title TEXT NOT NULL, text TEXT NOT NULL, locator TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS cognition_origin ON cognition_sources(kind,origin_id);
            CREATE TABLE IF NOT EXISTS cognition_evidence (
                owner_id TEXT NOT NULL REFERENCES cognition_facts(id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES cognition_sources(id) ON DELETE CASCADE,
                PRIMARY KEY(owner_id,source_id)
            );
            CREATE TABLE IF NOT EXISTS cognition_candidates (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, value TEXT NOT NULL,
                status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS cognition_candidate_kind ON cognition_candidates(kind,status);
            CREATE TABLE IF NOT EXISTS cognition_candidate_evidence (
                owner_id TEXT NOT NULL REFERENCES cognition_candidates(id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES cognition_sources(id) ON DELETE CASCADE,
                PRIMARY KEY(owner_id,source_id)
            );
            DROP VIEW IF EXISTS cognition_records;
            CREATE VIEW cognition_records AS
                SELECT id,kind,value,status,created_at,updated_at,rowid AS sequence FROM cognition_facts
                UNION ALL
                SELECT id,kind,value,status,created_at,updated_at,rowid AS sequence FROM cognition_candidates;
            CREATE VIEW IF NOT EXISTS cognition_all_evidence AS
                SELECT * FROM cognition_evidence UNION ALL SELECT * FROM cognition_candidate_evidence;
            CREATE TABLE IF NOT EXISTS cognition_jobs (
                id TEXT PRIMARY KEY, mode TEXT NOT NULL, source_kind TEXT NOT NULL,
                source_id TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL,
                error TEXT NOT NULL DEFAULT '', count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS message_extractions (
                message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                mode TEXT NOT NULL, job_id TEXT REFERENCES cognition_jobs(id) ON DELETE SET NULL,
                error TEXT NOT NULL DEFAULT '', PRIMARY KEY(message_id,mode)
            );
            CREATE TABLE IF NOT EXISTS cognition_guards (
                signature TEXT PRIMARY KEY, kind TEXT NOT NULL, target_id TEXT NOT NULL,
                action TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cognition_changes (
                id TEXT PRIMARY KEY, record_id TEXT NOT NULL, kind TEXT NOT NULL, action TEXT NOT NULL,
                before_value TEXT NOT NULL, after_value TEXT NOT NULL, source_kind TEXT NOT NULL,
                source_id TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS cognition_changes_record ON cognition_changes(record_id);
            CREATE INDEX IF NOT EXISTS cognition_evidence_source ON cognition_evidence(source_id);
            CREATE INDEX IF NOT EXISTS cognition_candidate_evidence_source ON cognition_candidate_evidence(source_id);
            CREATE INDEX IF NOT EXISTS cognition_canvas_order ON cognition_facts(kind,status,created_at DESC);
        """)
        if "result" not in {row[1] for row in self.db.execute("PRAGMA table_info(cognition_jobs)")}:
            self.db.execute("ALTER TABLE cognition_jobs ADD COLUMN result TEXT NOT NULL DEFAULT '[]'")
        job_columns = {row[1] for row in self.db.execute("PRAGMA table_info(cognition_jobs)")}
        for column, default in (("admission", "review"), ("summary", "{}")):
            if column not in job_columns:
                self.db.execute(f"ALTER TABLE cognition_jobs ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'")
        # Preserve candidate identities and evidence before cascading the old formal rows away.
        with self.transaction():
            self.db.execute("""INSERT OR IGNORE INTO cognition_candidates (id,kind,value,status,created_at,updated_at)
                SELECT id,kind,value,status,created_at,updated_at FROM cognition_facts WHERE status IN ('pending','rejected')""")
            self.db.execute("INSERT OR IGNORE INTO cognition_candidate_evidence SELECT e.* FROM cognition_evidence e JOIN cognition_candidates c ON c.id=e.owner_id")
            self.db.execute("DELETE FROM cognition_facts WHERE status IN ('pending','rejected')")
        self.db.execute("UPDATE cognition_jobs SET status='interrupted',error='上次提取被中断，请手动重试' WHERE status IN ('pending','running')")
        if not storage.document("cognition_guards_v1", {}).get("migrated"):
            for row in self.db.execute("SELECT * FROM cognition_records").fetchall():
                value = json.loads(row["value"])
                manual = self.db.execute("SELECT 1 FROM cognition_all_evidence e JOIN cognition_sources s ON s.id=e.source_id WHERE e.owner_id=? AND s.kind='manual'", (row["id"],)).fetchone()
                if manual or row["status"] == "rejected":
                    self.protect(row["kind"], value, row["id"], "rejected" if row["status"] == "rejected" else "locked")
            storage.save_document("cognition_guards_v1", {"migrated": True})
        if self.db.execute("PRAGMA user_version").fetchone()[0] < 13:
            self.db.execute("PRAGMA user_version=13")
        self.db.commit()

    @contextmanager
    def transaction(self):
        """Nest savepoints so multi-fact publication either fully succeeds or rolls back."""
        identity = "cognition_" + uuid4().hex
        self.db.execute(f"SAVEPOINT {identity}")
        try:
            yield
            self.db.execute(f"RELEASE SAVEPOINT {identity}")
        except BaseException:
            self.db.execute(f"ROLLBACK TO SAVEPOINT {identity}")
            self.db.execute(f"RELEASE SAVEPOINT {identity}")
            raise

    def record_table(self, identity: str) -> str:
        """Resolve only internally selected table names, never caller-supplied SQL identifiers."""
        return "cognition_candidates" if self.db.execute("SELECT 1 FROM cognition_candidates WHERE id=?", (identity,)).fetchone() else "cognition_facts"

    def attach(self, identity: str, source_id: str) -> None:
        """Keep candidate evidence physically separate from approved fact evidence."""
        table = "cognition_candidate_evidence" if self.record_table(identity) == "cognition_candidates" else "cognition_evidence"
        self.db.execute(f"INSERT OR IGNORE INTO {table} VALUES (?,?)", (identity, source_id))

    def protect(self, kind: str, value: dict, identity: str, action: str) -> None:
        """Persist deliberate human changes; deleting facts must not silently remove these guards."""
        if action == "locked" and kind == "memory":
            for signature in guard_keys(kind, value, exact=True):
                self.db.execute("DELETE FROM cognition_guards WHERE signature=? AND action='rejected'", (signature,))
        for signature in guard_keys(kind, value, exact=kind == "memory" and action == "rejected"):
            self.db.execute("INSERT OR REPLACE INTO cognition_guards VALUES (?,?,?,?,?)", (signature, kind, identity, action, now()))

    def guard(self, kind: str, value: dict) -> dict | None:
        """Find an exact rejection or the user's broader edit/delete decision."""
        signatures = (guard_keys(kind, value, exact=True) if kind == "memory" else []) + guard_keys(kind, value)
        matches = [dict(row) for signature in signatures if (row := self.db.execute("SELECT * FROM cognition_guards WHERE signature=?", (signature,)).fetchone())]
        return next((row for row in matches if row["action"] in {"deleted", "rejected"}), matches[0] if matches else None)

    def audit(self, identity: str, kind: str, action: str, before: dict, after: dict, source: dict) -> None:
        """Retain bounded displayable change provenance without changing the record's source authority."""
        self.db.execute("INSERT INTO cognition_changes VALUES (?,?,?,?,?,?,?,?,?)", (uuid4().hex, identity, kind, action, json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False), source["kind"], source["origin_id"], now()))

    def history(self, identity: str) -> list[dict]:
        """Read the latest ten actual writes, keeping full source references in the database."""
        return [{**dict(row), "before_value": json.loads(row["before_value"]), "after_value": json.loads(row["after_value"])} for row in self.db.execute("SELECT * FROM cognition_changes WHERE record_id=? ORDER BY rowid DESC LIMIT 10", (identity,))]

    def remove_record(self, identity: str) -> None:
        """Delete a fact or staging record with its owned evidence."""
        self.db.execute(f"DELETE FROM {self.record_table(identity)} WHERE id=?", (identity,))

    def set_status(self, identity: str, status: str) -> None:
        """Promote validated or explicitly reviewed records with their evidence atomically."""
        old = self.record_table(identity)
        destination = "cognition_candidates" if status in {"pending", "rejected"} else "cognition_facts"
        if old != destination:
            self.db.execute(f"""INSERT INTO {destination} (id,kind,value,status,created_at,updated_at)
                SELECT id,kind,value,status,created_at,updated_at FROM {old} WHERE id=?""", (identity,))
            evidence = "cognition_candidate_evidence" if destination == "cognition_candidates" else "cognition_evidence"
            self.db.execute(f"INSERT INTO {evidence} SELECT owner_id,source_id FROM cognition_all_evidence WHERE owner_id=?", (identity,))
            self.db.execute(f"DELETE FROM {old} WHERE id=?", (identity,))
        self.db.execute(f"UPDATE {destination} SET status=?,updated_at=? WHERE id=?", (status, now(), identity))

    def source(self, kind: str, identity: str) -> dict:
        """Read only eligible live sources; assistant output is never a user fact."""
        if kind == "message":
            row = self.db.execute("SELECT m.content AS text,c.title,m.id AS locator FROM messages m JOIN conversations c ON c.id=m.conversation_id WHERE m.id=? AND m.role='user'", (identity,)).fetchone()
        elif kind == "document":
            row = self.db.execute("SELECT c.text,d.name AS title,c.locator FROM knowledge_chunks c JOIN knowledge_documents d ON d.id=c.document_id AND d.active_version=c.version_id AND d.source_missing=0 WHERE c.id=?", (identity,)).fetchone()
        elif kind == "memory":
            fact = self.get(identity, "memory")
            if not self.active(fact):
                raise ValueError("来源记忆尚未确认或已过期")
            return {"kind": kind, "origin_id": identity, "title": fact["key"], "text": fact["content"], "locator": identity}
        else:
            raise ValueError("来源类型无效")
        if not row or not row["text"].strip():
            raise ValueError("来源已删除、失效或不是用户消息")
        return {**dict(row), "kind": kind, "origin_id": identity}

    def sources(self) -> list[dict]:
        """Offer recent user messages, active document chunks and confirmed memories."""
        items = [{"kind": "message", "id": row["id"], "title": row["title"], "preview": row["content"][:160]} for row in self.db.execute("SELECT m.id,m.content,c.title FROM messages m JOIN conversations c ON c.id=m.conversation_id WHERE m.role='user' AND trim(m.content)<>'' ORDER BY m.rowid DESC LIMIT 100")]
        items += [{"kind": "document", "id": row["id"], "title": row["name"], "preview": row["text"][:160]} for row in self.db.execute("SELECT c.id,c.text,d.name FROM knowledge_chunks c JOIN knowledge_documents d ON d.id=c.document_id AND d.active_version=c.version_id AND d.source_missing=0 ORDER BY c.rowid DESC LIMIT 100")]
        items += [{"kind": "memory", "id": fact["id"], "title": fact["key"], "preview": fact["content"][:160]} for fact in self.all("memory") if self.active(fact)][:100]
        return items

    def evidence(self, source: dict) -> str:
        """Reuse identical source snapshots without copying credential or file paths."""
        identity = hashlib.sha256(json.dumps(source, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        self.db.execute("INSERT OR IGNORE INTO cognition_sources VALUES (?,?,?,?,?,?,?)", (identity, source["kind"], source["origin_id"], source["title"], source["text"], source["locator"], now()))
        return identity

    def reconcile(self, *, notify_unchanged: bool = True) -> None:
        """Prune unsupported facts recursively while preserving independent evidence."""
        before = self.db.total_changes
        with self.transaction():
            changed = True
            while changed:
                changed = False
                changed = bool(self.db.execute("DELETE FROM cognition_sources WHERE kind='manual' AND origin_id LIKE 'retention:%' AND NOT EXISTS (SELECT 1 FROM cognition_facts f WHERE f.id=substr(cognition_sources.origin_id,11))").rowcount)
                for source in invalid_sources(self.db, now()):
                    self.db.execute("UPDATE cognition_changes SET before_value='{}',after_value='{}',source_id='',action='source_removed' WHERE source_kind=? AND source_id=?", (source['kind'], source['origin_id']))
                    self.db.execute("DELETE FROM cognition_sources WHERE id=?", (source["id"],))
                    changed = True
                removed = self.db.execute("DELETE FROM cognition_facts WHERE NOT EXISTS (SELECT 1 FROM cognition_evidence e WHERE e.owner_id=cognition_facts.id)").rowcount
                removed += self.db.execute("DELETE FROM cognition_candidates WHERE NOT EXISTS (SELECT 1 FROM cognition_candidate_evidence e WHERE e.owner_id=cognition_candidates.id)").rowcount
                changed = changed or bool(removed)
                for table in ('cognition_facts', 'cognition_candidates'):
                    removed = self.db.execute(f"""DELETE FROM {table} WHERE kind='relation' AND
                        (NOT EXISTS(SELECT 1 FROM cognition_records n WHERE n.id=json_extract({table}.value,'$.subject_id'))
                        OR NOT EXISTS(SELECT 1 FROM cognition_records n WHERE n.id=json_extract({table}.value,'$.object_id')))""").rowcount
                    changed = changed or bool(removed)
            self.db.execute("DELETE FROM cognition_sources WHERE NOT EXISTS (SELECT 1 FROM cognition_all_evidence e WHERE e.source_id=cognition_sources.id)")
            self.db.execute("DELETE FROM cognition_changes WHERE NOT EXISTS (SELECT 1 FROM cognition_records r WHERE r.id=cognition_changes.record_id)")
            self.db.execute("UPDATE cognition_changes SET before_value='{}',after_value='{}',source_id='',action='source_removed' WHERE source_kind='message' AND source_id!='' AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.id=cognition_changes.source_id)")
        if self.on_changed and not self.db.in_transaction and (notify_unchanged or self.db.total_changes != before):
            self.on_changed()

    def find(self, identity: str) -> dict | None:
        """Decode a fact with live evidence and resolved relation labels."""
        row = self.db.execute("SELECT * FROM cognition_records WHERE id=?", (identity,)).fetchone()
        if not row:
            return None
        fact = {**json.loads(row["value"]), **{key: row[key] for key in ("id", "kind", "status", "created_at", "updated_at")}}
        fact["sources"] = [dict(item) for item in self.db.execute("SELECT s.* FROM cognition_sources s JOIN cognition_all_evidence e ON e.source_id=s.id WHERE e.owner_id=?", (identity,))]
        fact['retained'] = any(item['kind'] == 'manual' and item['origin_id'] == 'retention:' + identity for item in fact['sources'])
        fact['retained_by_relation'] = any(item['kind'] == 'manual' and item['origin_id'].startswith('retention:') and item['origin_id'] != 'retention:' + identity for item in fact['sources'])
        fact["history"] = self.history(identity)
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='cognition_quality'").fetchone():
            quality = self.db.execute('SELECT value FROM cognition_quality WHERE id=?',(identity,)).fetchone()
            if quality: fact['quality'] = json.loads(quality[0])
        if fact["kind"] == "memory":
            fact.setdefault('persona_id', '')
            fact["conflicts"] = []
            if fact["status"] == "confirmed" and fact["expires_at"] and fact["expires_at"] <= now():
                fact["status"] = "expired"
        if fact["kind"] == "relation":
            for key, field in (("subject_id", "subject"), ("object_id", "object")):
                endpoint = self.db.execute("SELECT value FROM cognition_records WHERE id=? AND kind='entity'", (fact[key],)).fetchone()
                fact[field] = json.loads(endpoint[0])["name"] if endpoint else "已删除实体"
        return fact

    def get(self, identity: str, kind: str) -> dict:
        """Resolve the requested domain identity without crossing fact types."""
        value = self.find(identity)
        if not value or value["kind"] != kind:
            raise ValueError("记录不存在或已删除")
        self.add_display_scope(value)
        return value

    def add_display_scope(self, fact: dict) -> None:
        """Attach ownership and lightweight endpoint labels for graph management."""
        kind = fact['kind']
        if kind in {'entity', 'relation'}:
            fact['scope_owners'] = self.scopes.owners(kind, fact['id'])
        if kind == 'relation':
            for side in ('subject', 'object'):
                identity = fact[f'{side}_id']
                row = self.db.execute("SELECT r.value,s.owners FROM cognition_records r LEFT JOIN recall_scopes s ON s.kind=r.kind AND s.identity=r.id WHERE r.kind='entity' AND r.id=?", (identity,)).fetchone()
                if row:
                    value = json.loads(row[0])
                    fact[f'{side}_entity'] = {'name': value['name'], 'entity_type': value['entity_type'], 'scope_owners': json.loads(row[1]) if row[1] is not None else None}

    def all(self, kind: str) -> list[dict]:
        """Load domain facts in stable newest-first order."""
        return [self.find(row[0]) for row in self.db.execute("SELECT id FROM cognition_records WHERE kind=? ORDER BY created_at DESC,sequence DESC", (kind,))]

    def active(self, fact: dict) -> bool:
        """Only confirmed facts inside their validity interval enter retrieval."""
        if fact["status"] != "confirmed" or self.record_table(fact["id"]) == "cognition_candidates":
            return False
        stamp = now()
        if fact.get("expires_at") and fact["expires_at"] <= stamp:
            return False
        return not (fact.get("valid_from") and fact["valid_from"] > stamp or fact.get("valid_until") and fact["valid_until"] <= stamp)

    def summaries(self, kind: str, area: str = "all", *, owner_scope: str = '') -> list[dict]:
        """Filter and count lightweight records before loading page-local evidence and history."""
        if area not in {"all", "candidates", "facts"}:
            raise ValueError("数据区域无效")
        has_quality = bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='cognition_quality'").fetchone())
        quality_field = ',q.value AS quality_value' if has_quality else ',NULL AS quality_value'
        quality_join = ' LEFT JOIN cognition_quality q ON q.id=r.id' if has_quality else ''
        scope = '' if area == 'all' else f" AND r.id IN (SELECT id FROM {'cognition_facts' if area == 'facts' else 'cognition_candidates'})"
        graph_record = kind in {'entity', 'relation'}
        owner_field = ',rs.owners AS scope_owners' if graph_record else ''
        owner_join = ' LEFT JOIN recall_scopes rs ON rs.kind=r.kind AND rs.identity=r.id' if graph_record else ''
        params = [kind]
        if owner_scope and graph_record:
            if owner_scope == 'shared':
                scope += ' AND json_array_length(rs.owners)=0'
            elif owner_scope == 'unassigned':
                scope += ' AND rs.owners IS NULL'
            elif owner_scope.startswith('persona:') and owner_scope[8:]:
                scope += ' AND EXISTS (SELECT 1 FROM json_each(rs.owners) WHERE value=?)'
                params.append(owner_scope[8:])
            else:
                raise ValueError('归属筛选无效')
        rows = self.db.execute('SELECT r.id,r.kind,r.status,r.created_at,r.updated_at,r.value' + quality_field + owner_field +
                               ' FROM cognition_records r' + quality_join + owner_join + ' WHERE r.kind=?' + scope +
                               ' ORDER BY r.created_at DESC,r.sequence DESC', params).fetchall()
        names = {row['id']: json.loads(row['value'])['name'] for row in self.db.execute("SELECT id,value FROM cognition_records WHERE kind='entity'")} if kind == 'relation' else {}
        retention: dict[str, set[str]] = {}
        if rows and kind in {'memory', 'entity', 'relation'}:
            for row in self.db.execute(
                """SELECT e.owner_id,s.origin_id FROM cognition_sources s
                   JOIN cognition_all_evidence e ON e.source_id=s.id
                   WHERE s.kind='manual' AND s.origin_id LIKE 'retention:%'"""
            ):
                retention.setdefault(row['owner_id'], set()).add(row['origin_id'])
        stamp = now()
        items = []
        for row in rows:
            item = {**json.loads(row['value']), **{key: row[key] for key in ('id', 'kind', 'status', 'created_at', 'updated_at')}}
            if graph_record:
                item['scope_owners'] = json.loads(row['scope_owners']) if row['scope_owners'] is not None else None
            if row['quality_value']:
                item['quality'] = json.loads(row['quality_value'])
            if kind == 'memory':
                item.setdefault('persona_id', '')
                if item['status'] == 'confirmed' and item.get('expires_at') and item['expires_at'] <= stamp:
                    item['status'] = 'expired'
            if kind == 'relation':
                item['subject'] = names.get(item['subject_id'], '已删除实体')
                item['object'] = names.get(item['object_id'], '已删除实体')
            if kind in {'memory', 'entity', 'relation'}:
                origins = retention.get(item['id'], ())
                own_origin = 'retention:' + item['id']
                item['retained'] = own_origin in origins
                item['retained_by_relation'] = any(origin != own_origin for origin in origins)
            items.append(item)
        return items

    def _load_graph_page_details(self, page_items: list[dict], kind: str) -> None:
        """Load source evidence, recent history and endpoint metadata for one graph page."""
        if not page_items:
            return
        records = {item['id']: item for item in page_items}
        for item in page_items:
            item.update(sources=[], history=[])
        identities = json.dumps(list(records))
        for row in self.db.execute(
            """SELECT e.owner_id,s.* FROM cognition_all_evidence e
               JOIN cognition_sources s ON s.id=e.source_id
               WHERE e.owner_id IN (SELECT value FROM json_each(?))
               ORDER BY e.owner_id,e.source_id""", (identities,)
        ):
            source = dict(row)
            records[source.pop('owner_id')]['sources'].append(source)
        for row in self.db.execute(
            """SELECT * FROM (
                   SELECT *,row_number() OVER (PARTITION BY record_id ORDER BY rowid DESC) AS position
                   FROM cognition_changes WHERE record_id IN (SELECT value FROM json_each(?))
               ) WHERE position<=10 ORDER BY record_id,position""", (identities,)
        ):
            change = dict(row)
            change.pop('position')
            for key in ('before_value', 'after_value'):
                change[key] = json.loads(change[key])
            records[change['record_id']]['history'].append(change)
        if kind == 'relation':
            endpoint_ids = {item[key] for item in page_items for key in ('subject_id', 'object_id')}
            endpoints = {}
            for row in self.db.execute(
                """SELECT r.id,r.value,s.owners FROM cognition_records r
                   LEFT JOIN recall_scopes s ON s.kind=r.kind AND s.identity=r.id
                   WHERE r.kind='entity' AND r.id IN (SELECT value FROM json_each(?))""",
                (json.dumps(sorted(endpoint_ids)),)
            ):
                value = json.loads(row['value'])
                endpoints[row['id']] = {'name': value['name'], 'entity_type': value['entity_type'],
                                        'scope_owners': json.loads(row['owners']) if row['owners'] is not None else None}
            for item in page_items:
                for side in ('subject', 'object'):
                    endpoint = endpoints.get(item[f'{side}_id'])
                    if endpoint:
                        item[f'{side}_entity'] = endpoint

    def conflicts(self, fact: dict) -> list[dict]:
        """Compare lightweight active assertions with the same owner, category and key."""
        return self._memory_conflicts([fact])[fact['id']]

    def _memory_conflicts(self, facts: list[dict]) -> dict[str, list[dict]]:
        """Read active assertions once and match conflicts for the requested facts."""
        if not facts:
            return {}

        def group_key(item: dict) -> tuple[str, str, str]:
            """Group assertions by owner and case-insensitive category and key."""
            return item.get('persona_id', ''), item['category'].casefold(), item['key'].casefold()

        groups: dict[tuple[str, str, str], list[dict]] = {group_key(fact): [] for fact in facts}
        for item in self.summaries('memory', 'facts'):
            key = group_key(item)
            if key in groups and self.active(item):
                groups[key].append(item)
        return {
            fact['id']: [
                {'id': item['id'], 'content': item['content']}
                for item in groups[group_key(fact)]
                if item['id'] != fact['id'] and item['content'] != fact['content']
            ]
            for fact in facts
        }

    def list(self, kind: str, query: str = "", status: str = "", area: str = "all", persona_id: str = '__all__', page: int = 1, page_size: int = 50, *, eligible: bool = False, exclude_id: str = '', entity_id: str = '', owner_scope: str = '') -> dict:
        """Filter by any comma-separated status and hydrate the requested page."""
        if page < 1 or page_size < 1 or page_size > 200:
            raise ValueError('分页参数无效')
        graph_record = kind in {'entity', 'relation'}
        self.reconcile(notify_unchanged=not graph_record)
        statuses = set(status.split(',')) if status else set()
        items = [item for item in self.summaries(kind, area, owner_scope=owner_scope)
                 if (kind != 'memory' or persona_id == '__all__' or item.get('persona_id', '') == persona_id)
                 and (not statuses or item['status'] in statuses) and self.matches(item, query)
                 and (not eligible or item['status'] in {'pending', 'confirmed'}) and item['id'] != exclude_id
                 and (not entity_id or kind == 'relation' and entity_id in (item['subject_id'], item['object_id']))]
        total = len(items)
        page = min(page, max(1, (total + page_size - 1) // page_size))
        selected = items[(page - 1) * page_size:page * page_size]
        if graph_record:
            self._load_graph_page_details(selected, kind)
        else:
            selected = [self.get(summary['id'], kind) for summary in selected]
        if kind == 'memory':
            conflicts_by_id = self._memory_conflicts(selected)
            for item in selected:
                item['conflicts'] = conflicts_by_id[item['id']]
        return {'items': selected, 'total': total, 'page': page, 'page_size': page_size}

    def matches(self, fact: dict, query: str) -> bool:
        """Match all whitespace-separated terms across explicit fact fields only."""
        text = " ".join(str(value) for key, value in fact.items() if key not in {"sources", "conflicts", "history", "scope_owners"}).casefold()
        return all(term in text for term in query.casefold().split())

    def save(self, kind: str, value: dict, identity: str = "", source: dict | None = None, *, reconcile: bool = True, scope_owners: list[str] | None = None) -> dict:
        """Manual edits create independent evidence; model assertions remain pending."""
        validators = {"memory": MemoryInput, "entity": EntityInput, "relation": RelationInput}
        if kind not in validators:
            raise ValueError("记录类型无效")
        value = validators[kind].model_validate(value).model_dump()
        existing = self.get(identity, kind) if identity else None
        if kind == "entity":
            incoming_owners = sorted(set(scope_owners)) if scope_owners is not None else (
                existing['scope_owners'] if existing else self.scopes.source_owners(source) if source else []
            )
            if any(item["id"] != identity and item["name"].casefold() == value["name"].casefold() and item["entity_type"].casefold() == value["entity_type"].casefold() and self.scopes.owners(kind, item['id']) == incoming_owners for item in self.all(kind)):
                raise ValueError("同名同类型实体已存在，请使用合并功能")
        if kind == "relation":
            endpoints = [self.get(value[key], "entity") for key in ("subject_id", "object_id")]
            if value["subject_id"] == value["object_id"]:
                raise ValueError("关系两端需选择不同实体")
            if not source and self.db.execute("SELECT 1 FROM cognition_facts WHERE kind='relation' AND status='confirmed' AND id<>? AND json_extract(value,'$.subject_id')=? AND json_extract(value,'$.object_id')=? AND trim(json_extract(value,'$.predicate'))=?", (identity, value['subject_id'], value['object_id'], value['predicate'].strip())).fetchone():
                raise ValueError('已存在相同方向和名称的关系，请编辑已有关系')
            allowed = {"pending", "confirmed"} if existing and existing["status"] in {"pending", "rejected"} else {"confirmed"}
            if not source and any(item["status"] not in allowed for item in endpoints):
                raise ValueError("请先确认关系两端的实体")
        identity = identity or uuid4().hex
        status = "pending" if source or existing and existing["status"] in {"pending", "rejected"} else "confirmed"
        if kind == "memory" and not source and self.conflicts({**value, "id": identity}):
            status = "pending"
        with self.transaction():
            retention_sources = [item for item in existing['sources'] if item['kind'] == 'manual' and item['origin_id'].startswith('retention:')] if existing else []
            if existing:
                self.remove_record(identity)
            table = "cognition_candidates" if status == "pending" else "cognition_facts"
            self.db.execute(f"INSERT INTO {table} (id,kind,value,status,created_at,updated_at) VALUES (?,?,?,?,?,?)", (identity, kind, json.dumps(value, ensure_ascii=False), status, existing["created_at"] if existing else now(), now()))
            if kind == 'entity' and scope_owners is not None:
                self.scopes.write(kind, identity, incoming_owners, explicit=True)
            elif kind in {'entity', 'relation'} and not existing:
                self.scopes.write(kind, identity, self.scopes.source_owners(source) if source else [])
            evidence = source or {"kind": "manual", "origin_id": uuid4().hex, "title": "用户手动录入或修改", "text": json.dumps(value, ensure_ascii=False), "locator": identity}
            self.attach(identity, self.evidence(evidence))
            for retained in retention_sources:
                self.attach(identity, self.evidence({key: retained[key] for key in ('kind', 'origin_id', 'title', 'text', 'locator')}))
            if source is None:
                if existing:
                    self.protect(kind, existing, identity, "locked")
                self.protect(kind, value, identity, "locked")
                before = {key: existing[key] for key in value} if existing else {}
                after = value
                if kind == 'entity' and scope_owners is not None:
                    if existing:
                        before['scope_owners'] = existing['scope_owners']
                    after = {**value, 'scope_owners': incoming_owners}
                self.audit(identity, kind, "manual", before, after, evidence)
        if existing and existing.get('retained'):
            from app.modules.cognition.retention import GraphRetention
            GraphRetention(self).set(kind, identity, True, reconcile=False)
        if reconcile:
            self.reconcile()
        result = self.get(identity, kind)
        if kind == "memory":
            result["conflicts"] = self.conflicts(result)
        return result

    def mark_reviewed(self, identity: str) -> None:
        """Protect explicit human confirmations from periodic low-confidence retirement."""
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE name='cognition_quality'").fetchone(): return
        row = self.db.execute('SELECT value FROM cognition_quality WHERE id=?',(identity,)).fetchone()
        value = json.loads(row[0]) if row else {}
        value['human_reviewed'] = True
        self.db.execute('INSERT OR REPLACE INTO cognition_quality VALUES (?,?)',(identity,json.dumps(value,ensure_ascii=False)))

    def review(self, kind: str, identity: str, action: str) -> None:
        """Confirm exact evidence, explicitly replace conflicts or reject candidates."""
        self.reconcile()
        fact = self.get(identity, kind)
        conflicts = self.conflicts(fact) if kind == "memory" else []
        if action not in {"confirm", "replace", "keep", "reject"}:
            raise ValueError("审核操作无效")
        if conflicts and action == "confirm":
            raise ValueError("存在冲突，请明确选择替换旧值或保留并列事实")
        if kind == "memory" and action != "reject" and fact["expires_at"] and fact["expires_at"] <= now():
            raise ValueError("记忆已过期，请先修改有效期")
        if kind == "relation" and action != "reject":
            if any(self.get(fact[key], "entity")["status"] not in {"pending", "confirmed"} for key in ("subject_id", "object_id")):
                raise ValueError("关系端点已被拒绝，请先单独处理实体")
        with self.transaction():
            self.set_status(identity, "rejected" if action == "reject" else "confirmed")
            if action != 'reject': self.mark_reviewed(identity)
            if action == "reject":
                self.protect(kind, fact, identity, "rejected")
            elif action == "replace":
                self.protect(kind, fact, identity, "locked")
            if action == "replace":
                self.db.executemany("UPDATE cognition_facts SET status='superseded',updated_at=? WHERE id=?", [(now(), item["id"]) for item in conflicts])
            if kind == "memory" and action != "reject":
                for item in self.all("memory"):
                    if item["id"] != identity and self.active(item) and item.get('persona_id', '') == fact.get('persona_id', '') and all(item[key] == fact[key] for key in ("category", "key", "content", "expires_at")):
                        self.db.execute("INSERT OR IGNORE INTO cognition_evidence SELECT ?,source_id FROM cognition_evidence WHERE owner_id=?", (item["id"], identity))
                        self.remove_record(identity)
                        self.mark_reviewed(item['id'])
                        break
            if kind == "relation" and action != "reject":
                for key in ("subject_id", "object_id"):
                    self.set_status(fact[key], "confirmed")
                    self.mark_reviewed(fact[key])
        self.reconcile()

    def delete(self, kind: str, identity: str) -> None:
        """Forget an assertion and all derived facts lacking another source."""
        fact = self.get(identity, kind)
        with self.transaction():
            self.protect(kind, fact, identity, "deleted")
            if kind == "entity":
                for relation in self.all("relation"):
                    if identity in (relation["subject_id"], relation["object_id"]):
                        self.protect("relation", relation, relation["id"], "deleted")
                        self.db.execute("DELETE FROM cognition_changes WHERE record_id=?", (relation["id"],))
            self.db.execute("DELETE FROM cognition_changes WHERE record_id=?", (identity,))
            self.remove_record(identity)
        self.reconcile()

    def _merge_entities(self, identity: str, target: str) -> tuple[dict, dict]:
        """Validate the same merge eligibility for preview and commit."""
        if identity == target:
            raise ValueError("不能合并到自身")
        source, destination = self.get(identity, "entity"), self.get(target, "entity")
        if source["status"] not in {"pending", "confirmed"} or destination["status"] != "confirmed":
            raise ValueError("只能将待确认或已确认实体合并到已确认实体")
        return source, destination

    def _merge_edges(self, identities: set[str], target: str) -> list[tuple[dict, dict | None, str]]:
        """Project affected edges and identify loops and exact duplicates within their scope."""
        keys = ("subject_id", "predicate", "object_id", "note", "valid_from", "valid_until")
        edges = self.all("relation")
        seen = {}
        changes = []
        for edge in sorted(edges, key=lambda item: bool(identities.intersection((item["subject_id"], item["object_id"])))):
            affected = bool(identities.intersection((edge["subject_id"], edge["object_id"])))
            fields = {key: target if key in {"subject_id", "object_id"} and edge[key] in identities else edge[key] for key in keys}
            if affected and fields["subject_id"] == fields["object_id"]:
                changes.append((edge, None, ""))
                continue
            owners = self.scopes.owners("relation", edge["id"])
            signature = (edge["status"], json.dumps(owners, sort_keys=True), *(fields[key] for key in keys))
            if affected:
                changes.append((edge, fields, seen.get(signature, "")))
            seen.setdefault(signature, edge["id"])
        return changes

    def merge_preview(self, identity: str, target: str, additional: tuple[str, ...] = ()) -> dict:
        """Describe the combined impact after projecting all selected endpoints."""
        identities = list(dict.fromkeys((identity, *additional)))
        pairs = [self._merge_entities(item, target) for item in identities]
        owners = self.scopes.owners("entity", target)
        sources = [
            {"id": source["id"], "name": source["name"], "type": source["entity_type"],
             "owners": self.scopes.owners("entity", source["id"])}
            for source, _ in pairs
        ]
        destination = pairs[0][1]
        edges = self._merge_edges(set(identities), target)
        return {"source_type": sources[0]["type"], "target_type": destination["entity_type"],
                "target_owners": owners, "sources": sources,
                "scope_mismatch": any(source["owners"] != owners for source in sources),
                "relations": len(edges), "self_loops": sum(fields is None for _, fields, _ in edges),
                "duplicates": sum(bool(previous) for _, _, previous in edges)}

    def merge(self, identity: str, target: str, additional: tuple[str, ...] = (), align_scope: bool = False) -> None:
        """Commit all aliases, provenance and relationship changes in one savepoint."""
        identities = list(dict.fromkeys((identity, *additional)))
        with self.transaction():
            pairs = [self._merge_entities(item, target) for item in identities]
            destination = pairs[0][1]
            owners = self.scopes.owners("entity", target)
            if owners is None:
                raise ValueError("请先补齐目标实体归属")
            for item in identities:
                if self.scopes.owners("entity", item) != owners:
                    if not align_scope:
                        raise ValueError("实体检索归属不同，请勾选统一为目标归属后再合并")
                    self.scopes.write("entity", item, owners, explicit=True)
            edges = self._merge_edges(set(identities), target)
            value = {key: destination[key] for key in ("name", "entity_type", "aliases")}
            aliases = [alias for source, _ in pairs for alias in (source["name"], *source["aliases"])]
            value["aliases"] = list(dict.fromkeys([*value["aliases"], *aliases]))[:30]
            self.db.execute("UPDATE cognition_facts SET value=?,updated_at=? WHERE id=?", (json.dumps(value, ensure_ascii=False), now(), target))
            assertion = {"kind": "manual", "origin_id": uuid4().hex, "title": "用户确认实体合并", "text": json.dumps(value, ensure_ascii=False), "locator": target}
            for source, _ in pairs:
                item = source["id"]
                self.db.execute("INSERT OR IGNORE INTO cognition_evidence SELECT ?,source_id FROM cognition_all_evidence WHERE owner_id=?", (target, item))
                self.db.execute("UPDATE cognition_sources SET origin_id=? WHERE kind='manual' AND origin_id=?", ('retention:' + target, 'retention:' + item))
                self.protect("entity", source, target, "locked")
                self.audit(target, "entity", "manual", {key: source[key] for key in value}, value, assertion)
            self.protect("entity", value, target, "locked")
            self.db.execute("INSERT OR IGNORE INTO cognition_evidence VALUES (?,?)", (target, self.evidence(assertion)))
            for edge, fields, previous in edges:
                if fields is not None and not previous:
                    self.audit(edge["id"], "relation", "manual", {key: edge[key] for key in fields}, fields, assertion)
                if fields is None:
                    self.remove_record(edge["id"])
                elif previous:
                    self.db.execute("UPDATE cognition_sources SET origin_id=? WHERE kind='manual' AND origin_id=?", ('retention:' + previous, 'retention:' + edge['id']))
                    for row in self.db.execute("SELECT source_id FROM cognition_all_evidence WHERE owner_id=?", (edge["id"],)).fetchall():
                        self.attach(previous, row[0])
                    self.remove_record(edge["id"])
                else:
                    self.db.execute(f"UPDATE {self.record_table(edge['id'])} SET value=?,updated_at=? WHERE id=?", (json.dumps(fields, ensure_ascii=False), now(), edge["id"]))
            for item in identities:
                self.remove_record(item)
        self.reconcile()

    def graph(self, query: str = "", depth: int = 1, target: str = "", *, full: bool = False, persona_id: str | None = None) -> dict:
        """Render full valid graphs for the UI; keep agent neighborhoods bounded by default."""
        self.reconcile()
        nodes = {item["id"]: item for item in self.all("entity") if self.active(item) and (persona_id is None or self.scopes.visible('entity', item['id'], persona_id))}
        edges = [item for item in self.all("relation") if self.active(item) and item["subject_id"] in nodes and item["object_id"] in nodes and (persona_id is None or self.scopes.visible('relation', item['id'], persona_id))]
        if full and not query.strip() and not target:
            return {'entities': list(nodes.values()), 'relations': edges, 'truncated': False}
        seeds = {key for key, item in nodes.items() if self.matches(item, query)}
        if not seeds:
            seeds.update(edge[key] for edge in edges if self.matches(edge, query) for key in ("subject_id", "object_id"))
        visited, selected = set(seeds), []
        frontier = [(key, []) for key in seeds]
        goals = {key for key, item in nodes.items() if target and self.matches(item, target)}
        found = None
        for _ in range(max(1, min(depth, 3))):
            following = []
            for node, path in frontier:
                for edge in edges:
                    if node not in {edge["subject_id"], edge["object_id"]}:
                        continue
                    other = edge["object_id"] if node == edge["subject_id"] else edge["subject_id"]
                    if edge not in selected:
                        selected.append(edge)
                    if other in goals:
                        found = [*path, edge]
                        break
                    if other not in visited:
                        visited.add(other)
                        following.append((other, [*path, edge]))
                if found is not None:
                    break
            if found is not None:
                break
            frontier = following
        if target:
            selected = found or []
            visited = {item[key] for item in selected for key in ("subject_id", "object_id")}
        chosen = [item for key, item in nodes.items() if key in visited]
        if not full:
            chosen = chosen[:100]
        allowed = {item["id"] for item in chosen}
        shown = [item for item in selected if item["subject_id"] in allowed and item["object_id"] in allowed]
        if not full:
            shown = shown[:200]
        return {"entities": chosen, "relations": shown, "truncated": not full and (len(visited) > 100 or len(selected) > 200)}

    def canvas_graph(self, query: str = '') -> dict:
        """Return a complete lightweight UI projection after source invalidation is reconciled."""
        self.reconcile(notify_unchanged=False)
        return canvas_graph(self.db, now(), query)
