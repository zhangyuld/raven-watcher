"""Replaceable portable snapshots; SQLite journal is the recovery authority."""
import hashlib
import json
import os
from pathlib import Path


def encoded(value: object) -> str:
    """Produce stable readable UTF-8 JSON without executable serialization."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def owner_folder(identity: str) -> str:
    """Keep imported persona identifiers out of filesystem path components."""
    return 'shared' if not identity else 'personas/' + hashlib.sha256(identity.encode()).hexdigest()[:32]


def atomic_text(path: Path, text: str) -> None:
    """Flush and atomically replace a snapshot, retaining the previous complete file on failure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    with temporary.open('w', encoding='utf-8', newline='\n') as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def render(records: list[dict], personas: list[dict], journal: list[dict]) -> dict[str, str]:
    """Create deterministic JSONL and human-readable files with deletion markers intact."""
    owners = sorted({item['persona_id'] for item in records} | {item['id'] for item in personas} | {''})
    names = {item['id']: item['name'] for item in personas}
    result = {}
    for owner in owners:
        items = [item for item in records if item['persona_id'] == owner]
        folder = owner_folder(owner)
        result[folder + '/memories.jsonl'] = ''.join(encoded(item) + '\n' for item in items)
        lines = ['# ' + names.get(owner, owner or '用户通用记忆'), '', '此文件仅用于查看；请在应用中编辑记忆。JSONL保留完整来源和删除标记。', '']
        for item in items:
            if item['deleted']:
                continue
            value = item['payload']
            lines.extend(['## ' + value.get('key', value.get('title', '会话摘要')), value.get('content', value.get('text', '')), ''])
        result[folder + '/summary.md'] = '\n'.join(lines)
    result['changes/changes.jsonl'] = ''.join(encoded(item) + '\n' for item in journal)
    result['manifest.json'] = encoded({'format': 'raven-memory-files', 'version': 1, 'owners': [{'id': owner, 'name': names.get(owner, owner or '用户通用记忆'), 'folder': owner_folder(owner)} for owner in owners]})
    return result
