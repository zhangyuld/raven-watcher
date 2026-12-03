"""Bulk graph reads and source validation without hydrating per-record provenance."""
import json
import sqlite3


def invalid_sources(db: sqlite3.Connection, stamp: str) -> list[sqlite3.Row]:
    """Compare live source text in indexed joins, including expired memory authority."""
    result = list(db.execute("""SELECT s.id,s.kind,s.origin_id FROM cognition_sources s
        LEFT JOIN messages m ON m.id=s.origin_id AND m.role='user'
        WHERE s.kind='message' AND (m.id IS NULL OR trim(m.content)='' OR m.content!=s.text)"""))
    result += list(db.execute("""SELECT s.id,s.kind,s.origin_id FROM cognition_sources s
        LEFT JOIN cognition_facts f ON f.id=s.origin_id AND f.kind='memory' AND f.status='confirmed'
        WHERE s.kind='memory' AND (f.id IS NULL OR trim(json_extract(f.value,'$.content'))=''
        OR json_extract(f.value,'$.content')!=s.text OR
        (coalesce(json_extract(f.value,'$.expires_at'),'')!='' AND json_extract(f.value,'$.expires_at')<=?))""", (stamp,)))
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('knowledge_chunks','knowledge_documents')")}
    if len(tables) == 2:
        result += list(db.execute("""SELECT s.id,s.kind,s.origin_id FROM cognition_sources s
            LEFT JOIN knowledge_chunks c ON c.id=s.origin_id
            LEFT JOIN knowledge_documents d ON d.id=c.document_id AND d.active_version=c.version_id AND d.source_missing=0
            WHERE s.kind='document' AND (d.id IS NULL OR trim(c.text)='' OR c.text!=s.text)"""))
    else:
        result += list(db.execute("SELECT id,kind,origin_id FROM cognition_sources WHERE kind='document'"))
    result += list(db.execute("SELECT id,kind,origin_id FROM cognition_sources WHERE kind NOT IN ('manual','archive','message','document','memory')"))
    return result


def canvas_graph(db: sqlite3.Connection, stamp: str, query: str) -> dict:
    """Load every valid node and edge in two SQL statements; details remain on demand."""
    nodes = {}
    for row in db.execute("""SELECT f.id,f.value,s.owners FROM cognition_facts f
        LEFT JOIN recall_scopes s ON s.kind=f.kind AND s.identity=f.id
        WHERE f.kind='entity' AND f.status='confirmed' ORDER BY f.created_at DESC,f.rowid DESC"""):
        value = json.loads(row['value'])
        nodes[row['id']] = {'id': row['id'], 'name': value['name'], 'entity_type': value['entity_type'], 'aliases': value.get('aliases', []), 'scope_owners': json.loads(row['owners']) if row['owners'] is not None else None}
    edges = []
    for row in db.execute("""SELECT id,value FROM cognition_facts WHERE kind='relation' AND status='confirmed'
        AND (coalesce(json_extract(value,'$.valid_from'),'')='' OR json_extract(value,'$.valid_from')<=?)
        AND (coalesce(json_extract(value,'$.valid_until'),'')='' OR json_extract(value,'$.valid_until')>?)
        ORDER BY created_at DESC,rowid DESC""", (stamp, stamp)):
        value = json.loads(row['value']); subject, target = nodes.get(value['subject_id']), nodes.get(value['object_id'])
        if subject and target:
            edges.append({'id': row['id'], 'subject_id': subject['id'], 'object_id': target['id'], 'subject': subject['name'], 'object': target['name'], 'predicate': value['predicate'], 'note': value.get('note', '')})
    terms = query.casefold().split()
    if terms:
        def matches(value: dict) -> bool:
            """Preserve the existing all-keyword neighborhood filter without extra queries."""
            text = ' '.join(str(item) for key, item in value.items() if key != 'scope_owners').casefold()
            return all(term in text for term in terms)
        seeds = {identity for identity, value in nodes.items() if matches(value)}
        if not seeds:
            seeds = {edge[key] for edge in edges if matches(edge) for key in ('subject_id', 'object_id')}
        edges = [edge for edge in edges if edge['subject_id'] in seeds or edge['object_id'] in seeds]
        selected = seeds | {edge[key] for edge in edges for key in ('subject_id', 'object_id')}
        nodes = {identity: value for identity, value in nodes.items() if identity in selected}
    return {'entities': list(nodes.values()), 'relations': edges, 'truncated': False}
