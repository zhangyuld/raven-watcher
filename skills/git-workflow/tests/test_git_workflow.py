"""Local-only behavioral tests with temporary Git repositories and bare remotes."""
from __future__ import annotations
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'scripts' / 'git_workflow.py'
SPEC = importlib.util.spec_from_file_location('git_workflow', SOURCE)
w = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = w
SPEC.loader.exec_module(w)


class GitTests(unittest.TestCase):
    """Inspect actual Git history, staging, recovery state and remote refs."""
    def setUp(self) -> None:
        """Initialize a local fixture and isolate preferences and checkpoints."""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.patcher = patch.object(w, 'DATA', self.root / 'data')
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        raven = patch.object(w, 'RAVEN_WORKSPACE', None)
        raven.start()
        self.addCleanup(raven.stop)
        self.remote = self.root / 'origin.git'
        self.git(self.root, 'init', '--bare', str(self.remote))
        self.project = self.root / 'project'
        self.git(self.root, 'init', '-b', 'main', str(self.project))
        self.identity(self.project)
        self.write('app.txt', 'base\n')
        self.write('generated.md', 'baseline\n')
        self.git(self.project, 'add', '.')
        self.git(self.project, 'commit', '-m', 'feat: initial')
        self.git(self.project, 'remote', 'add', 'origin', str(self.remote))
        self.git(self.project, 'push', '-u', 'origin', 'main')
        self.repo = w.Repo(self.project)

    def git(self, path: Path, *args: str) -> str:
        """Run fixture commands with global/system configuration disabled."""
        env = os.environ.copy()
        env.update({'GIT_TERMINAL_PROMPT': '0', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull})
        result = subprocess.run(['git', '-C', str(path), *args], capture_output=True, env=env)
        if result.returncode:
            raise AssertionError(result.stderr.decode('utf-8', 'replace'))
        return result.stdout.decode('utf-8', 'surrogateescape').strip()

    def identity(self, path: Path) -> None:
        """Use a test identity, no hooks/signing, and predictable line endings."""
        for key, value in {'user.name': 'Workflow Test', 'user.email': 'test@example.invalid', 'commit.gpgsign': 'false', 'core.autocrlf': 'false', 'core.hooksPath': str(self.root / 'no-hooks'), 'merge.ff': 'true'}.items():
            self.git(path, 'config', key, value)

    def write(self, name: str, content: str) -> None:
        """Write an isolated project file."""
        path = self.project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def remote_change(self, name: str = 'remote.txt') -> str:
        """Simulate another developer pushing an unseen update."""
        clone = self.root / 'other'
        self.git(self.root, 'clone', '-b', 'main', str(self.remote), str(clone))
        self.identity(clone)
        (clone / name).write_text('remote change\n', encoding='utf-8')
        self.git(clone, 'add', '--', name)
        self.git(clone, 'commit', '-m', 'fix: remote')
        self.git(clone, 'push', 'origin', 'main')
        return self.git(clone, 'rev-parse', 'HEAD')

    def branches(self, conflict: bool = False, divergent: bool = False) -> str:
        """Create target branches and a pinned feature source."""
        for branch in ('B', 'C'):
            self.git(self.project, 'switch', '-c', branch, 'main')
            if branch == 'C' and conflict:
                self.write('app.txt', 'C change\n')
                self.git(self.project, 'add', '--', 'app.txt')
                self.git(self.project, 'commit', '-m', 'fix: C')
            if branch == 'B' and divergent:
                self.write('b.txt', 'B only\n')
                self.git(self.project, 'add', '--', 'b.txt')
                self.git(self.project, 'commit', '-m', 'feat: B')
            self.git(self.project, 'push', '-u', 'origin', branch)
        self.git(self.project, 'switch', '-c', 'A', 'main')
        self.write('app.txt', 'A change\n')
        self.git(self.project, 'add', '--', 'app.txt')
        self.git(self.project, 'commit', '-m', 'feat: A')
        return self.repo.sha()

    def test_filter_before_add(self) -> None:
        """Excluded paths never enter add and their working content remains."""
        w.exclusion_change('add', 'generated.md', 'path', 'global', 'tracked-local')
        w.exclusion_change('add', 'new-generated.md', 'path', 'global')
        self.write('generated.md', 'changed\n')
        self.write('new-generated.md', 'new\n')
        self.write('app.txt', 'feature\n')
        original, calls = self.repo.git, []
        def observed(*args, **kwargs):
            """Capture actual staging commands."""
            if args[0] == 'add':
                calls.append(args)
            return original(*args, **kwargs)
        with patch.object(self.repo, 'git', side_effect=observed):
            result = w.commit(self.repo, 'feat: feature', True)
        self.assertEqual(result['included'], ['app.txt'])
        self.assertEqual(calls, [('add', '--', 'app.txt')])
        self.assertEqual(self.git(self.project, 'show', 'HEAD:generated.md'), 'baseline')
        self.assertEqual((self.project / 'generated.md').read_text(), 'changed\n')
        self.assertNotIn('new-generated.md', self.git(self.project, 'ls-files'))

    def test_prestaged_exclusion(self) -> None:
        """Pre-staged exclusions stop without adjusting index or working files."""
        w.exclusion_change('add', 'generated.md', 'path', 'global', 'tracked-local')
        self.write('generated.md', 'modified\n')
        self.write('app.txt', 'changed\n')
        self.git(self.project, 'add', '.')
        tree = self.git(self.project, 'write-tree')
        with self.assertRaises(w.WorkflowError) as error:
            w.commit(self.repo, 'fix: app')
        self.assertEqual(error.exception.step, 'excluded_staged')
        self.assertEqual(tree, self.git(self.project, 'write-tree'))
        self.assertEqual((self.project / 'generated.md').read_text(), 'modified\n')
        self.assertEqual(self.git(self.project, 'show', 'HEAD:generated.md'), 'baseline')

    def test_global_persistence_and_project_scope(self) -> None:
        """New instances and other projects inherit only global rules."""
        w.exclusion_change('add', 'generated.md', 'path', 'global', 'tracked-local')
        w.exclusion_change('add', 'private.txt', 'path', str(self.project))
        other_path = self.root / 'second'
        self.git(self.root, 'clone', '-b', 'main', str(self.remote), str(other_path))
        other = w.Repo(other_path)
        self.assertTrue(w.excluded(other, 'generated.md'))
        self.assertFalse(w.excluded(other, 'private.txt'))
        self.assertTrue(w.excluded(w.Repo(self.project), 'private.txt'))
        w.exclusion_change('add', 'generated.md', 'path', 'global', 'tracked-local')
        self.assertEqual(len(w.preferences()['exclusions']), 2)
        w.exclusion_change('remove', 'generated.md', 'path', 'global', 'tracked-local')
        self.assertFalse(w.excluded(other, 'generated.md'))

    def test_message_rejected_without_staging(self) -> None:
        """Invalid messages do not mutate the index."""
        self.write('app.txt', 'changed\n')
        for message in ('', 'update', 'fix:', 'feat: ', 'unknown: text'):
            with self.assertRaises(w.WorkflowError):
                w.commit(self.repo, message, True)
        self.assertEqual(self.repo.staged(), [])
        w.validate_message('feat(scope)!: valid')

    def test_fetch_blocks_unseen_updates_before_staging(self) -> None:
        """Fetch reveals remote changes before any add or commit."""
        remote = self.remote_change()
        self.write('app.txt', 'local\n')
        before = self.repo.sha()
        with self.assertRaises(w.WorkflowError) as error:
            w.commit(self.repo, 'feat: local', True)
        self.assertEqual(error.exception.step, 'remote_updates')
        self.assertEqual(self.repo.staged(), [])
        self.assertEqual(self.repo.sha(), before)
        self.assertEqual(self.repo.sha('refs/remotes/origin/main'), remote)

    def test_stash_sync_and_confirmation_not_reused(self) -> None:
        """Successful apply restores staging; every new sync needs confirmation."""
        self.remote_change()
        self.write('app.txt', 'local\n')
        self.git(self.project, 'add', '--', 'app.txt')
        with self.assertRaises(w.WorkflowError):
            w.sync_origin(self.repo, True, False)
        result = w.sync_origin(self.repo, True, True)
        self.assertTrue(result['stash_restored'])
        self.assertEqual(self.repo.staged(), ['app.txt'])
        self.assertEqual(self.repo.text('stash', 'list'), '')
        with self.assertRaises(w.WorkflowError):
            w.sync_origin(self.repo, True, False)

    def test_stash_conflict_keeps_recovery_point(self) -> None:
        """Restoration conflict retains the specific stash and actionable state."""
        self.remote_change('app.txt')
        self.write('app.txt', 'local edit\n')
        with self.assertRaises(w.WorkflowError) as error:
            w.sync_origin(self.repo, True, True)
        self.assertEqual(error.exception.step, 'restore')
        self.assertTrue(self.repo.text('stash', 'list'))
        self.assertTrue(error.exception.details['stash'])
        self.assertIn('app.txt', self.repo.conflicts())

    def test_soft_undo_preserves_content(self) -> None:
        """Unpublished tip removal retains staged and unstaged changes."""
        baseline = self.repo.sha()
        self.write('app.txt', 'new\n')
        result = w.commit(self.repo, 'feat: new', True)
        self.write('unstaged.txt', 'keep\n')
        w.soft_undo(self.repo, result['sha'], True)
        self.assertEqual(self.repo.sha(), baseline)
        self.assertEqual(self.repo.staged(), ['app.txt'])
        self.assertEqual((self.project / 'app.txt').read_text(), 'new\n')
        self.assertTrue((self.project / 'unstaged.txt').exists())

    def test_soft_undo_rejects_published_tip(self) -> None:
        """Published regular commits cannot be silently removed."""
        self.write('app.txt', 'published\n')
        result = w.commit(self.repo, 'fix: published', True)
        self.git(self.project, 'push', 'origin', 'main')
        with self.assertRaises(w.WorkflowError) as error:
            w.soft_undo(self.repo, result['sha'], True)
        self.assertEqual(error.exception.step, 'published')
        with self.assertRaises(w.WorkflowError):
            w.soft_undo(self.repo, '0' * 40, True)

    def test_merge_b_c_fast_forward(self) -> None:
        """Both target remotes get the same fixed source SHA."""
        sha = self.branches()
        result = w.start_merge(self.repo, 'A', ['B', 'C'], True)
        self.assertEqual(result['source_sha'], sha)
        for branch in ('B', 'C'):
            self.assertEqual(self.git(self.root, '--git-dir=' + str(self.remote), 'rev-parse', 'refs/heads/' + branch), sha)
        self.assertEqual(len(w.continue_merge(self.repo)['completed']), 2)

    def test_real_merge_message(self) -> None:
        """Non-fast-forward merges generate a typed subject."""
        self.branches(divergent=True)
        result = w.start_merge(self.repo, 'A', ['B'], True)
        self.assertEqual(result['completed'][0]['message'], 'chore(merge): merge A into B')
        self.assertEqual(len(self.repo.text('rev-list', '--parents', '-n', '1', 'HEAD').split()), 3)

    def test_conflict_pause_and_resume_without_replaying_b(self) -> None:
        """B succeeds; unresolved C stops; resolved C continues without redoing B."""
        sha = self.branches(conflict=True)
        with self.assertRaises(w.WorkflowError) as error:
            w.start_merge(self.repo, 'A', ['B', 'C'], True)
        self.assertEqual(error.exception.details['completed'][0]['branch'], 'B')
        with self.assertRaises(w.WorkflowError):
            w.continue_merge(self.repo)
        self.write('app.txt', 'resolved\n')
        self.git(self.project, 'add', '--', 'app.txt')
        result = w.continue_merge(self.repo)
        self.assertEqual([x['branch'] for x in result['completed']], ['B', 'C'])
        self.assertEqual(self.git(self.root, '--git-dir=' + str(self.remote), 'rev-parse', 'refs/heads/B'), sha)

    def test_staged_markers_block_resume(self) -> None:
        """Staging unresolved marker text does not count as conflict resolution."""
        self.branches(conflict=True)
        with self.assertRaises(w.WorkflowError):
            w.start_merge(self.repo, 'A', ['C'], True)
        self.git(self.project, 'add', '--', 'app.txt')
        with self.assertRaises(w.WorkflowError) as error:
            w.continue_merge(self.repo)
        self.assertEqual(error.exception.details['cause']['step'], 'markers')

    def test_gui_commit_not_repeated(self) -> None:
        """A user-created resolved merge commit resumes without another commit."""
        self.branches(conflict=True)
        with self.assertRaises(w.WorkflowError):
            w.start_merge(self.repo, 'A', ['C'], True)
        self.write('app.txt', 'resolved\n')
        self.git(self.project, 'add', '--', 'app.txt')
        self.git(self.project, 'commit', '-m', 'fix: resolve merge')
        head = self.repo.sha()
        result = w.continue_merge(self.repo)
        self.assertEqual(result['completed'][0]['sha'], head)

    def test_dirty_source_not_included(self) -> None:
        """A staged source change cannot silently participate in branch merge."""
        self.branches()
        self.write('app.txt', 'not committed\n')
        self.git(self.project, 'add', '--', 'app.txt')
        with self.assertRaises(w.WorkflowError) as error:
            w.start_merge(self.repo, 'A', ['B'], True)
        self.assertEqual(error.exception.step, 'source_dirty')

    def test_push_failure_checkpoint(self) -> None:
        """A failed B push pauses before C and retries only the recorded result."""
        self.branches()
        original = self.repo.git
        def reject(*args, **kwargs):
            """Simulate push rejection without accessing a real server."""
            if args[0] == 'push':
                raise w.WorkflowError('push rejected', 'push', '处理权限后继续')
            return original(*args, **kwargs)
        with patch.object(self.repo, 'git', side_effect=reject):
            with self.assertRaises(w.WorkflowError):
                w.start_merge(self.repo, 'A', ['B', 'C'], True)
        b_sha = self.repo.sha()
        self.assertEqual(self.repo.branch(), 'B')
        result = w.continue_merge(self.repo)
        self.assertEqual(result['completed'][0]['sha'], b_sha)
        self.assertEqual(len(result['completed']), 2)

    def test_upstream_second_confirmation(self) -> None:
        """Differently named upstream branch requires mapping confirmation."""
        upstream = self.root / 'upstream.git'
        self.git(self.root, 'clone', '--bare', str(self.project), str(upstream))
        self.git(self.root, '--git-dir=' + str(upstream), 'branch', 'master', 'main')
        self.git(self.project, 'remote', 'add', 'upstream', str(upstream))
        with self.assertRaises(w.WorkflowError) as error:
            w.upstream_sync(self.repo, 'master', True, False)
        self.assertEqual(error.exception.step, 'mapping_confirmation')
        self.assertFalse(w.upstream_sync(self.repo, 'master', True, True)['pushed'])

    def test_glob_directory_and_literal_filename(self) -> None:
        """Globs and directory rules leave pathspec-looking filenames literal."""
        w.exclusion_change('add', 'build', 'directory', 'global')
        w.exclusion_change('add', '**/*.generated.md', 'glob', 'global')
        self.assertTrue(w.excluded(self.repo, 'build/sub/file'))
        self.assertFalse(w.excluded(self.repo, 'builder/file'))
        self.assertTrue(w.excluded(self.repo, 'a.generated.md'))
        self.write('[notes].txt', 'literal\n')
        self.assertIn('[notes].txt', w.commit(self.repo, 'docs: literal', True)['included'])

    def test_excluded_only_no_commit(self) -> None:
        """An excluded-only update reports unchanged and keeps HEAD."""
        w.exclusion_change('add', 'generated.md', 'path', 'global', 'tracked-local')
        self.write('generated.md', 'changed\n')
        before = self.repo.sha()
        self.assertEqual(w.commit(self.repo, 'docs: generated', True)['status'], 'unchanged')
        self.assertEqual(before, self.repo.sha())

    def test_first_commit_excluded_new_file(self) -> None:
        """Unborn repo preserves excluded new files with explicit new-branch consent."""
        path = self.root / 'unborn'
        self.git(self.root, 'init', '-b', 'feature', str(path))
        self.identity(path)
        self.git(path, 'remote', 'add', 'origin', str(self.remote))
        (path / 'new.txt').write_text('new\n')
        (path / 'generated.md').write_text('excluded\n')
        self.git(path, 'add', '.')
        w.exclusion_change('add', 'generated.md', 'path', 'global', 'untracked')
        tree = self.git(path, 'write-tree')
        with self.assertRaises(w.WorkflowError) as error:
            w.commit(w.Repo(path), 'feat: first', True, True)
        self.assertEqual(error.exception.step, 'excluded_staged')
        self.assertEqual(tree, self.git(path, 'write-tree'))
        self.assertTrue((path / 'generated.md').exists())


    def test_gui_committed_markers_are_blocked(self) -> None:
        """A GUI commit that kept conflict markers must never reach push."""
        self.branches(conflict=True)
        remote_before = self.git(self.root, '--git-dir=' + str(self.remote), 'rev-parse', 'refs/heads/C')
        with self.assertRaises(w.WorkflowError):
            w.start_merge(self.repo, 'A', ['C'], True)
        self.git(self.project, 'add', '--', 'app.txt')
        self.git(self.project, 'commit', '-m', 'fix: unresolved markers')
        with self.assertRaises(w.WorkflowError) as error:
            w.continue_merge(self.repo)
        self.assertEqual(error.exception.details['cause']['step'], 'markers')
        self.assertEqual(self.git(self.root, '--git-dir=' + str(self.remote), 'rev-parse', 'refs/heads/C'), remote_before)

    def test_gui_extra_commit_changes_authorized_scope(self) -> None:
        """Additional commits after resolving a merge require renewed scope review."""
        self.branches(conflict=True)
        with self.assertRaises(w.WorkflowError):
            w.start_merge(self.repo, 'A', ['C'], True)
        self.write('app.txt', 'resolved\n')
        self.git(self.project, 'add', '--', 'app.txt')
        self.git(self.project, 'commit', '-m', 'fix: resolve')
        self.write('extra.txt', 'unrelated\n')
        self.git(self.project, 'add', '--', 'extra.txt')
        self.git(self.project, 'commit', '-m', 'feat: unrelated')
        with self.assertRaises(w.WorkflowError) as error:
            w.continue_merge(self.repo)
        self.assertEqual(error.exception.details['cause']['step'], 'resume_history')

    def test_staged_rename_exclusion_preserves_both_paths(self) -> None:
        """Excluding either end of a staged rename cannot commit half the rename."""
        w.exclusion_change('add', 'renamed.md', 'path', 'global', 'tracked-local')
        self.git(self.project, 'mv', 'generated.md', 'renamed.md')
        self.write('app.txt', 'changed\n')
        tree = self.git(self.project, 'write-tree')
        with self.assertRaises(w.WorkflowError) as error:
            w.commit(self.repo, 'fix: app', True)
        self.assertEqual(error.exception.step, 'excluded_staged')
        self.assertEqual(tree, self.git(self.project, 'write-tree'))
        self.assertEqual(self.git(self.project, 'show', 'HEAD:generated.md'), 'baseline')
        self.assertTrue((self.project / 'renamed.md').exists())
        self.assertFalse((self.project / 'generated.md').exists())

    def test_partial_staging_preserved_without_all(self) -> None:
        """A staged-only request keeps later unstaged changes outside the commit."""
        self.write('app.txt', 'staged\n')
        self.git(self.project, 'add', '--', 'app.txt')
        self.write('app.txt', 'unstaged\n')
        w.commit(self.repo, 'fix: staged only', False)
        self.assertEqual(self.git(self.project, 'show', 'HEAD:app.txt'), 'staged')
        self.assertEqual((self.project / 'app.txt').read_text(), 'unstaged\n')

    def test_unfinished_sync_not_overwritten(self) -> None:
        """A pending stash recovery remains discoverable when another sync is requested."""
        self.remote_change('app.txt')
        self.write('app.txt', 'local edit\n')
        with self.assertRaises(w.WorkflowError):
            w.sync_origin(self.repo, True, True)
        path = w.DATA / 'workflows' / (self.repo.key + '-sync.json')
        original = path.read_bytes()
        self.write('app.txt', 'resolved\n')
        self.git(self.project, 'add', '--', 'app.txt')
        with self.assertRaises(w.WorkflowError) as error:
            w.sync_origin(self.repo, True, True)
        self.assertEqual(error.exception.step, 'sync_checkpoint')
        self.assertEqual(path.read_bytes(), original)

    def test_fetch_failure_blocks_staging(self) -> None:
        """A failed network fetch cannot fall back to stale remote data."""
        self.write('app.txt', 'local\n')
        original = self.repo.git
        def failed_fetch(*args, **kwargs):
            """Simulate transport failure at fetch only."""
            if args[0] == 'fetch':
                raise w.WorkflowError('fetch unavailable', 'fetch', '检查网络后重试')
            return original(*args, **kwargs)
        with patch.object(self.repo, 'git', side_effect=failed_fetch):
            with self.assertRaises(w.WorkflowError):
                w.commit(self.repo, 'fix: local', True)
        self.assertEqual(self.repo.staged(), [])

    def test_diverged_sync_stops_before_stash(self) -> None:
        """Divergence requires a fresh human choice and never creates a hidden merge."""
        self.write('local.txt', 'local commit\n')
        w.commit(self.repo, 'feat: local', True)
        self.remote_change()
        self.write('app.txt', 'uncommitted\n')
        with self.assertRaises(w.WorkflowError) as error:
            w.sync_origin(self.repo, True, True)
        self.assertEqual(error.exception.step, 'diverged')
        self.assertEqual(self.repo.text('stash', 'list'), '')
        self.assertEqual(self.repo.operation(), None)

    def test_sync_finish_after_manual_conflict_resolution(self) -> None:
        """Explicit verified recovery drops only its saved stash and finalizes state."""
        self.remote_change('app.txt')
        self.write('app.txt', 'local edit\n')
        with self.assertRaises(w.WorkflowError):
            w.sync_origin(self.repo, True, True)
        self.write('app.txt', 'resolved\n')
        self.git(self.project, 'add', '--', 'app.txt')
        with self.assertRaises(w.WorkflowError):
            w.finish_sync(self.repo, True, False)
        result = w.finish_sync(self.repo, True, True)
        self.assertEqual(result['status'], 'synced')
        self.assertEqual(self.repo.text('stash', 'list'), '')
        self.assertEqual(self.repo.staged(), ['app.txt'])

    def test_upstream_conflict_resumes_with_pinned_source(self) -> None:
        """Main-repository conflicts use the same verified resume path as branch merges."""
        other = self.root / 'upstream-source'
        self.git(self.root, 'clone', '-b', 'main', str(self.remote), str(other))
        self.identity(other)
        (other / 'app.txt').write_text('upstream edit\n')
        self.git(other, 'add', '--', 'app.txt')
        self.git(other, 'commit', '-m', 'fix: upstream edit')
        upstream = self.root / 'upstream.git'
        self.git(self.root, 'clone', '--bare', str(other), str(upstream))
        self.write('app.txt', 'origin edit\n')
        w.commit(self.repo, 'fix: origin edit', True)
        self.git(self.project, 'push', 'origin', 'main')
        self.git(self.project, 'remote', 'add', 'upstream', str(upstream))
        with self.assertRaises(w.WorkflowError) as mismatch:
            w.upstream_sync(self.repo, 'main', True, False)
        self.assertEqual(mismatch.exception.step, 'mapping_confirmation')
        with self.assertRaises(w.WorkflowError) as conflict:
            w.upstream_sync(self.repo, 'main', True, True, allow_merge=True)
        self.assertEqual(conflict.exception.step, 'upstream_merge')
        self.write('app.txt', 'resolved\n')
        self.git(self.project, 'add', '--', 'app.txt')
        result = w.continue_merge(self.repo)
        self.assertFalse(result['completed'][0]['pushed'])
        self.assertEqual(result['completed'][0]['message'], 'chore(merge): merge upstream/main into main')

    def test_excluded_staged_marker_content_is_filtered(self) -> None:
        """Already staged excluded marker samples stop without an automatic restore."""
        w.exclusion_change('add', 'generated.md', 'path', 'global', 'tracked-local')
        self.write('generated.md', '<<<<<<< generated sample\n=======\n>>>>>>> sample\n')
        self.write('app.txt', 'valid\n')
        self.git(self.project, 'add', '.')
        tree = self.git(self.project, 'write-tree')
        with self.assertRaises(w.WorkflowError) as error:
            w.commit(self.repo, 'fix: valid app')
        self.assertEqual(error.exception.step, 'excluded_staged')
        self.assertEqual(tree, self.git(self.project, 'write-tree'))
        self.assertEqual(self.git(self.project, 'show', 'HEAD:generated.md'), 'baseline')
        self.assertIn('<<<<<<<', (self.project / 'generated.md').read_text())

    def test_corrupt_exclusions_are_not_reset(self) -> None:
        """Malformed persisted preferences cannot silently become an empty rule list."""
        w.DATA.mkdir(parents=True, exist_ok=True)
        path = w.DATA / 'exclusions.json'
        for text in ('"invalid"', '{"version":1,"exclusions":["invalid"]}'):
            path.write_text(text, encoding='utf-8')
            with self.assertRaises(w.WorkflowError):
                w.preferences()
            self.assertEqual(path.read_text(), text)

    def test_cli_success_and_error_outputs(self) -> None:
        """Installed-style invocation emits commit metadata and detailed failure context."""
        script = self.root / 'skill' / 'scripts' / 'git_workflow.py'
        script.parent.mkdir(parents=True)
        script.write_bytes(SOURCE.read_bytes())
        env = os.environ.copy()
        env['PYTHONUTF8'] = '1'
        bad = subprocess.run([sys.executable, '-B', str(script), 'commit', '--repo', str(self.project), '--message', 'invalid'], capture_output=True, text=True, encoding='utf-8', env=env)
        self.assertEqual(bad.returncode, 2)
        failure = w.json.loads(bad.stdout)
        self.assertEqual(failure['step'], 'message')
        self.assertEqual(failure['current']['branch'], 'main')
        self.assertTrue(failure['problem'])
        self.assertTrue(failure['advice'])
        self.assertIn('local_check', failure['timings']['stages_ms'])
        self.write('app.txt', 'CLI change\n')
        saved = subprocess.run([sys.executable, '-B', str(script), 'commit', '--repo', str(self.project), '--message', 'fix: CLI change', '--all'], capture_output=True, text=True, encoding='utf-8', env=env)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        result = w.json.loads(saved.stdout)
        self.assertEqual(result['status'], 'committed')
        self.assertEqual(result['message'], 'fix: CLI change')
        self.assertEqual(result['sha'], self.repo.sha())
        self.assertEqual(result['file_count'], 1)
        self.assertIn('commit_and_hooks', result['timings']['stages_ms'])
        self.assertGreater(result['timings']['git_commands'], 0)

    def test_commit_reads_preferences_once(self) -> None:
        """Many changed files share one validated configuration read per commit."""
        w.exclusion_change('add', 'generated', 'directory', 'global')
        for index in range(30):
            self.write(f'generated/{index}.txt', 'excluded\n')
        self.write('app.txt', 'allowed\n')
        with patch.object(w, 'preferences', wraps=w.preferences) as reader:
            result = w.commit(self.repo, 'fix: many files', True)
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(result['included'], ['app.txt'])
        self.assertEqual(len(result['excluded']), 30)
        self.assertEqual(set(result['timings']['stages_ms']), {'local_check', 'remote_check', 'filter_and_stage', 'conflict_check', 'commit_and_hooks', 'result'})
        self.assertEqual(set(result['timings']['fetch_ms']), {'origin'})

    def test_separate_commits_reload_rules_and_fetch(self) -> None:
        """No preference or remote freshness cache survives another operation."""
        self.write('app.txt', 'first\n')
        w.commit(self.repo, 'fix: first', True)
        w.exclusion_change('add', 'app.txt', 'path', 'global', 'tracked-local')
        self.write('app.txt', 'second\n')
        original, fetches = self.repo.git, []
        def observed(*args, **kwargs):
            """Count actual fetches in the second request."""
            if args[0] == 'fetch':
                fetches.append(args)
            return original(*args, **kwargs)
        with patch.object(self.repo, 'git', side_effect=observed):
            result = w.commit(self.repo, 'fix: second', True)
        self.assertEqual(fetches, [('fetch', 'origin')])
        self.assertEqual(result['status'], 'unchanged')
        self.assertEqual(result['excluded'], ['app.txt'])
        self.assertEqual(self.git(self.project, 'show', 'HEAD:app.txt'), 'first')

    def test_linked_worktree_operation_markers_are_not_shared(self) -> None:
        """Optimized marker reads remain local to each linked worktree and stay fresh."""
        linked = self.root / 'linked'
        self.git(self.project, 'worktree', 'add', '-b', 'side', str(linked))
        repo = w.Repo(linked)
        marker = repo.git_dir / 'MERGE_HEAD'
        marker.write_text(self.repo.sha() + '\n')
        self.assertEqual(repo.operation(), 'MERGE_HEAD')
        self.assertIsNone(self.repo.operation())
        marker.unlink()
        self.assertIsNone(repo.operation())

    def test_v1_rules_normalize_without_implicit_write(self) -> None:
        """Legacy rules keep path/scope and migrate to untracked only when requested."""
        w.DATA.mkdir(parents=True, exist_ok=True)
        old = {'version': 1, 'exclusions': [{'pattern': '.vscode/settings.json', 'match': 'path', 'scope': 'global'}]}
        path = w.DATA / 'exclusions.json'
        path.write_text(w.json.dumps(old))
        original = path.read_bytes()
        self.assertEqual(w.preferences()['exclusions'][0]['category'], 'untracked')
        self.assertEqual(path.read_bytes(), original)
        w.exclusion_change('migrate', None, 'path', 'global')
        self.assertEqual(w.json.loads(path.read_text())['version'], 2)
        self.assertEqual(w.preferences()['exclusions'][0]['scope'], 'global')

    def test_categories_do_not_cross_tracking_boundaries(self) -> None:
        """An untracked rule does not hide tracked edits, nor the reverse."""
        w.exclusion_change('add', 'generated.md', 'path', 'global', 'untracked')
        w.exclusion_change('add', 'brand-new.md', 'path', 'global', 'tracked-local')
        self.write('generated.md', 'tracked change\n')
        self.write('brand-new.md', 'new file\n')
        result = w.commit(self.repo, 'feat: boundaries', True)
        self.assertEqual(set(result['included']), {'generated.md', 'brand-new.md'})
        self.assertEqual(result['excluded'], [])

    def test_tracked_typings_filtered_before_add(self) -> None:
        """Tracked declaration changes are never added and remain local."""
        for name in ('components.d.ts', 'auto-imports.d.ts'):
            self.write(name, 'baseline\n')
        self.git(self.project, 'add', '--', 'components.d.ts', 'auto-imports.d.ts')
        self.git(self.project, 'commit', '-m', 'chore: declarations')
        for name in ('components.d.ts', 'auto-imports.d.ts'):
            w.exclusion_change('add', name, 'path', 'global', 'tracked-local')
            self.write(name, 'local generated\n')
        self.write('app.txt', 'allowed\n')
        original, adds = self.repo.git, []
        def observed(*args, **kwargs):
            """Capture staging and reject any automatic index restoration."""
            if args[0] in ('restore', 'reset', 'rm'):
                self.fail('Unexpected index restoration: '+str(args))
            if args[0] == 'add':
                adds.append(args)
            return original(*args, **kwargs)
        with patch.object(self.repo, 'git', side_effect=observed):
            result = w.commit(self.repo, 'fix: app', True)
        self.assertEqual(adds, [('add', '--', 'app.txt')])
        self.assertEqual(result['excluded_by_category']['tracked-local'], ['auto-imports.d.ts', 'components.d.ts'])
        self.assertEqual(self.git(self.project, 'show', 'HEAD:components.d.ts'), 'baseline')
        self.assertEqual((self.project/'components.d.ts').read_text(), 'local generated\n')

    def package_commit_script(self, script: str) -> None:
        """Declare a project entry without requiring an actual Node installation."""
        self.write('package.json', w.json.dumps({'scripts': {'commit': script}}))
        self.git(self.project, 'add', '--', 'package.json')
        self.git(self.project, 'commit', '-m', 'build: commit entry')

    def test_pnpm_preferred_and_message_uses_stdin(self) -> None:
        """Use the declared entry once and forward the message as stdin, not shell text."""
        self.package_commit_script('git commit')
        self.write('app.txt', 'pnpm edit\n')
        original, calls = w.subprocess.run, []
        def emulate(command, **kwargs):
            """Execute the stub pnpm script as a real Git commit in the fixture."""
            if command[0] == 'test-pnpm':
                calls.append(command)
                self.assertEqual(command[1:], ['run', 'commit', '-F', '-'])
                self.assertEqual(kwargs['input'], b'fix: pnpm edit')
                return original(['git', 'commit', '-F', '-'], **kwargs)
            return original(command, **kwargs)
        with patch.object(w.shutil, 'which', return_value='test-pnpm'), patch.object(w.subprocess, 'run', side_effect=emulate):
            result = w.commit(self.repo, 'fix: pnpm edit', True)
        self.assertEqual(result['commit_entry']['engine'], 'pnpm')
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.repo.text('log', '-1', '--format=%s'), 'fix: pnpm edit')

    def test_pnpm_missing_falls_back_with_reason(self) -> None:
        """Missing executable is detected before execution and reported with Git fallback."""
        self.package_commit_script('git commit')
        self.write('app.txt', 'fallback\n')
        with patch.object(w.shutil, 'which', return_value=None):
            result = w.commit(self.repo, 'fix: fallback', True)
        self.assertEqual(result['commit_entry']['engine'], 'git')
        self.assertIn('pnpm', result['commit_entry']['reason'])

    def test_interactive_pnpm_does_not_guess_or_stage(self) -> None:
        """A wizard requires an explicitly interactive terminal before staging."""
        self.package_commit_script('czg')
        self.write('app.txt', 'wizard\n')
        with patch.object(w.shutil, 'which', return_value='test-pnpm'):
            with self.assertRaises(w.WorkflowError) as error:
                w.commit(self.repo, 'fix: wizard', True)
        self.assertEqual(error.exception.step, 'pnpm_interactive')
        self.assertEqual(self.repo.staged(), [])

    def test_pnpm_restage_script_blocked(self) -> None:
        """A script that calls git add cannot bypass the exclusion filter."""
        self.package_commit_script('git add . && czg')
        self.write('app.txt', 'unsafe\n')
        with patch.object(w.shutil, 'which', return_value='test-pnpm'):
            with self.assertRaises(w.WorkflowError) as error:
                w.commit(self.repo, 'fix: unsafe', True)
        self.assertEqual(error.exception.step, 'pnpm_script_scope')
        self.assertEqual(self.repo.staged(), [])

    def test_pnpm_failure_after_commit_never_retries(self) -> None:
        """A failed post-step that already committed is reported with its actual SHA."""
        self.package_commit_script('git commit')
        self.write('app.txt', 'post failure\n')
        original, calls = w.subprocess.run, []
        def emulate(command, **kwargs):
            """Commit successfully, then simulate a failed pnpm lifecycle step."""
            if command[0] == 'test-pnpm':
                calls.append(command)
                done = original(['git', 'commit', '-F', '-'], **kwargs)
                return w.subprocess.CompletedProcess(command, 1, done.stdout, b'postcommit failed')
            return original(command, **kwargs)
        before = self.repo.sha()
        with patch.object(w.shutil, 'which', return_value='test-pnpm'), patch.object(w.subprocess, 'run', side_effect=emulate):
            with self.assertRaises(w.WorkflowError) as error:
                w.commit(self.repo, 'fix: post failure', True)
        self.assertEqual(error.exception.step, 'pnpm_commit')
        self.assertNotEqual(before, self.repo.sha())
        self.assertEqual(error.exception.details['after'], self.repo.sha())
        self.assertEqual(len(calls), 1)


    def test_pnpm_extra_files_block_success(self) -> None:
        """An opaque lifecycle tool cannot silently expand the requested file set."""
        self.package_commit_script('git commit')
        self.write('app.txt', 'wanted\n')
        original = w.subprocess.run
        def emulate(command, **kwargs):
            """Inject a lifecycle-created file before the commit."""
            if command[0] == 'test-pnpm':
                self.write('unexpected.txt', 'side effect\n')
                original(['git', '-C', str(self.project), 'add', '--', 'unexpected.txt'], check=True, capture_output=True)
                return original(['git', 'commit', '-F', '-'], **kwargs)
            return original(command, **kwargs)
        with patch.object(w.shutil, 'which', return_value='test-pnpm'), patch.object(w.subprocess, 'run', side_effect=emulate):
            with self.assertRaises(w.WorkflowError) as error:
                w.commit(self.repo, 'fix: wanted', True)
        self.assertEqual(error.exception.step, 'pnpm_scope')
        self.assertIn('unexpected.txt', error.exception.details['actual'])

    def test_pnpm_interactive_uses_verified_message(self) -> None:
        """An explicit TTY request can use the wizard and verify its resulting commit."""
        self.package_commit_script('czg')
        self.write('app.txt', 'interactive\n')
        original = w.subprocess.run
        class Terminal:
            """Minimal TTY marker; the fake pnpm executes the answered commit."""
            def isatty(self):
                return True
        def emulate(command, **kwargs):
            """Simulate wizard completion with the already approved subject."""
            if command[0] == 'test-pnpm':
                self.assertEqual(command[1:], ['run', 'commit'])
                return original(['git', '-C', str(self.project), 'commit', '-m', 'fix: interactive'], capture_output=True)
            return original(command, **kwargs)
        with patch.object(w.shutil, 'which', return_value='test-pnpm'), patch.object(w.sys, 'stdin', Terminal()), patch.object(w.subprocess, 'run', side_effect=emulate):
            result = w.commit(self.repo, 'fix: interactive', True, interactive=True)
        self.assertEqual(result['commit_entry']['engine'], 'pnpm')


    def observe_git(self, action):
        """Record Git commands around a real isolated operation."""
        calls = []
        original = self.repo.git
        def recorded(*args, **kwargs):
            calls.append(args)
            return original(*args, **kwargs)
        with patch.object(self.repo, 'git', side_effect=recorded):
            result = action()
        return result, calls

    def test_commit_order_fetch_add_commit_without_integration(self) -> None:
        """Ordinary commits check remote updates before staging and never integrate later."""
        self.write('app.txt', 'ordered\n')
        _, calls = self.observe_git(lambda: w.commit(self.repo, 'fix: ordered', True))
        names = [args[0] for args in calls]
        self.assertLess(names.index('fetch'), names.index('add'))
        self.assertLess(names.index('add'), names.index('commit'))
        self.assertNotIn('pull', names)
        self.assertNotIn('merge', names)
        self.assertNotIn('push', names)

    def test_push_after_remote_update_stops_without_merge(self) -> None:
        """New remote history after committing cannot trigger a repair merge or a push."""
        self.write('local.txt', 'local\n')
        result = w.commit(self.repo, 'fix: local', True)
        self.remote_change()
        calls = []
        original = self.repo.git
        def recorded(*args, **kwargs):
            calls.append(args)
            return original(*args, **kwargs)
        with patch.object(self.repo, 'git', side_effect=recorded):
            with self.assertRaises(w.WorkflowError) as error:
                w.publish(self.repo)
        self.assertEqual(error.exception.step, 'remote_updates')
        self.assertEqual(self.repo.sha(), result['sha'])
        self.assertFalse(any(args[0] in ('push','pull','merge','rebase','commit') for args in calls))

    def test_push_uses_fixed_sha_and_verifies_remote(self) -> None:
        """Publication gates before push, then uses the reviewed SHA instead of moving HEAD."""
        self.write('app.txt', 'published\n')
        sha = w.commit(self.repo, 'fix: published', True)['sha']
        result, calls = self.observe_git(lambda: w.publish(self.repo))
        names = [args[0] for args in calls]
        self.assertLess(names.index('fetch'), names.index('push'))
        self.assertLess(names.index('push'), names.index('ls-remote'))
        pushed = next(args for args in calls if args[0] == 'push')
        self.assertIn(sha+':refs/heads/main', pushed)
        self.assertTrue(result['remote_verified']['match'])

    def test_fetch_time_head_change_blocks_commit(self) -> None:
        """External HEAD movement during fetch cannot be followed by a stale commit."""
        self.write('app.txt', 'local\n')
        original = self.repo.git
        def race(*args, **kwargs):
            result = original(*args, **kwargs)
            if args[0] == 'fetch':
                self.git(self.project, 'commit', '--allow-empty', '-m', 'chore: external')
            return result
        with patch.object(self.repo, 'git', side_effect=race):
            with self.assertRaises(w.WorkflowError) as error:
                w.commit(self.repo, 'fix: local', True)
        self.assertEqual(error.exception.step, 'local_changed')
        self.assertEqual(self.repo.staged(), [])

    def test_stage_time_head_change_blocks_commit(self) -> None:
        """External commits after staging stop the authorized commit instead of extending scope."""
        self.write('app.txt', 'local\n')
        original = self.repo.git
        def race(*args, **kwargs):
            result = original(*args, **kwargs)
            if args[0] == 'add':
                self.git(self.project, 'commit', '-m', 'chore: external')
            return result
        with patch.object(self.repo, 'git', side_effect=race):
            with self.assertRaises(w.WorkflowError) as error:
                w.commit(self.repo, 'fix: local', True)
        self.assertEqual(error.exception.step, 'local_changed')
        self.assertEqual(self.repo.text('log','-1','--format=%s'), 'chore: external')

    def upstream_change(self) -> str:
        """Create an independent main-repository tip without changing origin."""
        other = self.root/'upstream-source'
        self.git(self.root, 'clone', '-b', 'main', str(self.remote), str(other))
        self.identity(other)
        (other/'upstream.txt').write_text('main repository\n')
        self.git(other, 'add', '--', 'upstream.txt')
        self.git(other, 'commit', '-m', 'fix: upstream')
        upstream = self.root/'upstream.git'
        self.git(self.root, 'clone', '--bare', str(other), str(upstream))
        self.git(self.project, 'remote', 'add', 'upstream', str(upstream))
        return self.git(other, 'rev-parse', 'HEAD')

    def test_push_includes_upstream_gate(self) -> None:
        """Independent push cannot ignore main-repository updates."""
        self.upstream_change()
        with self.assertRaises(w.WorkflowError) as error:
            w.publish(self.repo)
        self.assertEqual(error.exception.step, 'upstream_updates')

    def test_upstream_fast_forward_creates_no_merge_commit(self) -> None:
        """Default upstream sync moves to the existing tip without generating a merge message."""
        tip = self.upstream_change()
        result, calls = self.observe_git(lambda: w.upstream_sync(self.repo, 'main', True, False))
        self.assertEqual(result['mode'], 'fast_forward')
        self.assertEqual(self.repo.sha(), tip)
        self.assertIn(('merge','--ff-only',tip), calls)
        self.assertFalse(any(args[0] in ('commit','push','pull') for args in calls))

    def test_upstream_divergence_cannot_implicitly_merge(self) -> None:
        """Even mapping confirmation does not authorize a merge commit during ordinary sync."""
        self.write('local.txt', 'local\n')
        w.commit(self.repo, 'fix: local', True)
        self.git(self.project, 'push', 'origin', 'main')
        # Upstream must diverge from the pre-local origin, so build it off main's parent.
        self.upstream_change()
        source = self.root/'upstream-source'
        self.git(source, 'switch', '-c', 'diverged', 'HEAD~2')
        (source/'other.txt').write_text('independent\n')
        self.git(source,'add','--','other.txt')
        self.git(source,'commit','-m','fix: independent')
        self.git(source,'push',str(self.root/'upstream.git'),'HEAD:refs/heads/main','--force')
        before = self.repo.sha()
        with self.assertRaises(w.WorkflowError) as error:
            w.upstream_sync(self.repo,'main',True,True)
        self.assertEqual(error.exception.step,'upstream_diverged')
        self.assertEqual(self.repo.sha(),before)
        self.assertIsNone(self.repo.operation())

    def test_publish_fetch_failure_never_pushes(self) -> None:
        """A network failure cannot be bypassed using stale local tracking refs."""
        self.write('app.txt','local\n')
        w.commit(self.repo,'fix: local',True)
        original = self.repo.git
        def fail(*args, **kwargs):
            if args[0] == 'fetch':
                raise w.WorkflowError('fetch failed','fetch','检查网络')
            if args[0] == 'push':
                self.fail('Push executed after failed fetch')
            return original(*args, **kwargs)
        with patch.object(self.repo,'git',side_effect=fail):
            with self.assertRaises(w.WorkflowError):
                w.publish(self.repo)

    def test_pnpm_pull_wrapper_is_rejected(self) -> None:
        """Project commit entries cannot hide a pull that creates an automatic merge."""
        self.package_commit_script('git pull && git commit')
        self.write('app.txt','local\n')
        with patch.object(w.shutil,'which',return_value='test-pnpm'):
            with self.assertRaises(w.WorkflowError) as error:
                w.commit(self.repo,'fix: local',True)
        self.assertEqual(error.exception.step,'pnpm_script_scope')
        self.assertEqual(self.repo.staged(),[])


    def test_standalone_push_cli_uses_shared_gate(self) -> None:
        """The preset standalone entry can publish and then refuse later remote updates."""
        scripts = self.root/'skill'/'scripts'
        scripts.mkdir(parents=True)
        for name in ('git_workflow.py','git_push.py'):
            (scripts/name).write_bytes((SOURCE.parent/name).read_bytes())
        self.write('app.txt','CLI publish\n')
        sha = w.commit(self.repo,'fix: CLI publish',True)['sha']
        env = os.environ.copy()
        env.pop('RAVEN_WORKSPACE', None)
        env['PYTHONUTF8']='1'
        command=[sys.executable,'-B',str(scripts/'git_push.py'),'push','--repo',str(self.project)]
        done=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',env=env)
        self.assertEqual(done.returncode,0,done.stdout+done.stderr)
        result=w.json.loads(done.stdout)
        self.assertEqual(result['to_sha'],sha)
        self.assertTrue(result['remote_verified']['match'])
        self.remote_change()
        stopped=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',env=env)
        self.assertEqual(stopped.returncode,2,stopped.stdout+stopped.stderr)
        self.assertEqual(w.json.loads(stopped.stdout)['step'],'remote_updates')
        self.assertEqual(self.repo.sha(),sha)
        self.assertIsNone(self.repo.operation())

    def test_push_to_other_branch_requires_mapping_confirmation(self) -> None:
        """An explicit remote target cannot silently remap current local branch content."""
        self.git(self.project,'branch','B')
        self.git(self.project,'push','origin','B')
        with self.assertRaises(w.WorkflowError) as error:
            w.publish(self.repo,target='B')
        self.assertEqual(error.exception.step,'mapping_confirmation')

    def test_dry_run_does_not_create_remote_branch(self) -> None:
        """Dry-run checks all baselines but never publishes the pinned SHA."""
        self.git(self.project,'switch','-c','feature')
        result=w.publish(self.repo,allow_missing=True,dry_run=True)
        self.assertEqual(result['status'],'dry_run')
        self.assertEqual(self.git(self.project,'ls-remote','--heads','origin','refs/heads/feature'),'')

    def test_push_head_change_during_fetch_never_publishes(self) -> None:
        """A concurrent local commit during fetch cannot be included in the old request."""
        self.write('app.txt','local\n')
        w.commit(self.repo,'fix: local',True)
        original=self.repo.git
        def race(*args,**kwargs):
            result=original(*args,**kwargs)
            if args[0]=='fetch':
                self.git(self.project,'commit','--allow-empty','-m','chore: concurrent')
            if args[0]=='push':
                self.fail('Pushed after HEAD changed')
            return result
        with patch.object(self.repo,'git',side_effect=race):
            with self.assertRaises(w.WorkflowError) as error:
                w.publish(self.repo)
        self.assertEqual(error.exception.step,'local_changed')


    def test_interactive_commit_remote_advance_reports_existing_sha(self) -> None:
        """Remote updates during prompts stop publication and do not hide the created commit."""
        self.package_commit_script('czg')
        self.write('app.txt','interactive\n')
        original=w.subprocess.run
        class Terminal:
            def isatty(self):
                return True
        def emulate(command,**kwargs):
            if command[0]=='test-pnpm':
                done=original(['git','-C',str(self.project),'commit','-m','fix: interactive'],capture_output=True)
                self.remote_change()
                return done
            return original(command,**kwargs)
        with patch.object(w.shutil,'which',return_value='test-pnpm'), patch.object(w.sys,'stdin',Terminal()), patch.object(w.subprocess,'run',side_effect=emulate):
            with self.assertRaises(w.WorkflowError) as error:
                w.commit(self.repo,'fix: interactive',True,interactive=True)
        self.assertEqual(error.exception.step,'post_commit_remote')
        self.assertEqual(error.exception.details['created_sha'],self.repo.sha())
        self.assertEqual(self.repo.text('log','-1','--format=%s'),'fix: interactive')
        self.assertIsNone(self.repo.operation())

    def test_legacy_upstream_checkpoint_needs_merge_authorization(self) -> None:
        """Old sync checkpoints cannot silently generate a merge commit under new defaults."""
        state={'version':1,'kind':'upstream','repo':str(self.repo.root),'phase':'merging',
               'source':'upstream/main','source_sha':self.repo.sha(),'targets':['main'],
               'index':0,'completed':[],'target_before':self.repo.sha(),'push':False}
        w.atomic_json(w.checkpoint_path(self.repo),state)
        before=self.repo.sha()
        with self.assertRaises(w.WorkflowError) as error:
            w.continue_merge(self.repo)
        self.assertEqual(error.exception.step,'merge_confirmation')
        self.assertEqual(self.repo.sha(),before)


if __name__ == '__main__':
    unittest.main()
