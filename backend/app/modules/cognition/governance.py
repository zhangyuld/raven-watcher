"""Evidence-based ranking and reversible local maintenance, without extra model requests."""
from __future__ import annotations
import asyncio
import json
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import TYPE_CHECKING
from app.infrastructure.storage import now
from app.modules.providers.diagnostics import record_failure
if TYPE_CHECKING:
    from app.modules.cognition.service import CognitionService
from app.modules.cognition.guards import normalized


def assessment(kind: str, value: dict) -> dict:
    """Score explicitness and usefulness; evidence support is not a guarantee of objective truth."""
    quote = value.get('quote', '')
    speculative = any(word in quote for word in ('假如', '假设', '可能', '也许', '不确定', '听说', '如果', '？', '?'))
    confidence = .4 if speculative else .9
    if kind == 'memory':
        content = re.sub(r'用户|本人|自己|我|[\W_]', '', normalized(value['content']))
        evidence = re.sub(r'用户|本人|自己|我|[\W_]', '', normalized(quote))
        if not content or content not in evidence: confidence = min(confidence, .7)
        if any(word in evidence and word not in content for word in ('不','没','未','拒绝','否认')): confidence = min(confidence, .55)
    if kind == 'entity' and not any(normalized(name) in normalized(quote) for name in [value['name'], *value.get('aliases', [])]): confidence = min(confidence, .55)
    if kind == 'entity' and normalized(value['name']) in {'我','你','我们','他们','它','那个','某人'}: confidence = min(confidence, .55)
    if kind == 'relation' and not all(normalized(value[key]) in normalized(quote) for key in ('subject', 'object')): confidence = min(confidence, .55)
    if kind == 'relation' and normalized(value['predicate']) not in normalized(quote): confidence = min(confidence, .7)
    if kind == 'relation' and any(word in quote and word not in value['predicate'] for word in ('不','没','未','拒绝','否认')): confidence = min(confidence, .55)
    importance = 90 if any(word in quote for word in ('重要', '记住', '长期', '目标', '一直', '不要忘')) else 65
    if importance != 90 and any(word in quote for word in ('你好', '在吗', '哈哈', '刚吃完', '临时', '今天有点累', '今天下午', '明天上午')): importance = 25
    freshness = 100 if not value.get('expires_at') or value['expires_at'] > now() else 0
    return {'importance': importance, 'factuality': round(confidence * 100), 'freshness': freshness, 'confidence': confidence, 'score': round(importance * .4 + confidence * 100 * .4 + freshness * .2), 'method': 'local_evidence_heuristic_v1', 'reason': '存在假设/疑问/不确定表达' if speculative else '具备逐字来源；评分仅反映证据支持度'}


class Governance:
    """Own metadata, archive/restore history and bounded periodic maintenance."""

    def __init__(self, service: CognitionService) -> None:
        """Add independent metadata without rewriting fact payloads or existing records."""
        self.service, self.repo, self.db = service, service.repo, service.db
        self.task = None
        self.lock = asyncio.Lock()
        self.db.executescript('''CREATE TABLE IF NOT EXISTS cognition_quality(id TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS cognition_archive(id TEXT PRIMARY KEY,kind TEXT NOT NULL,previous_status TEXT NOT NULL,reason TEXT NOT NULL,created_at TEXT NOT NULL,restored_at TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS cognition_maintenance(id INTEGER PRIMARY KEY AUTOINCREMENT,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS cognition_merge_links(source_id TEXT NOT NULL,relation_id TEXT NOT NULL,before_value TEXT NOT NULL,after_value TEXT NOT NULL,previous_status TEXT NOT NULL,PRIMARY KEY(source_id,relation_id));
            CREATE TABLE IF NOT EXISTS cognition_merge_targets(source_id TEXT PRIMARY KEY,target_id TEXT NOT NULL,before_value TEXT NOT NULL,after_value TEXT NOT NULL);''')
        if self.db.execute('PRAGMA user_version').fetchone()[0] < 20: self.db.execute('PRAGMA user_version=20')

    def read(self, identity: str) -> dict:
        """Return optional scoring metadata independently of fact content."""
        row = self.db.execute('SELECT value FROM cognition_quality WHERE id=?', (identity,)).fetchone()
        return json.loads(row[0]) if row else {}

    def store(self, identity: str, quality: dict) -> None:
        """Preserve user importance overrides when new evidence arrives."""
        old = self.read(identity)
        if 'pinned' not in quality and 'pinned' in old: quality = {**quality, 'pinned': old['pinned']}
        if old.get('human_reviewed'): quality = {**quality,'human_reviewed': True}
        self.db.execute('INSERT OR REPLACE INTO cognition_quality VALUES (?,?)', (identity, json.dumps(quality, ensure_ascii=False)))

    def protected(self, fact: dict) -> bool:
        """Manual edits, restored items and importance pins take precedence over automatic cleanup."""
        return bool(self.read(fact['id']).get('pinned') or self.read(fact['id']).get('human_reviewed') or self.repo.guard(fact['kind'], fact) or any(source['kind'] == 'manual' for source in fact['sources']))

    def archive(self, fact: dict, reason: str) -> None:
        """Retain source-backed content and prior status while excluding it from recall."""
        self.db.execute('INSERT OR REPLACE INTO cognition_archive VALUES (?,?,?,?,?,?)', (fact['id'], fact['kind'], fact['status'], reason, now(), ''))
        self.repo.set_status(fact['id'], 'superseded')

    def restore(self, identity: str) -> None:
        """Restore only live records, protecting them from the next maintenance cycle."""
        self.repo.reconcile()
        row = self.db.execute("SELECT * FROM cognition_archive WHERE id=? AND restored_at=''", (identity,)).fetchone()
        fact = self.repo.find(identity)
        if not row or not fact: raise ValueError('归档记录已删除或已恢复')
        if fact['status'] != 'superseded': raise ValueError('记录已被修改，请手动维护，不覆盖当前状态')
        with self.repo.transaction():
            self.repo.set_status(identity, row['previous_status'])
            self.store(identity, {**self.read(identity), 'pinned': True})
            target = self.db.execute('SELECT * FROM cognition_merge_targets WHERE source_id=?',(identity,)).fetchone()
            if target:
                current_target = self.repo.find(target['target_id'])
                if current_target and not self.protected(current_target):
                    current_value = self.db.execute('SELECT value FROM cognition_records WHERE id=?',(target['target_id'],)).fetchone()[0]
                    if json.loads(current_value) == json.loads(target['after_value']):
                        self.db.execute(f'UPDATE {self.repo.record_table(target["target_id"])} SET value=?,updated_at=? WHERE id=?',(target['before_value'],now(),target['target_id']))
            for link in self.db.execute('SELECT * FROM cognition_merge_links WHERE source_id=?',(identity,)).fetchall():
                edge = self.repo.find(link['relation_id'])
                if not edge or self.protected(edge): continue
                current = self.db.execute('SELECT value FROM cognition_records WHERE id=?',(edge['id'],)).fetchone()[0]
                if json.loads(current) != json.loads(link['after_value']): continue
                self.db.execute(f'UPDATE {self.repo.record_table(edge["id"])} SET value=?,status=?,updated_at=? WHERE id=?',(link['before_value'],link['previous_status'],now(),edge['id']))
            self.db.execute('UPDATE cognition_archive SET restored_at=? WHERE id=?', (now(), identity))

    def merge_entity(self, source: dict, target: dict) -> None:
        """Redirect untouched edges while retaining the source and reversal snapshots."""
        before = self.db.execute('SELECT value FROM cognition_records WHERE id=?',(target['id'],)).fetchone()[0]
        after = json.loads(before)
        after['aliases'] = list(dict.fromkeys([*after.get('aliases',[]), *source.get('aliases',[]), *([source['name']] if source['name'] != target['name'] else [])]))[:30]
        encoded_target = json.dumps(after,ensure_ascii=False)
        self.db.execute('INSERT OR REPLACE INTO cognition_merge_targets VALUES (?,?,?,?)',(source['id'],target['id'],before,encoded_target))
        self.db.execute(f'UPDATE {self.repo.record_table(target["id"])} SET value=?,updated_at=? WHERE id=?',(encoded_target,now(),target['id']))
        if source['sources']: self.repo.audit(target['id'],'entity','updated',json.loads(before),after,source['sources'][0])
        for edge in self.repo.all('relation'):
            if source['id'] not in (edge['subject_id'],edge['object_id']) or self.protected(edge): continue
            before = self.db.execute('SELECT value FROM cognition_records WHERE id=?',(edge['id'],)).fetchone()[0]
            after = json.loads(before)
            for key in ('subject_id','object_id'):
                if after[key] == source['id']: after[key] = target['id']
            encoded = json.dumps(after,ensure_ascii=False)
            self.db.execute('INSERT OR REPLACE INTO cognition_merge_links VALUES (?,?,?,?,?)',(source['id'],edge['id'],before,encoded,edge['status']))
            self.db.execute(f'UPDATE {self.repo.record_table(edge["id"])} SET value=?,updated_at=? WHERE id=?',(encoded,now(),edge['id']))
            if after['subject_id'] == after['object_id']: self.archive(edge,'合并后为自身关系')
        for evidence in source['sources']: self.repo.attach(target['id'],evidence['id'])
        self.archive(source,'同名同类型实体已合并到 '+target['id'])

    def overview(self) -> dict:
        """Expose bounded maintenance history, restorable archive and local merge suggestions."""
        archives = []
        for row in self.db.execute("SELECT * FROM cognition_archive WHERE restored_at='' ORDER BY created_at DESC LIMIT 100"):
            fact = self.repo.find(row['id'])
            if fact: archives.append({**dict(row), 'label': fact.get('key',fact.get('name',fact.get('predicate','记录')))})
        return {'archives': archives, 'history': [json.loads(row[0]) for row in self.db.execute('SELECT value FROM cognition_maintenance ORDER BY id DESC LIMIT 10')], 'settings': self.service.storage.document('cognition_maintenance_settings', {'enabled': True, 'interval_hours': 24}), 'token_usage': 0}

    async def maintain(self, force: bool = False) -> dict:
        """Serialize periodic and manual maintenance runs without repeating a due interval."""
        async with self.lock:
            return await self._maintain(force)

    async def _maintain(self, force: bool = False) -> dict:
        """Compress exact duplicates, archive stale low-value facts and suggest ambiguous merges."""
        settings = self.service.storage.document('cognition_maintenance_settings', {'enabled': True, 'interval_hours': 24})
        last = self.service.storage.document('cognition_maintenance_last', {})
        if not force and (not settings['enabled'] or last.get('at') and (datetime.now(timezone.utc) - datetime.fromisoformat(last['at'])).total_seconds() < settings['interval_hours'] * 3600): return {}
        result = {'created_at': now(), 'archived': 0, 'merged': 0, 'compressed': 0, 'suggestions': [], 'model_calls': 0}
        for kind in ('memory', 'entity', 'relation'):
            seen = {}
            facts = self.repo.all(kind)
            for index, fact in enumerate(facts):
                if index % 30 == 0: await asyncio.sleep(0)
                if fact['status'] not in ('confirmed', 'pending', 'expired') or self.protected(fact): continue
                if kind == 'entity' and any(fact['id'] in (edge['subject_id'],edge['object_id']) and self.protected(edge) for edge in self.repo.all('relation')): continue
                quality = self.read(fact['id'])
                expired = bool(fact.get('expires_at') and fact['expires_at'] <= now() or fact.get('valid_until') and fact['valid_until'] <= now())
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(fact['updated_at'])).days
                if quality:
                    quality['freshness'] = 0 if expired else max(10, 100 - age // 7)
                    quality['score'] = round(quality.get('importance',65) * .4 + quality.get('factuality',90) * .4 + quality['freshness'] * .2)
                    with self.db: self.store(fact['id'], quality)
                if expired or quality and (quality.get('confidence',.9) < .75 and age >= 30 or quality['score'] < 55 and age >= 90):
                    with self.repo.transaction(): self.archive(fact, '已过期' if expired else '长期低评分/低置信度')
                    result['archived'] += 1
                    continue
                fields = ('persona_id', 'category', 'key', 'content') if kind == 'memory' else ('name', 'entity_type') if kind == 'entity' else ('subject_id', 'predicate', 'object_id')
                signature = tuple(normalized(fact.get(key, '')) for key in fields)
                if kind in {'entity', 'relation'}:
                    owners = self.repo.scopes.owners(kind, fact['id'])
                    signature += (json.dumps(owners, sort_keys=True),)
                target = seen.get(signature)
                if target:
                    with self.repo.transaction():
                        if kind == 'entity':
                            if fact['status'] != 'confirmed' or target['status'] != 'confirmed': continue
                            self.merge_entity(fact, target)
                        else:
                            for source in fact['sources']: self.repo.attach(target['id'], source['id'])
                            self.archive(fact, '同义规范化重复内容已合并到 ' + target['id'])
                    result['merged'] += 1
                else:
                    seen[signature] = fact
                    if kind == 'memory':
                        content = ' '.join(fact['content'].split())
                        if '```' in fact['content']: content = fact['content']
                        else:
                            sentences = [part.strip() for part in re.findall(r'[^。！？\n]+[。！？]?', fact['content']) if part.strip()]
                            if len(set(sentences)) != len(sentences): content = ' '.join(dict.fromkeys(sentences))
                        if content != fact['content']:
                            with self.repo.transaction():
                                row = self.db.execute('SELECT value FROM cognition_records WHERE id=?', (fact['id'],)).fetchone()
                                value = json.loads(row[0]); value['content'] = content
                                self.db.execute(f'UPDATE {self.repo.record_table(fact["id"])} SET value=? WHERE id=?', (json.dumps(value, ensure_ascii=False), fact['id']))
                                self.repo.audit(fact['id'], kind, 'updated', {'content': fact['content']}, {'content': content}, {'kind': 'memory', 'origin_id': fact['id']})
                            result['compressed'] += 1
            # Similarity never establishes identity: ambiguous semantic merges remain suggestions.
            for index, fact in enumerate(list(seen.values())[:200]):
                if len(result['suggestions']) >= 30: break
                for other in list(seen.values())[index + 1:index + 31]:
                    field = 'content' if kind == 'memory' else 'name' if kind == 'entity' else 'predicate'
                    if kind == 'memory' and (fact.get('persona_id',''), fact['category'], fact['key']) != (other.get('persona_id',''), other['category'], other['key']): continue
                    if kind == 'entity' and fact['entity_type'] != other['entity_type']: continue
                    if kind in {'entity', 'relation'} and self.repo.scopes.owners(kind, fact['id']) != self.repo.scopes.owners(kind, other['id']): continue
                    if kind == 'relation': continue
                    if SequenceMatcher(None, normalized(fact[field]), normalized(other[field])).ratio() >= .85:
                        result['suggestions'].append({'kind': kind, 'source': fact['id'], 'target': other['id'], 'label': fact[field][:100] + ' / ' + other[field][:100]})
        with self.db:
            self.db.execute('INSERT INTO cognition_maintenance(value) VALUES (?)', (json.dumps(result, ensure_ascii=False),))
            self.db.execute('DELETE FROM cognition_maintenance WHERE id NOT IN (SELECT id FROM cognition_maintenance ORDER BY id DESC LIMIT 30)')
            self.service.storage.save_document('cognition_maintenance_last', {'at': now()})
        if self.service.memory: self.service.memory.sync()
        return result

    async def loop(self) -> None:
        """Coalesce missed intervals while the desktop is running; no network/model budget is spent."""
        while True:
            await asyncio.sleep(60)
            try: await self.maintain()
            except Exception as error: record_failure(self.service.storage.directory, 'cognition-maintenance', error)
