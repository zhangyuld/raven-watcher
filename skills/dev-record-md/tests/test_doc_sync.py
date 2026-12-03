"""Behavior tests use isolated temporary documents and backup storage."""
from __future__ import annotations

import argparse
import codecs
import importlib.util
import json
import sys
import tempfile
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'doc_sync.py'
SPEC = importlib.util.spec_from_file_location('doc_sync', SCRIPT)
sync = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = sync
SPEC.loader.exec_module(sync)


class SyncTests(unittest.TestCase):
    """Verify observable document and backup behavior, including failure paths."""

    def setUp(self) -> None:
        """Create an isolated project and patch only the test backup root."""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.project = self.root / 'project'
        self.project.mkdir()
        self.target = self.project / '需求.md'
        self.backups = self.root / 'backups'
        self.patcher = patch.object(sync, 'BACKUPS', self.backups)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def apply(self, old: str, new: str, encoding: str | None = None) -> dict:
        """Run the public apply command using a JSON plan and actual document bytes."""
        doc = sync.read_document(self.target, encoding)
        plan = {'target': str(self.target), 'baseline_sha256': doc.digest, 'edits': [{'old': old, 'new': new}]}
        if encoding:
            plan['encoding'] = encoding
        return self.run_plan(plan)

    def run_plan(self, plan: dict, command: str = 'apply') -> dict:
        """Dispatch an isolated UTF-8 plan through the same handler as the CLI."""
        path = self.root / 'plan.json'
        path.write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8')
        return sync.run(argparse.Namespace(command=command, project=str(self.project), plan=str(path)))

    def records(self) -> list:
        """Read this document's managed history."""
        return sync.load_records(sync.doc_directory(self.project, self.target))[0]

    def test_preview_and_noop_do_not_backup(self) -> None:
        """Preview never saves and semantic no-ops do not create backup records."""
        self.target.write_bytes(b'old\n')
        plan = {'target': str(self.target), 'baseline_sha256': sync.digest(b'old\n'), 'edits': [{'old': 'old', 'new': 'new'}]}
        preview = self.run_plan(plan, 'preview')
        self.assertIn('+new', preview['diff'])
        self.assertEqual(self.target.read_bytes(), b'old\n')
        self.assertFalse(self.backups.exists())
        self.assertEqual(self.apply('old', 'old')['status'], 'unchanged')
        self.assertEqual(self.records(), [])

    def test_utf8_bom_crlf_and_exact_rollback(self) -> None:
        """Byte restoration retains BOM, CRLF, links and unrelated lines."""
        original = codecs.BOM_UTF8 + '# 标题\r\n规则 A\r\n[[外部链接]]\r\n'.encode()
        self.target.write_bytes(original)
        result = self.apply('规则 A\n', '规则 B\n')
        self.assertEqual(self.target.read_bytes(), original.replace('规则 A'.encode(), '规则 B'.encode()))
        preview = sync.rollback(self.project, self.target, result['change_id'])
        self.assertEqual(preview['status'], 'preview')
        self.assertNotEqual(self.target.read_bytes(), original)
        undone = sync.rollback(self.project, self.target, result['change_id'], apply=True)
        self.assertEqual(self.target.read_bytes(), original)
        sync.rollback(self.project, self.target, undone['change_id'], apply=True)
        self.assertIn('规则 B'.encode(), self.target.read_bytes())

    def test_utf16_and_explicit_legacy_encoding(self) -> None:
        """BOM-aware UTF-16 and explicitly selected GB18030 round-trip exactly."""
        for encoding in ('utf-16', 'utf-16-be', 'gb18030'):
            with self.subTest(encoding=encoding):
                text = ('\ufeff' if encoding == 'utf-16-be' else '') + '旧规则\n其他\n'
                original = text.encode(encoding)
                self.target.write_bytes(original)
                result = self.apply('旧规则', '新规则', encoding)
                self.assertEqual(self.target.read_bytes(), text.replace('旧规则', '新规则').encode(encoding))
                sync.rollback(self.project, self.target, result['change_id'], apply=True)
                self.assertEqual(self.target.read_bytes(), original)

    def test_duplicate_overlapping_and_stale_rejected(self) -> None:
        """Ambiguous anchors, overlaps and stale hashes cannot change a document."""
        self.target.write_bytes(b'abc abc\n')
        with self.assertRaises(sync.SyncError):
            self.apply('abc', 'x')
        self.target.write_bytes(b'abcdef\n')
        plan = {'target': str(self.target), 'baseline_sha256': sync.digest(b'abcdef\n'), 'edits': [{'old': 'abc', 'new': 'x'}, {'old': 'bcde', 'new': 'y'}]}
        with self.assertRaises(sync.SyncError):
            self.run_plan(plan)
        plan['baseline_sha256'] = '0' * 64
        with self.assertRaises(sync.SyncError):
            self.run_plan(plan)
        self.assertEqual(self.target.read_bytes(), b'abcdef\n')
        self.assertEqual(self.records(), [])

    def test_backup_failure_prevents_write(self) -> None:
        """A failed backup must leave the original document untouched."""
        self.target.write_bytes(b'old\n')
        with patch.object(sync, 'save_record', side_effect=OSError('backup unavailable')):
            with self.assertRaises(OSError):
                self.apply('old', 'new')
        self.assertEqual(self.target.read_bytes(), b'old\n')

    def test_backup_verified_before_write(self) -> None:
        """An unreadable persisted backup stops mutation before replacing the document."""
        self.target.write_bytes(b'old\n')
        with patch.object(sync, 'read_record', side_effect=sync.SyncError('corrupt backup')):
            with self.assertRaises(sync.SyncError):
                self.apply('old', 'new')
        self.assertEqual(self.target.read_bytes(), b'old\n')

    def test_second_writer_detected_before_commit(self) -> None:
        """A change during backup creation is not overwritten."""
        self.target.write_bytes(b'old\n')
        original_save = sync.save_record
        def save_and_edit(path: Path, record: dict) -> None:
            """Simulate an external save after the initial backup."""
            original_save(path, record)
            if record['status'] == 'prepared':
                self.target.write_bytes(b'other writer\n')
        with patch.object(sync, 'save_record', side_effect=save_and_edit):
            with self.assertRaises(sync.SyncError):
                self.apply('old', 'new')
        self.assertEqual(self.target.read_bytes(), b'other writer\n')

    def test_metadata_failure_after_write_restores(self) -> None:
        """If recording success fails, recovery restores only our exact written bytes."""
        self.target.write_bytes(b'old\n')
        original_save = sync.save_record
        def fail_success(path: Path, record: dict) -> None:
            """Allow initial backup but fail its applied-state update."""
            if record['status'] == 'applied':
                raise OSError('status unavailable')
            original_save(path, record)
        with patch.object(sync, 'save_record', side_effect=fail_success):
            with self.assertRaises(sync.SyncError):
                self.apply('old', 'new')
        self.assertEqual(self.target.read_bytes(), b'old\n')
        self.assertEqual(self.records()[0][1]['status'], 'restored')

    def test_post_write_conflict_is_not_restored_over_user(self) -> None:
        """A user's later bytes survive verification failure and attempted recovery."""
        self.target.write_bytes(b'old\n')
        original_atomic = sync.atomic_write
        def concurrent_edit(path: Path, data: bytes, mode: int | None = None) -> None:
            """Simulate an external writer immediately after the target replacement."""
            original_atomic(path, data, mode)
            if path == self.target:
                self.target.write_bytes(b'new user edit\n')
        with patch.object(sync, 'atomic_write', side_effect=concurrent_edit):
            with self.assertRaises(sync.SyncError):
                self.apply('old', 'new')
        self.assertEqual(self.target.read_bytes(), b'new user edit\n')
        self.assertEqual(self.records()[0][1]['status'], 'conflict')

    def test_partial_rollback_keeps_later_changes(self) -> None:
        """Full undo rejects later edits; reviewed partial undo preserves them."""
        self.target.write_bytes(b'old\nuntouched\n')
        result = self.apply('old', 'new')
        self.target.write_bytes(b'new\nuser added\n')
        with self.assertRaises(sync.SyncError):
            sync.rollback(self.project, self.target, result['change_id'], apply=True)
        preview = sync.rollback(self.project, self.target, result['change_id'], partial=True)
        self.assertIn('+old', preview['diff'])
        sync.rollback(self.project, self.target, result['change_id'], partial=True, apply=True)
        self.assertEqual(self.target.read_bytes(), b'old\nuser added\n')

    def test_partial_missing_or_ambiguous_rejected(self) -> None:
        """Unsafe reverse anchors cannot silently undo the wrong content."""
        self.target.write_bytes(b'old\n')
        result = self.apply('old', 'new')
        for data in (b'new new\n', b'user replacement\n'):
            self.target.write_bytes(data)
            with self.assertRaises(sync.SyncError):
                sync.rollback(self.project, self.target, result['change_id'], partial=True, apply=True)
            self.assertEqual(self.target.read_bytes(), data)

    def test_creation_undo_requires_delete_authorization(self) -> None:
        """Undoing new files needs explicit deletion authorization and a matching hash."""
        result = self.run_plan({'target': str(self.target), 'baseline_sha256': None, 'create': '# New\n'})
        with self.assertRaises(sync.SyncError):
            sync.rollback(self.project, self.target, result['change_id'], apply=True)
        deleted = sync.rollback(self.project, self.target, result['change_id'], apply=True, allow_delete=True)
        self.assertFalse(self.target.exists())
        sync.rollback(self.project, self.target, deleted['change_id'], apply=True)
        self.assertEqual(self.target.read_bytes(), b'# New\n')

    def test_retention_five_and_thirty_days_with_latest_exception(self) -> None:
        """Count and age limits apply together, always leaving the newest record."""
        self.target.write_bytes(b'v0\n')
        for number in range(7):
            self.apply(f'v{number}', f'v{number + 1}')
        self.assertEqual(len(self.records()), 5)
        records = self.records()
        now = datetime.now(timezone.utc)
        for index, (path, record) in enumerate(records):
            record['created_at'] = (now - timedelta(days=31 + index)).isoformat()
            sync.save_record(path, record)
        sync.prune(sync.doc_directory(self.project, self.target), now)
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.records()[0][1]['id'], records[0][1]['id'])

    def test_retention_age_removes_old_below_count(self) -> None:
        """An old record expires even if the document has fewer than five backups."""
        self.target.write_bytes(b'v0\n')
        self.apply('v0', 'v1')
        self.apply('v1', 'v2')
        records = self.records()
        path, record = records[-1]
        record['created_at'] = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
        sync.save_record(path, record)
        sync.prune(sync.doc_directory(self.project, self.target))
        self.assertEqual(len(self.records()), 1)

    def test_document_and_project_isolation(self) -> None:
        """External documents and projects cannot share or cross-restore history."""
        self.target.write_bytes(b'old\n')
        result = self.apply('old', 'new')
        other = self.root / 'external.md'
        other.write_bytes(b'new\n')
        with self.assertRaises(sync.SyncError):
            sync.rollback(self.project, other, result['change_id'], apply=True)
        other_project = self.root / 'other-project'
        with self.assertRaises(sync.SyncError):
            sync.rollback(other_project, self.target, result['change_id'], apply=True)
        self.assertEqual(other.read_bytes(), b'new\n')
        self.assertEqual(self.target.read_bytes(), b'new\n')

    def test_cleaned_backup_reports_unavailable(self) -> None:
        """A pruned change is reported as unavailable instead of guessing an undo."""
        self.target.write_bytes(b'v0\n')
        first = self.apply('v0', 'v1')
        for number in range(1, 7):
            self.apply(f'v{number}', f'v{number + 1}')
        with self.assertRaisesRegex(sync.SyncError, 'expired'):
            sync.rollback(self.project, self.target, first['change_id'])

    def test_cleanup_failure_does_not_report_failed_document_write(self) -> None:
        """A successfully verified document stays saved if later cleanup fails."""
        self.target.write_bytes(b'old\n')
        with patch.object(sync, 'prune', side_effect=OSError('cleanup denied')):
            result = self.apply('old', 'new')
        self.assertEqual(result['status'], 'applied')
        self.assertTrue(result['cleanup']['warnings'])
        self.assertEqual(self.target.read_bytes(), b'new\n')

    def test_backup_corruption_blocks_rollback(self) -> None:
        """Damaged snapshot payloads cannot be restored."""
        self.target.write_bytes(b'old\n')
        result = self.apply('old', 'new')
        path, record = self.records()[0]
        record['before'] = 'dGFtcGVyZWQ='
        sync.save_record(path, record)
        with self.assertRaises(sync.SyncError):
            sync.rollback(self.project, self.target, result['change_id'], apply=True)
        self.assertEqual(self.target.read_bytes(), b'new\n')

    def test_mixed_newlines_preserved_and_unrepresentable_text_rejected(self) -> None:
        """Mixed line endings stay intact and encoding errors precede backup/writes."""
        self.target.write_bytes(b'old\r\nkeep\nlast\r')
        self.apply('old', 'new')
        self.assertEqual(self.target.read_bytes(), b'new\r\nkeep\nlast\r')
        self.target.write_bytes(b'old\n')
        with self.assertRaises(sync.SyncError):
            self.apply('old', '中文', 'ascii')
        self.assertEqual(self.target.read_bytes(), b'old\n')

    def test_partial_does_not_replace_substring_of_later_edit(self) -> None:
        """An originally changed word inside a later edited line is not an undo anchor."""
        self.target.write_bytes(b'old\n')
        result = self.apply('old', 'new')
        self.target.write_bytes(b'user prefix new\n')
        with self.assertRaises(sync.SyncError):
            sync.rollback(self.project, self.target, result['change_id'], partial=True, apply=True)
        self.assertEqual(self.target.read_bytes(), b'user prefix new\n')

    def test_whole_line_deletion_partial_undo_refused(self) -> None:
        """Deleted lines lack a safe reverse anchor after unrelated later edits."""
        self.target.write_bytes(b'delete me\nkeep\n')
        result = self.apply('delete me\n', '')
        self.target.write_bytes(b'keep\nuser added\n')
        with self.assertRaises(sync.SyncError):
            sync.rollback(self.project, self.target, result['change_id'], partial=True, apply=True)
        self.assertEqual(self.target.read_bytes(), b'keep\nuser added\n')

    def test_existing_lock_refuses_write(self) -> None:
        """A lock is never broken automatically, including after an interrupted run."""
        self.target.write_bytes(b'old\n')
        directory = sync.doc_directory(self.project, self.target)
        directory.mkdir(parents=True)
        (directory / '.lock').write_text('123')
        with self.assertRaises(sync.SyncError):
            self.apply('old', 'new')
        self.assertEqual(self.target.read_bytes(), b'old\n')


    def test_summary_skips_diff_and_preserves_write_checks(self) -> None:
        """Summary still backs up/verifies and does not generate hidden diff output."""
        self.target.write_bytes(b'old\n')
        plan = {'target': str(self.target), 'baseline_sha256': sync.digest(b'old\n'), 'edits': [{'old': 'old', 'new': 'new'}]}
        path = self.root/'summary-plan.json'
        path.write_text(json.dumps(plan))
        with patch.object(sync, 'make_diff', side_effect=AssertionError('Summary computed diff')), patch.object(sync, 'current_bytes', wraps=sync.current_bytes) as checks:
            result = sync.run(argparse.Namespace(command='apply', project=str(self.project), plan=str(path), output='summary'))
        self.assertEqual(checks.call_count, 2)
        self.assertNotIn('diff', result)
        self.assertTrue(result['verified'])
        self.assertEqual(result['after_sha256'], sync.digest(b'new\n'))
        self.assertEqual(result['edit_count'], 1)
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(set(result['timings']['stages_ms']), {'read', 'plan', 'backup', 'backup_verify', 'pre_write_check', 'write', 'verify', 'cleanup'})

    def test_verified_hash_reused_without_snapshot_and_detects_external_edit(self) -> None:
        """The next plan uses the last verified hash, but external changes still block it."""
        self.target.write_bytes(b'v0\n')
        first = self.apply('v0', 'v1')
        second = self.run_plan({'target': str(self.target), 'baseline_sha256': first['after_sha256'], 'edits': [{'old': 'v1', 'new': 'v2'}]})
        self.assertEqual(second['after_sha256'], sync.digest(b'v2\n'))
        self.target.write_bytes(b'edited outside\n')
        with self.assertRaises(sync.SyncError) as error:
            self.run_plan({'target': str(self.target), 'baseline_sha256': second['after_sha256'], 'edits': [{'old': 'v2', 'new': 'v3'}]})
        self.assertIn('read', error.exception.timings['stages_ms'])
        self.assertEqual(self.target.read_bytes(), b'edited outside\n')
        self.assertEqual(len(self.records()), 2)

    def test_snapshot_summary_does_not_return_document(self) -> None:
        """A metadata snapshot avoids returning the full body and creates no backup."""
        original = '# Title\n' + 'private text\n'*500
        self.target.write_bytes(original.encode('utf-8'))
        result = sync.run(argparse.Namespace(command='snapshot', project=str(self.project), target=str(self.target), encoding=None, output='summary'))
        self.assertNotIn('text', result)
        self.assertNotIn('private text', json.dumps(result))
        self.assertEqual(result['baseline_sha256'], sync.digest(original.encode()))
        self.assertFalse(self.backups.exists())

    def test_summary_rollback_apply_skips_diff_but_preview_does_not(self) -> None:
        """Actual undo can be quiet; reviewing an undo always returns its diff."""
        self.target.write_bytes(b'old\n')
        result = self.apply('old', 'new')
        preview = sync.rollback(self.project, self.target, result['change_id'], output='summary')
        self.assertIn('diff', preview)
        with patch.object(sync, 'make_diff', side_effect=AssertionError('Summary undo computed diff')):
            restored = sync.rollback(self.project, self.target, result['change_id'], apply=True, output='summary')
        self.assertNotIn('diff', restored)
        self.assertTrue(restored['verified'])
        self.assertEqual(self.target.read_bytes(), b'old\n')

    def test_batch_unsorted_adjacent_edits_create_one_backup(self) -> None:
        """One baseline supports multiple out-of-order adjacent edits without offset drift."""
        self.target.write_bytes(b'alpha beta gamma\n')
        result = self.run_plan({'target': str(self.target), 'baseline_sha256': sync.digest(b'alpha beta gamma\n'),
                                'edits': [{'old': 'gamma', 'new': 'G'}, {'old': 'alpha ', 'new': 'A'}, {'old': 'beta ', 'new': 'B'}]})
        self.assertEqual(self.target.read_bytes(), b'ABG\n')
        self.assertEqual(result['edit_count'], 3)
        self.assertEqual(len(self.records()), 1)

    def test_newline_detection_styles_preserve_bytes(self) -> None:
        """Counting line endings retains CR, LF, CRLF, mixed and no-newline documents."""
        for ending, style in [(b'\r', 'cr'), (b'\n', 'lf'), (b'\r\n', 'crlf'), (b'', 'lf')]:
            self.target.write_bytes(b'old'+ending)
            self.assertEqual(sync.read_document(self.target).newline, style)
            self.apply('old', 'new')
            self.assertEqual(self.target.read_bytes(), b'new'+ending)
        self.target.write_bytes(b'old\r\nlf\ncr\r')
        self.assertEqual(sync.read_document(self.target).newline, 'mixed')

    def test_cli_summary_and_failed_timing(self) -> None:
        """Preinstalled-style invocation emits compact success and timed baseline errors."""
        script = self.root/'skill'/'scripts'/'doc_sync.py'
        script.parent.mkdir(parents=True)
        script.write_bytes(SCRIPT.read_bytes())
        self.target.write_bytes(b'old\n')
        plan = self.root/'cli-plan.json'
        plan.write_text(json.dumps({'target': str(self.target), 'baseline_sha256': sync.digest(b'old\n'), 'edits': [{'old': 'old', 'new': 'new'}]}))
        command = [sys.executable, '-B', str(script), 'apply', '--project', str(self.project), '--plan', str(plan), '--output', 'summary']
        done = subprocess.run(command, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(done.returncode, 0, done.stderr)
        result = json.loads(done.stdout)
        self.assertTrue(result['verified'])
        self.assertNotIn('diff', result)
        self.assertIn('write', result['timings']['stages_ms'])
        stale = subprocess.run(command, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(stale.returncode, 1)
        failure = json.loads(stale.stderr)
        self.assertIn('Baseline changed', failure['message'])
        self.assertIn('read', failure['timings']['stages_ms'])
        self.assertEqual(self.target.read_bytes(), b'new\n')


if __name__ == '__main__':
    unittest.main()
