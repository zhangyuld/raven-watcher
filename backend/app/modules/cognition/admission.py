"""Source-validated automatic admission with durable human correction guards."""

import json
from app.infrastructure.storage import now
from app.modules.cognition.contracts import Candidates
from app.modules.cognition.guards import normalized
from app.modules.cognition.repository import CognitionRepository


class Admission:
    """Merge explicit facts conservatively while retaining their original evidence."""

    def __init__(self, repo: CognitionRepository, source: dict) -> None:
        """Bind a single validated extraction batch and its immutable source."""
        self.repo, self.source = repo, source
        self.results: list[dict] = []

    def result(self, kind: str, value: dict, action: str, identity: str = "", reason: str = "") -> str:
        """Record actual maintenance outcomes independently from the model's proposals."""
        self.results.append({"kind": kind, **value, "action": action, "record_id": identity, "reason": reason})
        return identity

    def maintain(self, kind: str, value: dict, existing: dict | None = None) -> tuple[str, str]:
        """Confirm or update without removing earlier supporting sources."""
        if existing:
            before = {key: existing[key] for key in value}
            changed = before != value or existing["status"] == "pending"
            identity = existing["id"]
            if changed:
                self.repo.db.execute(f"UPDATE {self.repo.record_table(identity)} SET value=?,updated_at=? WHERE id=?", (json.dumps(value, ensure_ascii=False), now(), identity))
                self.repo.set_status(identity, "confirmed")
                self.repo.audit(identity, kind, "updated", before, value, self.source)
            self.repo.attach(identity, self.repo.evidence(self.source))
            return identity, "updated" if changed else "reused"
        fact = self.repo.save(kind, value, source=self.source)
        self.repo.set_status(fact["id"], "confirmed")
        self.repo.audit(fact["id"], kind, "added", {}, value, self.source)
        return fact["id"], "added"

    def protected(self, kind: str, value: dict, snapshot: dict) -> tuple[bool, str]:
        """Resolve human corrections by identity and never recreate removed assertions."""
        guard = self.repo.guard(kind, value)
        if not guard:
            return False, ""
        target = self.repo.find(guard["target_id"])
        if kind in {'entity', 'relation'} and not self.repo.scopes.same_source(kind, guard['target_id'], self.source):
            return False, ''
        if guard["action"] != "locked" or not target or target["status"] != "confirmed":
            self.result(kind, snapshot, "blocked", reason="已人工删除、拒绝或待审核，跳过自动写入")
            return True, ""
        # Only identical facts add evidence; a conflicting source cannot support a human correction.
        if all(target.get(key) == entry for key, entry in value.items()):
            self.repo.attach(target["id"], self.repo.evidence(self.source))
        self.result(kind, snapshot, "protected", target["id"], "沿用人工维护的记录")
        return True, target["id"]

    def publish(self, mode: str, candidates: Candidates) -> tuple[list[dict], dict]:
        """Publish a fully validated batch; callers own the encompassing transaction."""
        if mode == "memory":
            for item in candidates.memories:
                value = item.model_dump(exclude={"quote"})
                snapshot = item.model_dump()
                if value["expires_at"] and value["expires_at"] <= now():
                    self.result("memory", snapshot, "skipped", reason="记忆已过期")
                    continue
                handled, _ = self.protected("memory", value, snapshot)
                if handled:
                    continue
                existing = next((fact for fact in self.repo.all("memory") if fact["status"] in {"confirmed", "pending"} and fact.get('persona_id', '') == value.get('persona_id', '') and all(normalized(fact[key]) == normalized(value[key]) for key in ("category", "key", "content"))), None)
                identity, action = self.maintain("memory", value, existing)
                self.result("memory", snapshot, action, identity, "存在并列冲突，请事后审核" if self.repo.conflicts(self.repo.get(identity, "memory")) else "")
        else:
            endpoints: dict[str, str] = {}
            for item in candidates.entities:
                value, snapshot = item.model_dump(exclude={"quote"}), item.model_dump()
                # Canonical names win; alias matches must be unique and type-compatible.
                eligible = [fact for fact in self.repo.all("entity") if fact["status"] in {"confirmed", "pending"} and normalized(fact["entity_type"]) == normalized(item.entity_type) and self.repo.scopes.same_source('entity', fact['id'], self.source)]
                exact = [fact for fact in eligible if normalized(fact["name"]) == normalized(item.name)]
                matches = exact or [fact for fact in eligible if normalized(item.name) in {normalized(alias) for alias in fact["aliases"]}]
                if len(matches) > 1:
                    self.result("entity", snapshot, "skipped", reason="别名对应多个实体，需人工处理")
                    endpoints[item.name] = ""
                    continue
                handled, identity = self.protected("entity", value, snapshot)
                if handled:
                    endpoints[item.name] = identity
                    continue
                existing = matches[0] if matches else None
                if existing:
                    value = {"name": existing["name"], "entity_type": existing["entity_type"], "aliases": list(dict.fromkeys([*existing["aliases"], *item.aliases, *([item.name] if item.name != existing["name"] else [])]))[:30]}
                    handled, identity = self.protected("entity", value, snapshot)
                    if handled:
                        endpoints[item.name] = identity
                        continue
                identity, action = self.maintain("entity", value, existing)
                endpoints[item.name] = identity
                self.result("entity", snapshot, action, identity)
            for item in candidates.relations:
                subject, target = endpoints[item.subject], endpoints[item.object]
                snapshot = item.model_dump()
                if not subject or not target or subject == target:
                    self.result("relation", snapshot, "skipped", reason="端点不可用或合并后为同一实体")
                    continue
                value = {"subject_id": subject, "predicate": item.predicate, "object_id": target, "note": item.quote, "valid_from": "", "valid_until": ""}
                handled, _ = self.protected("relation", value, snapshot)
                if handled:
                    continue
                existing = next((fact for fact in self.repo.all("relation") if fact["status"] in {"confirmed", "pending"} and self.repo.scopes.same_source('relation', fact['id'], self.source) and all(normalized(fact[key]) == normalized(value[key]) for key in ("subject_id", "predicate", "object_id"))), None)
                if existing:
                    value = {key: existing[key] for key in value}
                identity, action = self.maintain("relation", value, existing)
                self.result("relation", snapshot, action, identity)
        summary = {action: sum(item["action"] == action for item in self.results) for action in ("added", "updated", "reused", "protected", "blocked", "skipped")}
        return self.results, summary
