#!/usr/bin/env python3
"""Apply guarded Markdown edits and keep bounded, reversible byte snapshots."""
from __future__ import annotations

import argparse
import base64
import codecs
import difflib
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cached_property, wraps
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, ParamSpec, TypeVar

BACKUPS = Path(__file__).resolve().parent.parent / 'backups'
KEEP_COUNT = 5
KEEP_DAYS = 30


@dataclass
class Timing:
    """Per-command stage timings, excluding model and tool/approval waiting."""
    started: float = field(default_factory=time.perf_counter)
    stages: dict[str, float] = field(default_factory=dict)

    def report(self) -> dict[str, Any]:
        """Return milliseconds without storing document content or persistent telemetry."""
        return {'total_ms': round((time.perf_counter() - self.started) * 1000, 2),
                'stages_ms': {name: round(value * 1000, 2) for name, value in self.stages.items()}}


ACTIVE_TIMING: ContextVar[Timing | None] = ContextVar('doc_sync_timing', default=None)
P = ParamSpec('P')
R = TypeVar('R')


@contextmanager
def phase(name: str) -> Iterator[None]:
    """Measure successful and failed stages without altering exception behavior."""
    timing = ACTIVE_TIMING.get()
    start = time.perf_counter()
    try:
        yield
    finally:
        if timing is not None:
            timing.stages[name] = timing.stages.get(name, 0.0) + time.perf_counter() - start


def measured(name: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Wrap a deterministic stage while retaining callable types and metadata."""
    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        """Attach the requested timing bucket to a helper."""
        @wraps(function)
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
            """Measure this call, including errors, in the active command only."""
            with phase(name):
                return function(*args, **kwargs)
        return wrapped
    return decorate


class SyncError(Exception):
    """An unsafe edit or failed transaction that must be surfaced to the caller."""


@dataclass(frozen=True)
class Document:
    """Exact document identity and byte baseline; absent files have data=None."""
    path: Path
    data: bytes | None
    text: str
    encoding: str
    newline: str

    @cached_property
    def digest(self) -> str | None:
        """Return the content hash, distinguishing absence from an empty file."""
        return digest(self.data)


def digest(data: bytes | None) -> str | None:
    """Hash bytes without treating an absent file as empty."""
    return hashlib.sha256(data).hexdigest() if data is not None else None


def normalized_path(value: str | Path) -> Path:
    """Require an absolute path to avoid changing targets with working directories."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise SyncError('Use an absolute target/project path.')
    return path.resolve()


@measured('read')
def read_document(path: Path, encoding: str | None = None) -> Document:
    """Decode supported text losslessly, preserving BOM and original newlines."""
    if path.suffix.lower() != '.md':
        raise SyncError('Only local .md documents are supported.')
    if not path.exists():
        return Document(path, None, '', encoding or 'utf-8', 'lf')
    if not path.is_file():
        raise SyncError('Target is not a regular file.')
    data = path.read_bytes()
    if data.startswith(codecs.BOM_UTF8):
        selected = 'utf-8-sig'
    elif data.startswith(codecs.BOM_UTF16_LE):
        selected = 'utf-16'
    elif data.startswith(codecs.BOM_UTF16_BE):
        selected = 'utf-16-be'
    else:
        selected = encoding or 'utf-8'
    # A big-endian BOM is kept as a decoded U+FEFF, so its bytes round-trip.
    try:
        text = data.decode(selected)
        if text.encode(selected) != data:
            raise SyncError('Encoding does not round-trip the original bytes.')
    except (UnicodeError, LookupError) as exc:
        raise SyncError('Cannot decode reliably; supply an explicit encoding.') from exc
    if '\x00' in text:
        raise SyncError('NUL bytes indicate a binary or unsupported encoding.')
    crlf = text.count('\r\n')
    styles = [name for name, present in [('crlf', crlf > 0), ('lf', text.count('\n') > crlf), ('cr', text.count('\r') > crlf)] if present]
    newline = 'mixed' if len(styles) > 1 else (styles[0] if styles else 'lf')
    return Document(path, data, text, selected, newline)


def doc_directory(project: Path, target: Path) -> Path:
    """Separate external documents and identically named files by absolute identity."""
    project_key = hashlib.sha256(os.path.normcase(str(project)).encode()).hexdigest()
    doc_key = hashlib.sha256(os.path.normcase(str(target)).encode()).hexdigest()
    return BACKUPS / project_key / doc_key


@contextmanager
def document_lock(directory: Path) -> Iterator[None]:
    """Serialize this helper's writes; never automatically break an existing lock."""
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / '.lock'
    try:
        stream = lock.open('x', encoding='utf-8')
    except FileExistsError as exc:
        raise SyncError('Document is locked; check for a running/interrupted operation.') from exc
    try:
        with stream:
            stream.write(str(os.getpid()))
        yield
    finally:
        lock.unlink(missing_ok=True)


def atomic_write(path: Path, data: bytes, mode: int | None = None) -> None:
    """Write a same-directory temporary file and replace the destination atomically."""
    fd, name = tempfile.mkstemp(prefix='.dev-record-md-', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if mode is not None:
            temporary.chmod(mode)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@measured('backup')
def save_record(path: Path, record: dict[str, Any]) -> None:
    """Persist transaction state before mutating the target document."""
    atomic_write(path, (json.dumps(record, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))


@measured('plan')
def changes(text: str, edits: list[dict[str, str]], newline: str, whole_lines: bool = False) -> tuple[str, list[dict[str, str]]]:
    """Resolve unique, non-overlapping replacements against one unchanged baseline."""
    spans: list[tuple[int, int, str]] = []
    normalized: list[dict[str, str]] = []
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {'old', 'new'} or not all(isinstance(v, str) for v in edit.values()):
            raise SyncError('Each edit must contain exactly string old/new fields.')
        old, new = edit['old'], edit['new']
        if newline in ('crlf', 'cr'):
            ending = '\r\n' if newline == 'crlf' else '\r'
            old = old.replace('\r\n', '\n').replace('\r', '\n').replace('\n', ending)
            new = new.replace('\r\n', '\n').replace('\r', '\n').replace('\n', ending)
        if not old:
            raise SyncError('Empty anchors are unsafe; include surrounding existing text.')
        first = text.find(old)
        if first < 0 or text.find(old, first + 1) >= 0:
            raise SyncError('An old anchor is missing or matches multiple locations.')
        if whole_lines and first > 0 and text[first - 1] not in '\r\n':
            raise SyncError('The changed line was edited later; partial rollback is unsafe.')
        spans.append((first, first + len(old), new))
        normalized.append({'old': old, 'new': new})
    spans.sort()
    if any(left[1] > right[0] for left, right in zip(spans, spans[1:])):
        raise SyncError('Edits overlap; merge them into a single replacement.')
    parts: list[str] = []
    cursor = 0
    for start, end, replacement in spans:
        parts.extend((text[cursor:start], replacement))
        cursor = end
    parts.append(text[cursor:])
    return ''.join(parts), normalized


@measured('diff')
def make_diff(before: str, after: str, target: Path) -> str:
    """Render only changed lines and brief context."""
    # Normalize display only; stored bytes and anchors keep their original endings.
    return ''.join(difflib.unified_diff([line + '\n' for line in before.splitlines()], [line + '\n' for line in after.splitlines()], fromfile=str(target), tofile=str(target), n=2))


def prepare(plan: dict[str, Any]) -> tuple[Document, bytes, list[dict[str, str]]]:
    """Check the hash precondition and build a candidate without writing."""
    if not isinstance(plan, dict) or 'target' not in plan or 'baseline_sha256' not in plan:
        raise SyncError('Plan requires target and baseline_sha256.')
    target = normalized_path(plan['target'])
    doc = read_document(target, plan.get('encoding'))
    if plan['baseline_sha256'] != doc.digest:
        raise SyncError('Baseline changed; read again and rebuild the plan.')
    if doc.data is None:
        if not isinstance(plan.get('create'), str) or plan.get('edits'):
            raise SyncError('An absent target requires create text and no edits.')
        text, edits = plan['create'], []
    else:
        if 'create' in plan or not isinstance(plan.get('edits'), list):
            raise SyncError('An existing target requires an edits array, not create.')
        text, edits = changes(doc.text, plan['edits'], doc.newline)
    try:
        candidate = text.encode(doc.encoding)
    except (UnicodeError, LookupError) as exc:
        raise SyncError('New content is not representable in the original encoding.') from exc
    return doc, candidate, edits


def load_records(directory: Path) -> tuple[list[tuple[Path, dict[str, Any]]], list[str]]:
    """Read only managed records; report malformed records without deleting them."""
    records: list[tuple[Path, dict[str, Any]]] = []
    warnings: list[str] = []
    if not directory.exists():
        return records, warnings
    for path in directory.glob('*.json'):
        if path.is_symlink() or not re.fullmatch(r'[0-9a-f]{32}\.json', path.name):
            warnings.append('Skipped unmanaged backup: ' + path.name)
            continue
        try:
            record = json.loads(path.read_text(encoding='utf-8'))
            if record.get('id') != path.stem or record.get('version') != 1:
                raise ValueError('Invalid identity/version')
            datetime.fromisoformat(record['created_at'])
            records.append((path, record))
        except (ValueError, KeyError, TypeError, OSError) as exc:
            warnings.append('Unreadable backup ' + path.name + ': ' + str(exc))
    records.sort(key=lambda item: (item[1]['created_at'], item[1]['id']), reverse=True)
    return records, warnings


@measured('cleanup')
def prune(directory: Path, now: datetime | None = None) -> dict[str, Any]:
    """Keep the newest record plus up to four other records no older than 30 days."""
    records, warnings = load_records(directory)
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=KEEP_DAYS)
    removed: list[str] = []
    root = BACKUPS.resolve()
    for index, (path, record) in enumerate(records):
        if index == 0:
            continue
        created = datetime.fromisoformat(record['created_at'])
        if created.tzinfo is None:
            warnings.append('Skipped backup without timezone: ' + path.name)
            continue
        if index >= KEEP_COUNT or created < cutoff:
            resolved = path.resolve()
            if not resolved.is_relative_to(root) or path.is_symlink():
                raise SyncError('Backup cleanup escaped the skill backup directory.')
            try:
                path.unlink()
                removed.append(record['id'])
            except OSError as exc:
                warnings.append('Cleanup failed for ' + path.name + ': ' + str(exc))
    return {'removed': removed, 'warnings': warnings}


def current_bytes(path: Path) -> bytes | None:
    """Re-read a target immediately before a guarded write or recovery."""
    return path.read_bytes() if path.exists() else None


def commit(project: Path, doc: Document, after: bytes | None, edits: list[dict[str, str]], operation: str, source_id: str | None = None) -> dict[str, Any]:
    """Back up before writing, verify bytes, and recover only our own exact result."""
    if doc.data == after:
        return {'status': 'unchanged', 'target': str(doc.path), 'baseline_sha256': doc.digest, 'after_sha256': doc.digest, 'verified': True}
    directory = doc_directory(project, doc.path)
    identifier = uuid.uuid4().hex
    record_path = directory / (identifier + '.json')
    record: dict[str, Any] = {
        'version': 1, 'id': identifier, 'project': str(project), 'target': str(doc.path),
        'created_at': datetime.now(timezone.utc).isoformat(), 'status': 'prepared',
        'operation': operation, 'source_id': source_id, 'encoding': doc.encoding,
        'before_sha256': doc.digest, 'after_sha256': digest(after),
        'before': base64.b64encode(doc.data).decode('ascii') if doc.data is not None else None,
        'after': base64.b64encode(after).decode('ascii') if after is not None else None,
        'edits': edits,
    }
    # Caller holds the document lock. If the backup cannot be saved, stop here.
    save_record(record_path, record)
    read_record(directory, identifier, project, doc.path)
    mode = stat.S_IMODE(doc.path.stat().st_mode) if doc.data is not None else None
    written = False
    try:
        with phase('pre_write_check'):
            if current_bytes(doc.path) != doc.data:
                raise SyncError('Document changed before commit; no write performed.')
        with phase('write'):
            if after is None:
                doc.path.unlink()
            else:
                atomic_write(doc.path, after, mode)
        written = True
        with phase('verify'):
            if current_bytes(doc.path) != after:
                raise SyncError('Verification failed; another writer may have changed the target.')
        record['status'] = 'applied'
        save_record(record_path, record)
    except (OSError, SyncError) as exc:
        record['status'] = 'failed'
        record['error'] = str(exc)
        if written:
            try:
                if current_bytes(doc.path) == after:
                    if doc.data is None:
                        doc.path.unlink(missing_ok=True)
                    else:
                        atomic_write(doc.path, doc.data, mode)
                    record['status'] = 'restored' if current_bytes(doc.path) == doc.data else 'recovery_failed'
                else:
                    record['status'] = 'conflict'
            except OSError as recovery_exc:
                record['status'] = 'recovery_failed'
                record['recovery_error'] = str(recovery_exc)
        try:
            save_record(record_path, record)
        except OSError:
            pass  # The pre-write record remains available even if the status update fails.
        try:
            prune(directory)
        except (OSError, SyncError):
            pass
        raise SyncError(f'{exc} Backup {identifier}; state={record["status"]}.') from exc
    try:
        cleanup = prune(directory)
    except (OSError, SyncError) as exc:
        cleanup = {'removed': [], 'warnings': [str(exc)]}
    return {'status': 'applied', 'target': str(doc.path), 'change_id': identifier, 'cleanup': cleanup, 'baseline_sha256': record['before_sha256'], 'after_sha256': record['after_sha256'], 'verified': True}


@measured('backup_verify')
def read_record(directory: Path, identifier: str, project: Path, target: Path) -> dict[str, Any]:
    """Load a requested record only when its identity and payload hashes agree."""
    if not re.fullmatch(r'[0-9a-f]{32}', identifier):
        raise SyncError('Invalid change identifier.')
    path = directory / (identifier + '.json')
    if path.is_symlink():
        raise SyncError('Symlinked backup records are unsupported.')
    if not path.exists():
        raise SyncError('Backup is missing or expired; this change cannot be restored.')
    record = json.loads(path.read_text(encoding='utf-8'))
    if record.get('version') != 1 or record.get('id') != identifier or record.get('target') != str(target) or record.get('project') != str(project):
        raise SyncError('Backup identity does not match the requested document/project.')
    for key in ('before', 'after'):
        value = record[key]
        data = base64.b64decode(value, validate=True) if value is not None else None
        if digest(data) != record[key + '_sha256']:
            raise SyncError('Backup payload hash does not match.')
    return record


def rollback(project: Path, target: Path, identifier: str, apply: bool = False, partial: bool = False, allow_delete: bool = False, output: str = 'diff') -> dict[str, Any]:
    """Preview or undo a saved change without overwriting subsequent user edits."""
    directory = doc_directory(project, target)
    with document_lock(directory):
        record = read_record(directory, identifier, project, target)
        if record['status'] != 'applied':
            raise SyncError('Only a successfully applied transaction can be rolled back.')
        doc = read_document(target, record['encoding'])
        before = base64.b64decode(record['before']) if record['before'] is not None else None
        edits: list[dict[str, str]] = []
        if doc.digest == record['after_sha256']:
            candidate = before
        elif partial and record['before'] is not None and record['after'] is not None and doc.data is not None:
            saved_after = base64.b64decode(record['after']).decode(doc.encoding).splitlines(keepends=True)
            saved_before = before.decode(doc.encoding).splitlines(keepends=True)
            matcher = difflib.SequenceMatcher(None, saved_after, saved_before, autojunk=False)
            reverse = [{'old': ''.join(saved_after[a:b]), 'new': ''.join(saved_before[c:d])}
                       for tag, a, b, c, d in matcher.get_opcodes() if tag != 'equal']
            text, edits = changes(doc.text, reverse, 'mixed', whole_lines=True)
            candidate = text.encode(doc.encoding)
        else:
            raise SyncError('Later edits detected; use a reviewed partial rollback or resolve manually.')
        if candidate is None and not allow_delete:
            raise SyncError('Undoing creation deletes the file; explicit --allow-delete is required.')
        after_text = candidate.decode(doc.encoding) if candidate is not None else ''
        preview = {'status': 'preview', 'target': str(target), 'source_id': identifier, 'baseline_sha256': doc.digest, 'deletes_file': candidate is None}
        if not apply or output == 'diff':
            preview['diff'] = make_diff(doc.text, after_text, target)
        if not apply:
            return preview
        result = commit(project, doc, candidate, edits, 'rollback', identifier)
        if 'diff' in preview:
            result['diff'] = preview['diff']
        result['source_id'] = identifier
        return result


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Measure one command and propagate timing on failures without persistent caches."""
    timing = Timing()
    token = ACTIVE_TIMING.set(timing)
    try:
        result = dispatch(args)
        result['timings'] = timing.report()
        return result
    except Exception as exc:
        exc.timings = timing.report()
        raise
    finally:
        ACTIVE_TIMING.reset(token)


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    """Use one apply command for validated writes and optional lightweight output."""
    project = normalized_path(args.project)
    output = getattr(args, 'output', 'diff')
    if output not in ('diff', 'summary'):
        raise SyncError('Output must be diff or summary.')
    if args.command in ('preview', 'apply'):
        plan = json.loads(Path(args.plan).read_text(encoding='utf-8-sig'))
        target = normalized_path(plan['target'])
        if args.command == 'preview':
            doc, candidate, edits = prepare(plan)
            return {'status': 'unchanged' if doc.data == candidate else 'preview', 'target': str(target), 'baseline_sha256': doc.digest,
                    'after_sha256': digest(candidate), 'edit_count': len(edits), 'diff': make_diff(doc.text, candidate.decode(doc.encoding), target)}
        with document_lock(doc_directory(project, target)):
            doc, candidate, edits = prepare(plan)
            result = commit(project, doc, candidate, edits, 'apply')
            result.update({'encoding': doc.encoding, 'newline': doc.newline, 'edit_count': len(edits), 'created': doc.data is None})
            if output == 'diff' and result['status'] != 'unchanged':
                result['diff'] = make_diff(doc.text, candidate.decode(doc.encoding), target)
            return result
    target = normalized_path(args.target)
    if args.command == 'snapshot':
        doc = read_document(target, args.encoding)
        result = {'target': str(target), 'exists': doc.data is not None, 'baseline_sha256': doc.digest, 'encoding': doc.encoding, 'newline': doc.newline}
        if output != 'summary':
            result['text'] = doc.text
        return result
    directory = doc_directory(project, target)
    if args.command == 'history':
        records, warnings = load_records(directory)
        return {'target': str(target), 'records': [{key: record.get(key) for key in ('id', 'created_at', 'status', 'operation', 'source_id', 'before_sha256', 'after_sha256')} for _, record in records], 'warnings': warnings}
    if args.command == 'cleanup':
        with document_lock(directory):
            return {'status': 'cleaned', **prune(directory)}
    return rollback(project, target, args.change_id, args.apply, args.partial, args.allow_delete, output)


def main() -> int:
    """Emit machine-readable results and a nonzero exit status on unsafe operations."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for command in ('snapshot', 'preview', 'apply', 'history', 'cleanup', 'rollback'):
        item = sub.add_parser(command)
        item.add_argument('--project', required=True, help='Absolute project root, used as a backup namespace.')
        if command in ('preview', 'apply'):
            item.add_argument('--plan', required=True, help='UTF-8 JSON change plan.')
        else:
            item.add_argument('--target', required=True, help='Absolute Markdown path.')
        if command in ('snapshot', 'apply', 'rollback'):
            item.add_argument('--output', choices=('diff', 'summary'), default='diff', help='Summary skips full text/diff generation; rollback previews always show diff.')
        if command == 'snapshot':
            item.add_argument('--encoding', help='Explicit encoding for non-UTF text.')
        if command == 'rollback':
            item.add_argument('--change-id', required=True)
            item.add_argument('--apply', action='store_true', help='Save the reviewed rollback; default is preview.')
            item.add_argument('--partial', action='store_true', help='Reverse unique edits while keeping later changes.')
            item.add_argument('--allow-delete', action='store_true', help='Explicitly authorize deleting an unchanged created file.')
    try:
        result = run(parser.parse_args())
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (SyncError, OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'status': 'error', 'message': str(exc), 'timings': getattr(exc, 'timings', {})}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
