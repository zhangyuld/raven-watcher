r"""长期记忆图谱维护：合并实体、整理关系、确认高置信度记录。

在项目根目录用 PowerShell 分步运行。

1. 设置当前账号库和本次报告路径。
   $db = "$env:APPDATA\Raven-Watcher\Raven-Watcher-Host\raven-watcher.sqlite3"
   $report = ".\graph-preview-$(Get-Date -Format yyyyMMdd-HHmmss).json"

2. 生成只读预览。actions 是拟执行项，review 是人工复核项。
   .\.venv\Scripts\python.exe packaging\maintain-raven-graph.py preview --db $db --out $report
   (Get-Content -Raw -Encoding utf8 $report | ConvertFrom-Json).actions | Format-List

3. 核对后应用同一份报告。有变更时先在数据库旁生成备份并打印路径。
   .\.venv\Scripts\python.exe packaging\maintain-raven-graph.py apply --db $db --plan $report

如提示计划已变化，请从第 1 步重新预览并审核。执行后也可用新报告复查。
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import hashlib
from itertools import combinations
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import NamedTemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.infrastructure.storage import now
from app.modules.cognition.governance import Governance, assessment
from app.modules.cognition.graph_read import invalid_sources
from app.modules.cognition.guards import normalized
from app.modules.cognition.repository import CognitionRepository



class GraphRepository(CognitionRepository):
    """Bind existing tables without running startup migrations or recovery."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db


class GraphGovernance(Governance):
    """Use existing governance records without initializing the application."""

    def __init__(self, repo: GraphRepository) -> None:
        self.repo, self.db = repo, repo.db


def source_support(fact: dict, originals: list[dict]) -> str:
    """Require a short affirmative statement, in subject-predicate-object order for edges."""
    names = [fact["name"], *fact["aliases"]] if fact["kind"] == "entity" else []
    supported_by = ""
    for source in originals:
        for clause in re.findall(r"[^。！？!?\n；;]+[！？!?]?", source["text"]):
            clause = normalized(clause)
            if fact["kind"] == "relation" and all(normalized(fact[k]) in clause for k in ("subject", "predicate", "object")) and re.search(r"不|没|未|否认|假设|可能|如果|也许|是否|听说|[？?]", clause):
                return ""
            if not clause or len(clause) > 180 or re.search(r"不|没|未|否认|假设|可能|如果|也许|是否|听说|[？?]", clause):
                continue
            if assessment(fact["kind"], {**fact, "quote": clause})["confidence"] < .9:
                continue
            if names:
                if any(normalized(name) in clause for name in names if name.strip()):
                    supported_by = source["id"]
            elif "".join(normalized(fact[key]) for key in ("subject", "predicate", "object")) in clause.replace(" ", ""):
                supported_by = source["id"]
    return supported_by


def plan(db: sqlite3.Connection, database: Path, threshold: float) -> dict:
    """Project confirmations, unambiguous pairs and exact duplicate edges in dependency order."""
    repo = GraphRepository(db)
    governance = GraphGovernance(repo)
    invalid = {row["id"] for row in invalid_sources(db, now())}
    records = sorted(repo.all("entity") + repo.all("relation"), key=lambda f: f["id"])
    scopes = {r["identity"]: r["owners"] for r in db.execute(
        "SELECT identity,owners FROM recall_scopes WHERE kind IN ('entity','relation')")}
    protected = {f["id"] for f in records if governance.protected(f)}
    fingerprint = hashlib.sha256(json.dumps([records, scopes, sorted(invalid), sorted(protected)],
        ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    actions, review = [], []
    counts = Counter((f["kind"], f["status"]) for f in records)
    live = [f for f in records if f["status"] in {"confirmed", "pending"}]
    entities = [f for f in live if f["kind"] == "entity"]
    edges = [f for f in live if f["kind"] == "relation"]
    confirmed = {f["id"] for f in live if f["status"] == "confirmed"}
    evidence = {f["id"]: [s for s in f["sources"] if s["kind"] in {"message", "document", "memory"}
                            and s["id"] not in invalid] for f in live}

    for fact in entities + edges:
        fid = fact["id"]
        if fid in confirmed:
            continue
        label = fact.get("name") or " ".join(fact[k] for k in ("subject", "predicate", "object"))
        score = fact.get("quality", {}).get("confidence")
        reason = ""
        if fid in protected or scopes.get(fid) is None:
            reason = "受保护或归属未知"
        elif score is None or score < threshold:
            reason = "缺少评分或低于阈值"
        elif fact["kind"] == "relation" and not {fact["subject_id"], fact["object_id"]} <= confirmed:
            reason = "端点尚未确认"
        elif not (support := source_support(fact, evidence[fid])):
            reason = "缺少明确支持的有效原文"
        if reason:
            review.append(dict(kind=fact["kind"], id=fid, label=label, reason=reason))
        else:
            confirmed.add(fid)
            actions.append(dict(action="confirm", kind=fact["kind"], id=fid, label=label,
                                confidence=score, source=support))

    groups = defaultdict(list)
    for f in entities:
        groups[scopes.get(f["id"]), normalized(f["entity_type"])].append(f)
    pairs = []
    for (scope, _), group in groups.items():
        if scope is None:
            continue
        for left, right in combinations(group, 2):
            a, b = normalized(left["name"]), normalized(right["name"])
            exact = a == b or a in map(normalized, right["aliases"]) or b in map(normalized, left["aliases"])
            if exact or SequenceMatcher(None, a, b).ratio() >= .85:
                pairs.append((left, right, exact))
    degree = Counter(f["id"] for a, b, _ in pairs for f in (a, b))
    redirect = {}
    for left, right, exact in pairs:
        target, source = sorted((left, right), key=lambda f: (
            f["id"] not in confirmed, f["status"] != "confirmed", f["created_at"], f["id"]))
        sid, tid = source["id"], target["id"]
        common = {s["id"] for s in evidence[sid]} & {s["id"] for s in evidence[tid]}
        same_name = normalized(source["name"]) == normalized(target["name"])
        supported = any(s["id"] in common and normalized(target["name"]) in normalized(s["text"])
                        and (same_name or normalized(source["name"]) in normalized(s["text"]))
                        for s in evidence[tid])
        affected = [e for e in records if e["kind"] == "relation" and sid in (e["subject_id"], e["object_id"])]
        pair = dict(id=sid, target=tid, label=source["name"], target_label=target["name"])
        if (exact and supported and degree[sid] == degree[tid] == 1 and tid in confirmed
                and not {sid, tid} & protected and all(e["id"] not in protected and e in edges for e in affected)
                and len(set(target["aliases"] + source["aliases"] + [source["name"]])) <= 30):
            actions.append(dict(action="merge", **pair, sources=sorted(common),
                                relations=[e["id"] for e in affected]))
            redirect[sid] = tid
        else:
            review.append(dict(kind="pair", **pair, reason="需核实身份、候选唯一性或保护状态"))

    duplicates = {}
    for edge in sorted(edges, key=lambda e: (e["id"] not in protected, e["created_at"], e["id"])):
        fid = edge["id"]
        a, b = (redirect.get(edge[k], edge[k]) for k in ("subject_id", "object_id"))
        if a == b and (a, b) != (edge["subject_id"], edge["object_id"]):
            actions.append(dict(action="loop", id=fid, label=edge["predicate"]))
            continue
        key = (scopes.get(fid), fid in confirmed, a, b, *(edge.get(k, "") for k in
               ("predicate", "note", "valid_from", "valid_until")))
        if key[0] is None:
            continue
        other = duplicates.setdefault(key, fid)
        if other != fid:
            if {fid, other} & protected:
                review.append(dict(kind="relation", id=fid, target=other, reason="重复关系受保护"))
            else:
                actions.append(dict(action="deduplicate", id=fid, target=other, label=edge["predicate"]))
    return dict(version=1, database=str(database), threshold=threshold, fingerprint=fingerprint,
                counts={f"{k}.{s}": n for (k, s), n in sorted(counts.items())}, actions=actions, review=review)


def execute(db: sqlite3.Connection, actions: list[dict]) -> None:
    """Use graph-only lifecycle operations within the caller's write transaction."""
    repo = GraphRepository(db)
    governance = GraphGovernance(repo)
    for item in actions:
        fid = item["id"]
        fact = repo.find(fid)
        if item["action"] == "confirm":
            repo.set_status(fid, "confirmed")
            source = next(s for s in fact["sources"] if s["id"] == item["source"])
            repo.audit(fid, fact["kind"], "updated", {"status": "pending"}, {"status": "confirmed"}, source)
        elif item["action"] == "merge":
            governance.merge_entity(fact, repo.find(item["target"]))
        elif item["action"] == "deduplicate":
            for source in fact["sources"]:
                repo.attach(item["target"], source["id"])
            governance.archive(fact, "重复关系已合并到 " + item["target"])
        elif item["action"] == "loop" and fact["status"] != "superseded":
            raise ValueError("自指关系归档校验失败")


def main() -> None:
    """Generate a read-only report or atomically apply a freshly revalidated plan."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    preview = modes.add_parser("preview", help="生成只读预览")
    preview.add_argument("--out", type=Path, required=True, help="新报告的 JSON 路径，父目录须已存在")
    preview.add_argument("--threshold", type=float, default=.90, help="自动确认的最低置信度，默认 0.90")
    apply = modes.add_parser("apply", help="备份后执行已审核计划")
    apply.add_argument("--plan", type=Path, required=True, help="已审核的预览 JSON 路径")
    for mode in (preview, apply):
        mode.add_argument("--db", type=Path, required=True, help="当前账号的 SQLite 数据库路径")
    args = parser.parse_args()
    database = args.db.resolve(strict=True)
    writing = args.mode == "apply"
    supplied = json.loads(args.plan.read_text(encoding="utf-8")) if writing else {}
    threshold = supplied["threshold"] if writing else args.threshold
    if not 0 <= threshold <= 1:
        parser.error("阈值必须在 0 到 1 之间")
    db = sqlite3.connect(database.as_uri() + ("?mode=rw" if writing else "?mode=ro"), uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
        result = plan(db, database, threshold)
        if writing:
            if result != supplied:
                parser.error("数据库或计划已变化，请重新预览")
            if result["actions"]:
                with NamedTemporaryFile(dir=database.parent, prefix=database.stem+"-backup-", suffix=".sqlite3", delete=False) as file:
                    backup = Path(file.name)
                with sqlite3.connect(database.as_uri()+"?mode=ro", uri=True) as reader, sqlite3.connect(backup) as dest:
                    reader.backup(dest)
                print("Backup:", backup)
                execute(db, result["actions"])
                db.commit()
        else:
            with args.out.open("x", encoding="utf-8") as report:
                json.dump(result, report, ensure_ascii=False, indent=2)
        print(result["counts"], dict(Counter(item["action"] for item in result["actions"])),
              "review:", len(result["review"]))
    finally:
        db.close()


if __name__ == "__main__":
    main()

