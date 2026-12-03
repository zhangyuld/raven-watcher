#!/usr/bin/env python3
"""Guard Git commits and resumable merges with worktree-scoped checkpoints."""
from __future__ import annotations
import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, TypedDict

SKILL_DATA = Path(__file__).resolve().parent.parent / 'data'
RAVEN_WORKSPACE = os.environ.get('RAVEN_WORKSPACE')
DATA = Path(RAVEN_WORKSPACE) / 'git-workflow' if RAVEN_WORKSPACE else SKILL_DATA
MESSAGE = re.compile(r'^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([^\s()]+\))?!?: \S.*$')


class Exclusion(TypedDict):
    """Persisted rule with a global or canonical repository scope."""
    pattern: str
    match: str
    scope: str
    category: str


@dataclass(frozen=True)
class Change:
    """Porcelain status including both rename paths."""
    status: str
    path: str
    old_path: str | None = None


@dataclass(frozen=True)
class CommitRunner:
    """Resolved project commit entry without probing or installing dependencies."""
    engine: str
    command: list[str]
    interactive: bool = False
    reason: str = ''


@dataclass
class Timing:
    """Per-invocation measurements; never cache fetch results across requests."""
    started: float = field(default_factory=time.perf_counter)
    commands: int = 0
    git_seconds: float = 0.0
    stages: dict[str, float] = field(default_factory=dict)
    fetch_seconds: dict[str, float] = field(default_factory=dict)

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        """Include failed stages in elapsed measurements without swallowing errors."""
        start = time.perf_counter()
        try:
            yield
        finally:
            self.stages[name] = self.stages.get(name, 0.0) + time.perf_counter() - start

    def report(self) -> dict[str, Any]:
        """Describe script elapsed time, excluding model/tool/approval waiting."""
        return {'total_ms': round((time.perf_counter() - self.started) * 1000, 2),
                'git_commands': self.commands, 'git_ms': round(self.git_seconds * 1000, 2),
                'stages_ms': {key: round(value * 1000, 2) for key, value in self.stages.items()},
                'fetch_ms': {key: round(value * 1000, 2) for key, value in self.fetch_seconds.items()}}


class WorkflowError(Exception):
    """Failure with a stopped step and concrete recovery advice."""
    def __init__(self, message: str, step: str, advice: str, details: Any = None):
        """Attach diagnostic context to an interrupted operation."""
        super().__init__(message)
        self.step, self.advice, self.details = step, advice, details

    def result(self) -> dict[str, Any]:
        """Return the common actionable error format."""
        return {'status': 'needs_user', 'step': self.step, 'problem': str(self), 'advice': self.advice, 'details': self.details}


class Repo:
    """Run Git without a shell against a canonical worktree."""
    def __init__(self, path: str | Path):
        """Resolve the root, refusing relative paths and bare repositories."""
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            raise WorkflowError('仓库路径必须为绝对路径。', 'repository', '提供当前 worktree 的绝对路径。')
        self.timing = Timing()
        self.root = candidate.resolve()
        self.root = Path(self.text('rev-parse', '--show-toplevel')).resolve()
        self.git_dir = Path(self.text('rev-parse', '--absolute-git-dir')).resolve()
        self.key = hashlib.sha256(os.path.normcase(str(self.root)).encode()).hexdigest()

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
        """Use literal pathspecs and disable prompts while retaining stderr."""
        env = os.environ.copy()
        env.update({'GIT_TERMINAL_PROMPT': '0', 'GIT_LITERAL_PATHSPECS': '1'})
        started = time.perf_counter()
        self.timing.commands += 1
        try:
            result = subprocess.run(['git', '-C', str(self.root), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        finally:
            elapsed = time.perf_counter() - started
            self.timing.git_seconds += elapsed
            if args and args[0] == 'fetch':
                remote = args[1] if len(args) > 1 else 'default'
                self.timing.fetch_seconds[remote] = self.timing.fetch_seconds.get(remote, 0.0) + elapsed
        if check and result.returncode:
            diagnostic = result.stderr.decode('utf-8', 'replace').strip()
            diagnostic = re.sub(r'(https?://)[^/\s@]+@', r'\1[credentials]@', diagnostic)
            raise WorkflowError('Git 操作失败。', args[0], '根据 Git 报错处理后重新检查；不要跳过失败步骤。', diagnostic)
        return result

    def text(self, *args: str, check: bool = True) -> str:
        """Decode scalar output; filename lists use NUL-delimited parsing."""
        return self.git(*args, check=check).stdout.decode('utf-8', 'surrogateescape').strip()

    def branch(self) -> str:
        """Require a named local branch rather than detached HEAD."""
        value = self.text('symbolic-ref', '--quiet', '--short', 'HEAD', check=False)
        if not value:
            raise WorkflowError('当前处于 detached HEAD。', 'branch', '先切换或创建明确的本地分支。')
        return value

    def sha(self, ref: str = 'HEAD') -> str:
        """Resolve a commit from an internally validated reference."""
        return self.text('rev-parse', '--verify', ref + '^{commit}')

    def exists(self, ref: str) -> bool:
        """Check a fully qualified reference without creating branches."""
        return self.git('show-ref', '--verify', '--quiet', ref, check=False).returncode == 0

    def ancestor(self, old: str, new: str) -> bool:
        """Check fast-forward and publication relationships."""
        result = self.git('merge-base', '--is-ancestor', old, new, check=False)
        if result.returncode not in (0, 1):
            raise WorkflowError('无法比较提交关系。', 'ancestry', '检查引用存在且历史完整；浅克隆可能需要补全历史。')
        return result.returncode == 0

    def status(self) -> list[Change]:
        """Parse porcelain -z, preserving spaces and both rename/copy paths."""
        parts = self.git('status', '--porcelain=v1', '-z', '--untracked-files=all').stdout.split(b'\0')
        result: list[Change] = []
        index = 0
        while index < len(parts) and parts[index]:
            raw = parts[index].decode('utf-8', 'surrogateescape')
            status, path = raw[:2], raw[3:]
            old = None
            if 'R' in status or 'C' in status:
                index += 1
                old = parts[index].decode('utf-8', 'surrogateescape')
            result.append(Change(status, path, old))
            index += 1
        return result

    def staged(self) -> list[str]:
        """List staged paths without rename collapsing."""
        return [p.decode('utf-8', 'surrogateescape') for p in self.git('diff', '--cached', '--no-renames', '--name-only', '-z').stdout.split(b'\0') if p]

    def conflicts(self) -> list[str]:
        """Use index conflict stages as the authoritative unresolved-conflict gate."""
        return [p.decode('utf-8', 'surrogateescape') for p in self.git('diff', '--name-only', '--diff-filter=U', '-z').stdout.split(b'\0') if p]

    def operation(self) -> str | None:
        """Identify interrupted merge, rebase, cherry-pick or revert."""
        for name in ('MERGE_HEAD', 'rebase-merge', 'rebase-apply', 'CHERRY_PICK_HEAD', 'REVERT_HEAD'):
            # These operation markers belong to this worktree's git dir, not the common dir.
            if (self.git_dir / name).exists():
                return name
        return None

    def conflict_gate(self, base: str | None = None) -> None:
        """Reject unmerged index entries and newly introduced conflict marker lines."""
        unresolved = self.conflicts()
        if unresolved:
            raise WorkflowError('存在未解决冲突，禁止提交或推送。', 'conflict', '在 Git 面板解决列出的文件并暂存，随后说“继续”。', unresolved)
        diff_args = ['diff', '--no-ext-diff', '--no-textconv', '--unified=0']
        diff_args += [base, 'HEAD'] if base else ['--cached']
        diff = self.text(*diff_args)
        markers = [line[1:] for line in diff.splitlines() if line.startswith('+') and not line.startswith('+++') and re.match(r'^(<{7}|={7}|>{7}|\|{7})(\s|$)', line[1:])]
        if markers:
            raise WorkflowError('暂存内容新增了可疑冲突标记。', 'markers', '核对并移除标记；合法样例需人工审核，不能自动跳过。', markers)

    def idle(self, check_markers: bool = True) -> None:
        """Stop unrelated mutations during an unfinished Git operation."""
        if check_markers:
            self.conflict_gate()
        elif self.conflicts():
            raise WorkflowError('存在未解决冲突。', 'conflict', '先解决 index 冲突，不因排除配置绕过 Git 操作状态。', self.conflicts())
        operation = self.operation()
        if operation:
            raise WorkflowError('存在尚未完成的 Git 操作。', 'operation', '先完成或明确中止该操作。', operation)

    def fetch(self, remote: str = 'origin') -> list[str]:
        """Refresh origin and configured upstream, stopping if either fails."""
        remotes = self.text('remote').splitlines()
        if remote not in remotes:
            raise WorkflowError('未配置目标远程。', 'fetch', '确认实际远程名称，不创建或猜测远程。', remote)
        selected = [remote] + (['upstream'] if 'upstream' in remotes and remote != 'upstream' else [])
        for remote in selected:
            self.git('fetch', remote)
        return selected

    def comparison(self, branch: str, remote: str = 'origin', remote_branch: str | None = None) -> dict[str, Any]:
        """Distinguish missing remote branches from ahead/behind histories."""
        destination = remote_branch or branch
        ref = f'refs/remotes/{remote}/{destination}'
        if not self.exists(ref):
            return {'remote': remote, 'branch': destination, 'exists': False, 'ahead': None, 'behind': None}
        if not self.exists('HEAD'):
            return {'remote': remote, 'branch': destination, 'exists': True, 'ahead': 0, 'behind': int(self.text('rev-list', '--count', ref))}
        ahead, behind = map(int, self.text('rev-list', '--left-right', '--count', f'HEAD...{ref}').split())
        return {'remote': remote, 'branch': destination, 'exists': True, 'ahead': ahead, 'behind': behind}

    def assert_identity(self, branch: str, head: str | None) -> None:
        """Refuse external branch/HEAD changes instead of publishing a different commit."""
        current = {'branch': self.branch(), 'head': self.text('rev-parse', '--verify', 'HEAD', check=False) or None}
        if current != {'branch': branch, 'head': head}:
            raise WorkflowError('分支或 HEAD 在操作期间发生变化。', 'local_changed',
                                '核实外部 Git 面板操作后重新检查，不继续提交或推送。',
                                {'expected': {'branch': branch, 'head': head}, 'actual': current})

    def fresh_gate(self, allow_missing: bool = False, include_upstream: bool = True,
                   remote: str = 'origin', remote_branch: str | None = None,
                   check_tracking: bool = True) -> dict[str, Any]:
        """Fetch, then require every corresponding remote commit to be in local HEAD."""
        branch = self.branch()
        head = self.text('rev-parse', '--verify', 'HEAD', check=False) or None
        destination = branch_name(self, remote_branch or branch)
        remotes = self.fetch(remote)
        self.assert_identity(branch, head)
        tracking = self.text('for-each-ref', '--format=%(upstream:short)', 'refs/heads/' + branch)
        if check_tracking and tracking and tracking != remote + '/' + destination:
            raise WorkflowError('追踪映射与本次目标不同。', 'mapping', '确认实际映射，不自动修改追踪设置。',
                                {'tracking': tracking, 'expected': remote + '/' + destination})
        primary = self.comparison(branch, remote, destination)
        if not primary['exists'] and not allow_missing:
            raise WorkflowError('目标远程没有对应分支。', 'remote_branch', '首次提交或推送需明确允许新分支。', primary)
        if primary['behind']:
            raise WorkflowError('本地尚未包含最新远程提交，操作已停止。', 'remote_updates',
                                '每次重新选择：stash 后仅快进同步并恢复，或自行处理分叉；不自动 merge、rebase、提交或推送。', primary)
        upstream = None
        if 'upstream' in remotes and include_upstream:
            upstream = self.comparison(branch, 'upstream', destination)
            if not upstream['exists']:
                raise WorkflowError('upstream 对应分支不存在。', 'upstream_mapping', '确认主仓库分支映射后显式同步。', upstream)
            if upstream['behind']:
                raise WorkflowError('本地尚未包含主仓库更新。', 'upstream_updates',
                                    '先确认映射并执行仅快进同步；分叉必须重新确认处理方式，不自动生成 merge 提交。', upstream)
        self.assert_identity(branch, head)
        return {'branch': branch, 'head': head, 'target': primary,
                'origin': primary if remote == 'origin' else None, 'upstream': upstream, 'fetched': remotes}


def publish(repo: Repo, remote: str = 'origin', target: str | None = None,
            allow_missing: bool = False, dry_run: bool = False,
            force_with_lease: bool = False, confirmed: bool = False,
            expected_branch: str | None = None, expected_head: str | None = None) -> dict[str, Any]:
    """Fetch and gate every publication; push a pinned SHA without automatic integration."""
    repo.idle()
    branch, head = repo.branch(), repo.sha()
    if expected_branch is not None:
        repo.assert_identity(expected_branch, expected_head)
    destination = branch_name(repo, target or branch)
    if destination != branch and not confirmed:
        raise WorkflowError('目标远程分支与当前本地分支不同。', 'mapping_confirmation',
                            '本次确认来源与目标映射后使用 --branch 与 --confirmed，不猜测切分支。',
                            {'local': branch, 'target': destination})
    if force_with_lease and not confirmed:
        raise WorkflowError('本次 lease 推送尚未确认。', 'confirmation', '明确授权后才可使用 --force-with-lease --confirmed；仍不能绕过落后门禁。')
    baseline = repo.fresh_gate(allow_missing=allow_missing, remote=remote, remote_branch=destination,
                               check_tracking=(remote == 'origin' and destination == branch))
    repo.assert_identity(branch, head)
    comparison = baseline['target']
    ref = 'refs/remotes/' + remote + '/' + destination
    previous = repo.sha(ref) if comparison['exists'] else None
    if comparison['exists'] and not comparison['ahead']:
        return {'status': 'up_to_date', 'repo': str(repo.root), 'remote': remote, 'branch': destination,
                'sha': head, 'comparison': comparison, 'note': '已包含远程更新且没有领先提交，未推送。'}
    changes = repo.status()
    repo.idle()
    repo.assert_identity(branch, head)
    args = ['push']
    if dry_run:
        args.append('--dry-run')
    if force_with_lease:
        args.append('--force-with-lease=refs/heads/' + destination + ':' + (previous or ''))
    args += [remote, head + ':refs/heads/' + destination]
    repo.git(*args)
    live_result = repo.git('ls-remote', '--heads', remote, 'refs/heads/' + destination)
    live_text = live_result.stdout.decode('utf-8', 'surrogateescape').strip()
    live = live_text.split('\t')[0] if live_text else None
    verification = {'remote_sha': live, 'local_sha': head, 'match': live == head}
    if not dry_run and live != head:
        raise WorkflowError('推送后的远程 SHA 与固定来源不一致。', 'verify',
                            '重新核实远程状态；不重试提交、merge 或强推。', verification)
    dirty = [item.path for item in changes if item.status != '??']
    return {'status': 'dry_run' if dry_run else 'pushed', 'repo': str(repo.root), 'remote': remote,
            'branch': destination, 'from_sha': previous, 'to_sha': head, 'forced': force_with_lease,
            'range': (previous[:7] + '..' + head[:7]) if previous else head[:7],
            'remote_verified': verification, 'ahead': comparison['ahead'], 'behind': comparison['behind'],
            'uncommitted': dirty, 'baseline': baseline,
            'note': '仅发布固定 SHA，未提交的工作区内容保持原样。'}


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    """Persist preferences/checkpoints with a same-directory atomic replacement."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.git-workflow-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


@contextmanager
def lock(path: Path) -> Iterator[None]:
    """Serialize helper operations without automatically breaking stale locks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        stream = path.open('x', encoding='utf-8')
    except FileExistsError as exc:
        raise WorkflowError('存在运行锁。', 'lock', '检查是否仍有操作运行；仅在确认中断后删除锁。', str(path)) from exc
    try:
        with stream:
            stream.write(str(os.getpid()))
        yield
    finally:
        path.unlink(missing_ok=True)


def preferences() -> dict[str, Any]:
    """Normalize v1 rules to untracked without writing during ordinary commits."""
    path = DATA / 'exclusions.json'
    if RAVEN_WORKSPACE and not path.exists():
        path = SKILL_DATA / 'exclusions.json'
    if not path.exists():
        return {'version': 2, 'exclusions': []}
    result = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(result, dict) or result.get('version') not in (1, 2) or not isinstance(result.get('exclusions'), list):
        raise WorkflowError('排除配置损坏。', 'exclusions', '检查 data/exclusions.json，不静默重置记录。')
    normalized: list[Exclusion] = []
    for entry in result['exclusions']:
        keys = {'pattern', 'match', 'scope'} | ({'category'} if result['version'] == 2 else set())
        if not isinstance(entry, dict) or set(entry) != keys or entry['match'] not in ('path', 'directory', 'glob') or not all(isinstance(v, str) and v for v in entry.values()):
            raise WorkflowError('排除项无效。', 'exclusions', '使用 pattern/match/scope/category；保留原配置，不自动清空。')
        item = dict(entry, category=entry.get('category', 'untracked'))
        if item['category'] not in ('untracked', 'tracked-local'):
            raise WorkflowError('排除分类无效。', 'exclusions', 'category 必须为 untracked 或 tracked-local。')
        if item not in normalized:
            normalized.append(item)
    return {'version': 2, 'exclusions': normalized}


def is_tracked(change: Change) -> bool:
    """Classify committed lineage; staged new additions still use untracked rules."""
    return change.status != '??' and change.status[0] != 'A'


def excluded(repo: Repo, path: str, rules: list[Exclusion] | None = None, tracked: bool | None = None) -> bool:
    """Match a path and its tracking category without touching the index."""
    if tracked is None:
        changes = repo.status()
        match = next((item for item in changes if path in (item.path, item.old_path)), None)
        # Unchanged tracked paths may appear in rule inspection calls.
        tracked = is_tracked(match) if match else bool(repo.git('ls-files', '-z', '--', path).stdout)
    category = 'tracked-local' if tracked else 'untracked'
    for entry in (preferences()['exclusions'] if rules is None else rules):
        if entry['scope'] not in ('global', str(repo.root)) or entry['category'] != category:
            continue
        pattern = entry['pattern']
        if entry['match'] == 'path' and path == pattern:
            return True
        if entry['match'] == 'directory' and (path == pattern.rstrip('/') or path.startswith(pattern.rstrip('/') + '/')):
            return True
        if entry['match'] == 'glob' and (fnmatch.fnmatchcase(path, pattern) or (pattern.startswith('**/') and fnmatch.fnmatchcase(path, pattern[3:]))):
            return True
    return False


def exclusion_change(action: str, pattern: str | None, match: str, scope: str, category: str = 'untracked') -> dict[str, Any]:
    """Persist category-aware rules and explicitly migrate legacy configuration."""
    if category not in ('untracked', 'tracked-local'):
        raise WorkflowError('排除分类无效。', 'exclusions', '选择 untracked 或 tracked-local。')
    with lock(DATA / '.exclusions.lock'):
        value = preferences()
        if action == 'list':
            return {'status': 'ok', **value}
        if action == 'clear':
            value['exclusions'] = []
        elif action != 'migrate':
            if not pattern:
                raise WorkflowError('未提供排除路径。', 'exclusions', '提供仓库相对路径、目录或显式 glob。')
            normalized = pattern.replace('\\', '/').removeprefix('./').rstrip('/')
            if not normalized or normalized.startswith('/') or re.match(r'^[A-Za-z]:', normalized) or '..' in normalized.split('/'):
                raise WorkflowError('排除路径必须相对于仓库根目录。', 'exclusions', '不使用绝对路径或 ..。')
            if scope != 'global':
                scope = str(Repo(scope).root)
            rule: Exclusion = {'pattern': normalized, 'match': match, 'scope': scope, 'category': category}
            if action == 'add' and rule not in value['exclusions']:
                value['exclusions'].append(rule)
            if action == 'remove':
                value['exclusions'] = [entry for entry in value['exclusions'] if entry != rule]
        atomic_json(DATA / 'exclusions.json', value)
        return {'status': 'ok', 'action': action, **value}


def validate_message(message: str | None) -> None:
    """Reject missing/malformed Conventional Commit subjects before staging."""
    if not message or not MESSAGE.fullmatch(message.splitlines()[0]):
        raise WorkflowError('缺少合法 message，拒绝提交。', 'message', '提供例如 feat(user): 新增筛选、fix: 修复登录；类型与描述必须齐全。')


def filter_stage(repo: Repo, all_changes: bool, rules: list[Exclusion] | None = None) -> dict[str, Any]:
    """Filter before add; pre-staged exclusions stop without changing any index entries."""
    rules = preferences()['exclusions'] if rules is None else rules
    changes = repo.status()
    denied: set[str] = set()
    groups: dict[str, list[str]] = {'untracked': [], 'tracked-local': []}
    for change in changes:
        paths = [change.path] + ([change.old_path] if change.old_path else [])
        tracked = is_tracked(change)
        if any(excluded(repo, path, rules, tracked) for path in paths):
            denied.update(paths)
            groups['tracked-local' if tracked else 'untracked'].extend(paths)
    existing = repo.staged()
    blocked = sorted(set(existing) & denied)
    if blocked:
        raise WorkflowError('排除文件已在暂存区，提交已停止，暂存区未调整。', 'excluded_staged',
                            '请在 Git 面板取消这些文件的暂存后继续；不会自动 restore、reset 或 rm --cached。',
                            {'files': blocked, 'excluded_by_category': groups})
    to_stage: list[str] = []
    if all_changes:
        for change in changes:
            if change.path in denied:
                continue
            if change.status == '??' or change.status[1] != ' ':
                to_stage.append(change.path)
                if change.old_path:
                    to_stage.append(change.old_path)
        if to_stage:
            repo.git('add', '--', *dict.fromkeys(to_stage))
    remaining = repo.staged()
    # Re-read only mutable Git status; configuration remains one read per operation.
    current = repo.status()
    unsafe = []
    for change in current:
        paths = [change.path] + ([change.old_path] if change.old_path else [])
        if any(excluded(repo, path, rules, is_tracked(change)) for path in paths):
            unsafe.extend(path for path in paths if path in remaining)
    if unsafe:
        raise WorkflowError('暂存区在过滤期间出现排除文件。', 'excluded_staged', '检查同时操作的 Git 面板或脚本，人工取消排除文件暂存后再继续。', sorted(set(unsafe)))
    return {'included': remaining, 'excluded': sorted(denied),
            'excluded_by_category': {key: sorted(set(value)) for key, value in groups.items()}}


def select_commit_runner(repo: Repo) -> CommitRunner:
    """Prefer a declared pnpm commit script; never trial-run it to detect availability."""
    package = repo.root / 'package.json'
    if not package.exists():
        return CommitRunner('git', ['git', 'commit'], reason='仓库根目录没有 package.json。')
    data = json.loads(package.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or not isinstance(data.get('scripts', {}), dict):
        raise WorkflowError('package.json 的 scripts 格式无效。', 'commit_runner', '修复项目配置，不忽略损坏的提交入口。')
    scripts = data.get('scripts', {})
    script = scripts.get('commit')
    if not script:
        return CommitRunner('git', ['git', 'commit'], reason='项目未定义 scripts.commit。')
    if not isinstance(script, str):
        raise WorkflowError('scripts.commit 不是字符串。', 'commit_runner', '修复项目 commit 脚本。')
    executable = shutil.which('pnpm')
    if not executable:
        return CommitRunner('git', ['git', 'commit'], reason='PATH 中没有可用 pnpm；未自动安装。')
    for name in ('precommit', 'commit', 'postcommit'):
        command = scripts.get(name, '')
        if not isinstance(command, str):
            raise WorkflowError('提交生命周期脚本格式无效。', 'commit_runner', '检查 precommit/commit/postcommit 配置。', name)
        if re.search(r'\bgit\s+(?:add|pull|push|reset|switch|checkout|stash|merge|rebase)\b|\bgit\s+commit\s+(?:--all\b|-[A-Za-z]*a[A-Za-z]*\b)', command):
            raise WorkflowError('项目提交脚本包含自行暂存或其他 Git 写操作。', 'pnpm_script_scope',
                                '该脚本可能绕过排除规则或擅自推送；先检查并调整脚本，不自动执行或绕过。', {'script': name, 'command': command})
    # pnpm forwards arguments after the script name. Only bare git commit has a known -F contract.
    return CommitRunner('pnpm', [executable, 'run', 'commit'], interactive=not bool(re.fullmatch(r'git\s+commit', script.strip())))


def check_runner_interaction(runner: CommitRunner, interactive: bool) -> None:
    """Reject guessed prompt answers or non-TTY interaction before staging."""
    if runner.interactive and (not interactive or not sys.stdin.isatty()):
        raise WorkflowError('pnpm commit 使用交互式或自定义入口。', 'pnpm_interactive',
                            '通过交互终端运行原 commit 命令并加 --interactive；合并暂停则运行 resume --interactive。按照已确认 message 完成选择，不直接 pnpm commit 绕过过滤。',
                            {'engine': 'pnpm', 'command': runner.command})


def perform_commit(repo: Repo, message: str, runner: CommitRunner | None = None, interactive: bool = False, rules: list[Exclusion] | None = None, allowed_paths: list[str] | None = None) -> dict[str, str]:
    """Run the selected entry once and verify pnpm did not silently change commit scope."""
    runner = runner or select_commit_runner(repo)
    check_runner_interaction(runner, interactive)
    if runner.engine == 'git':
        repo.git('commit', '-m', message)
        return {'engine': 'git', 'reason': runner.reason}
    before = repo.text('rev-parse', '--verify', 'HEAD', check=False)
    branch = repo.branch()
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    # The message goes through stdin, not through a Windows .cmd command line.
    if runner.interactive:
        result = subprocess.run(runner.command, cwd=repo.root, env=env, stdin=sys.stdin, stdout=sys.stderr, stderr=sys.stderr)
        output = '交互输出已展示在终端。'
    else:
        result = subprocess.run([*runner.command, '-F', '-'], cwd=repo.root, env=env, input=message.encode('utf-8'), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        output = (result.stdout + result.stderr).decode('utf-8', 'replace')[-6000:]
    after = repo.text('rev-parse', '--verify', 'HEAD', check=False)
    details = {'engine': 'pnpm', 'exit_code': result.returncode, 'before': before, 'after': after, 'output': output}
    if result.returncode:
        raise WorkflowError('pnpm commit 失败，未自动切换其他提交入口。', 'pnpm_commit',
                            '先核对 HEAD：若已创建提交，不重复提交；检查依赖、提示或 hook 报错。', details)
    if not after or after == before:
        raise WorkflowError('pnpm commit 返回成功，但没有创建提交。', 'pnpm_no_commit', '检查脚本是否只生成 message 或取消了交互，不再补执行 git commit。', details)
    if repo.branch() != branch:
        raise WorkflowError('项目提交脚本切换了分支。', 'pnpm_scope', '核对本地提交和分支，禁止继续推送。', details)
    parents = repo.text('rev-list', '--parents', '-n', '1', 'HEAD').split()[1:]
    if allowed_paths is not None and before and len(parents) != 1:
        raise WorkflowError('普通提交入口意外创建了合并提交。', 'unexpected_merge', '核对实际 HEAD 和项目提交脚本，禁止继续推送；不自动回撤。', details)
    if (before and (not parents or parents[0] != before)) or (not before and parents):
        raise WorkflowError('pnpm commit 改写了既有历史。', 'pnpm_scope', '检查 amend/reset 等副作用，禁止自动重试或 push。', details)
    actual = repo.text('log', '-1', '--format=%s')
    validate_message(actual)
    if actual != message.splitlines()[0]:
        raise WorkflowError('实际 message 与已确认内容不同。', 'pnpm_message', '显示实际提交并确认处理；不静默 amend 或重试。', {**details, 'message': actual})
    rules = preferences()['exclusions'] if rules is None else rules
    raw = repo.git('diff-tree', '--root', '--no-commit-id', '--name-status', '--no-renames', '-r', '-z', 'HEAD').stdout.split(b'\0')
    unsafe = []
    committed_paths = []
    for index in range(0, len(raw) - 1, 2):
        status, path = raw[index].decode(), raw[index + 1].decode('utf-8', 'surrogateescape')
        committed_paths.append(path)
        if excluded(repo, path, rules, tracked=status != 'A'):
            unsafe.append(path)
    if unsafe:
        raise WorkflowError('项目脚本把排除文件带入了提交，禁止继续推送。', 'pnpm_scope',
                            '提交已经存在；先核对 SHA，明确选择 soft 回撤后修复脚本，不自动恢复或重复提交。', {**details, 'files': unsafe})
    if allowed_paths is not None and set(committed_paths) != set(allowed_paths):
        raise WorkflowError('pnpm commit 改变了已确认的提交文件范围。', 'pnpm_scope', '提交已经存在，核对实际文件后再决定回撤；不自动补提交或 push。', {**details, 'expected': allowed_paths, 'actual': committed_paths})
    if before:
        repo.conflict_gate(before)
    else:
        diff = repo.text('show', '--format=', '--no-ext-diff', '--no-textconv', '--unified=0', 'HEAD')
        if any(line.startswith('+') and re.match(r'^(<{7}|={7}|>{7}|\|{7})(\s|$)', line[1:]) for line in diff.splitlines()):
            raise WorkflowError('首次提交中存在新增冲突标记。', 'markers', '核对已创建提交，不推送或重试。', details)
    return {'engine': 'pnpm', 'reason': '优先使用项目 scripts.commit。'}


def commit(repo: Repo, message: str, all_changes: bool = False, allow_new: bool = False, interactive: bool = False) -> dict[str, Any]:
    """Run the complete commit path once, measuring checks, fetch, staging and hooks."""
    with repo.timing.stage('local_check'):
        validate_message(message)
        repo.idle(check_markers=False)
        runner = select_commit_runner(repo)
        check_runner_interaction(runner, interactive)
    with repo.timing.stage('remote_check'):
        baseline = repo.fresh_gate(allow_missing=allow_new)
    with repo.timing.stage('filter_and_stage'):
        rules = preferences()['exclusions']
        selection = filter_stage(repo, all_changes, rules)
    with repo.timing.stage('conflict_check'):
        repo.assert_identity(baseline['branch'], baseline['head'])
        repo.conflict_gate()
        # Recheck operation markers after staging; do not cache mutable index/HEAD state.
        operation = repo.operation()
        if operation:
            raise WorkflowError('暂存期间启动了其他 Git 操作。', 'operation', '先处理新操作，再重新提交。', operation)
    if not selection['included']:
        return {'status': 'unchanged', 'branch': baseline['branch'], 'message': message,
                'reason': '过滤后没有可提交内容。', **selection, 'timings': repo.timing.report()}
    with repo.timing.stage('commit_and_hooks'):
        entry = perform_commit(repo, message, runner, interactive, rules, selection['included'])
        if runner.interactive:
            # A wizard cannot atomically lock remote history; report an existing commit distinctly.
            try:
                repo.fresh_gate(allow_missing=allow_new)
            except WorkflowError as exc:
                raise WorkflowError('交互提交已创建，但远程复查未通过。', 'post_commit_remote',
                                    '保留当前提交并停止后续推送；本次重新选择处理方式，不自动 pull、merge、回撤或重提。',
                                    {'created_sha': repo.sha(), 'cause': exc.result()}) from exc
    with repo.timing.stage('result'):
        sha = repo.sha()
        branch = repo.branch()
    return {'status': 'committed', 'branch': branch, 'sha': sha, 'message': message,
            'file_count': len(selection['included']), 'baseline': baseline, 'commit_entry': entry, **selection,
            'timings': repo.timing.report()}


def stash_create(repo: Repo, label: str) -> str | None:
    """Save tracked/index/untracked changes and pin the exact new stash ID."""
    if not repo.status():
        return None
    before = repo.text('rev-parse', '--verify', 'refs/stash', check=False)
    repo.git('stash', 'push', '--include-untracked', '-m', label)
    after = repo.text('rev-parse', '--verify', 'refs/stash')
    if before == after or repo.status():
        raise WorkflowError('stash 未完整保存工作区。', 'stash', '检查未跟踪目录或子模块，不继续同步。', {'stash': after, 'label': label})
    return after


def stash_drop(repo: Repo, sha: str) -> None:
    """Locate the exact stash before dropping rather than assuming stash@{0}."""
    for line in repo.text('stash', 'list', '--format=%H %gd').splitlines():
        saved, ref = line.split(' ', 1)
        if saved == sha:
            repo.git('stash', 'drop', ref)
            return
    raise WorkflowError('原 stash 已不在列表中。', 'stash_drop', '确认是否已处理，不删除其他 stash。', sha)


def sync_origin(repo: Repo, use_stash: bool, confirmed: bool) -> dict[str, Any]:
    """Run only this invocation's explicitly confirmed fast-forward synchronization."""
    if not confirmed:
        raise WorkflowError('本次同步尚未确认。', 'confirmation', '每次发现更新均重新询问，确认后传入 --confirmed。')
    repo.idle()
    path = DATA / 'workflows' / (repo.key + '-sync.json')
    if path.exists():
        previous = json.loads(path.read_text(encoding='utf-8'))
        if previous.get('phase') != 'done':
            raise WorkflowError('先前同步尚未恢复完成。', 'sync_checkpoint', '核对原 stash 并完成人工恢复，标记原检查点 done 后再启动新同步。', previous)
    branch = repo.branch()
    initial_head = repo.sha()
    repo.fetch()
    repo.assert_identity(branch, initial_head)
    comparison = repo.comparison(branch)
    if not comparison['exists']:
        raise WorkflowError('origin 同名分支不存在。', 'mapping', '确认远程映射后手动同步。', comparison)
    if comparison['ahead'] and comparison['behind']:
        raise WorkflowError('本地与远程已分叉，不能快进。', 'diverged', '本次选择 soft 回撤、rebase 或人工方案，不自动 merge 后 push。', comparison)
    if not comparison['behind']:
        return {'status': 'unchanged', 'branch': branch, 'reason': '没有遗漏 origin 更新。', 'comparison': comparison}
    if repo.status() and not use_stash:
        raise WorkflowError('工作区有未保存变更。', 'dirty', '本次明确选择 --stash 保存后同步，或自行处理。')
    state: dict[str, Any] = {'id': uuid.uuid4().hex, 'kind': 'sync', 'repo': str(repo.root), 'branch': branch, 'before': repo.sha(), 'phase': 'prepare', 'stash': None}
    path = DATA / 'workflows' / (repo.key + '-sync.json')
    atomic_json(path, state)
    state['stash'] = stash_create(repo, 'git-workflow-sync-' + state['id']) if use_stash else None
    state['phase'] = 'pull'
    atomic_json(path, state)
    try:
        repo.assert_identity(branch, state['before'])
        repo.git('pull', '--ff-only', 'origin', 'refs/heads/' + branch)
        state['phase'] = 'restore'
        atomic_json(path, state)
        if state['stash']:
            repo.git('stash', 'apply', '--index', state['stash'])
            repo.conflict_gate()
            stash_drop(repo, state['stash'])
        state['phase'] = 'done'
        atomic_json(path, state)
        return {'status': 'synced', 'branch': branch, 'sha': repo.sha(), 'stash_restored': bool(state['stash']), 'checkpoint': str(path), 'next': '重新执行提交检查；本次选择不成为下次默认。'}
    except WorkflowError as exc:
        state['error'] = exc.result()
        atomic_json(path, state)
        raise WorkflowError('同步或 stash 恢复中断。', state['phase'], '核对 checkpoint 和指定 stash；解决冲突后不重复 apply 已部分恢复的 stash。', {'stash': state['stash'], 'checkpoint': str(path), 'cause': exc.result()}) from exc


def finish_sync(repo: Repo, confirmed: bool, restored: bool) -> dict[str, Any]:
    """Finalize only a user-verified manual stash recovery, preserving exact identity."""
    if not confirmed or not restored:
        raise WorkflowError('尚未确认同步及 stash 内容已恢复。', 'confirmation', '核对原 stash 内容并确认恢复完整，再使用 --confirmed --restored。')
    repo.idle()
    path = DATA / 'workflows' / (repo.key + '-sync.json')
    if not path.exists():
        raise WorkflowError('没有原同步记录。', 'sync_checkpoint', '核实实际操作，不猜测 stash。')
    state = json.loads(path.read_text(encoding='utf-8'))
    if state['repo'] != str(repo.root) or state['branch'] != repo.branch():
        raise WorkflowError('当前仓库/分支与同步记录不同。', 'sync_checkpoint', '回到原分支并核对恢复内容。')
    if state['phase'] == 'done':
        return {'status': 'unchanged', 'branch': repo.branch(), 'reason': '原同步已经完成。'}
    repo.fetch()
    comparison = repo.comparison(repo.branch())
    if not comparison['exists'] or comparison['behind']:
        raise WorkflowError('远程更新仍未同步。', 'remote_updates', '处理本轮远程更新后再确认恢复结束。', comparison)
    stash = state.get('stash')
    if stash and any(line.split(' ', 1)[0] == stash for line in repo.text('stash', 'list', '--format=%H %gd').splitlines()):
        stash_drop(repo, stash)
    state['phase'] = 'done'
    state['manual_recovery'] = True
    state.pop('error', None)
    atomic_json(path, state)
    return {'status': 'synced', 'branch': repo.branch(), 'sha': repo.sha(), 'checkpoint': str(path), 'stash_restored': bool(stash), 'next': '重新检查并提交；未保存未来同步选择。'}

def branch_name(repo: Repo, value: str) -> str:
    """Validate literal branch names, rejecting option/revision shortcuts."""
    if value.startswith('-') or value.startswith('@') or repo.git('check-ref-format', '--branch', value, check=False).returncode:
        raise WorkflowError('分支名称无效。', 'branch_name', '使用明确的分支名，不使用 revision 表达式。', value)
    return value


def soft_undo(repo: Repo, expected: str, confirmed: bool) -> dict[str, Any]:
    """Undo one selected unpublished tip while preserving index and worktree."""
    if not confirmed:
        raise WorkflowError('尚未确认本次回撤。', 'confirmation', '确认待撤销 HEAD SHA 后传入 --confirmed。')
    repo.idle()
    repo.fetch()
    head = repo.sha()
    if expected != head:
        raise WorkflowError('HEAD 已改变，拒绝回撤其他提交。', 'undo', '重新查看日志并确认当前待撤销提交。', {'expected': expected, 'current': head})
    parents = repo.text('rev-list', '--parents', '-n', '1', 'HEAD').split()[1:]
    if len(parents) != 1:
        raise WorkflowError('当前不是普通单父提交。', 'undo', '初始或合并提交需人工确认回撤点，不能直接 HEAD~1。')
    refs = repo.text('for-each-ref', '--format=%(refname)', 'refs/remotes').splitlines()
    published = [ref for ref in refs if repo.ancestor(head, ref)]
    if published:
        raise WorkflowError('提交已在已知远程历史中。', 'published', '确认是否改用 revert，不自动强推已发布历史。', published)
    record = {'id': uuid.uuid4().hex, 'repo': str(repo.root), 'branch': repo.branch(), 'before': head, 'after': parents[0], 'operation': 'soft_undo', 'created_at': datetime.now(timezone.utc).isoformat()}
    atomic_json(DATA / 'workflows' / (repo.key + '-undo.json'), record)
    repo.git('reset', '--soft', parents[0])
    return {'status': 'undone', **record, 'next': '修改保留；重新选择同步方式，再提交。'}


def upstream_sync(repo: Repo, remote_branch: str, confirmed: bool, mapping_confirmed: bool, allow_merge: bool = False) -> dict[str, Any]:
    """Merge selected upstream history only after mapping and ancestry review."""
    if not confirmed:
        raise WorkflowError('主仓库同步需本次确认。', 'confirmation', '查看映射及差异后传入 --confirmed。')
    repo.idle()
    if repo.status():
        raise WorkflowError('同步主仓库前工作区不干净。', 'dirty', '先提交或明确 stash 当前修改。')
    branch = repo.branch()
    initial_head = repo.sha()
    branch_name(repo, remote_branch)
    if 'upstream' not in repo.fetch():
        raise WorkflowError('未配置 upstream。', 'upstream', '用户提供主仓库地址后配置，不猜测地址。')
    repo.assert_identity(branch, initial_head)
    origin_ref = 'refs/remotes/origin/' + branch
    upstream_ref = 'refs/remotes/upstream/' + remote_branch
    if not repo.exists(upstream_ref):
        raise WorkflowError('主仓库目标分支不存在。', 'mapping', '确认正确 upstream 分支。', remote_branch)
    if repo.exists(origin_ref) and not repo.ancestor(origin_ref, 'HEAD'):
        raise WorkflowError('尚未同步 origin 更新。', 'origin_updates', '先按本次选择处理 origin 更新。')
    mismatch = branch != remote_branch or not repo.exists(origin_ref)
    if repo.exists(origin_ref):
        mismatch = mismatch or not (repo.ancestor(origin_ref, upstream_ref) or repo.ancestor(upstream_ref, origin_ref))
    if mismatch and not mapping_confirmed:
        raise WorkflowError('origin/upstream 映射或历史不一致，需要二次确认。', 'mapping_confirmation', '列出差异，用户确认后传入 --mapping-confirmed。', {'origin': origin_ref, 'upstream': upstream_ref})
    path = checkpoint_path(repo)
    if path.exists() and json.loads(path.read_text(encoding='utf-8')).get('phase') != 'done':
        raise WorkflowError('已有其他未完成合并。', 'checkpoint', '先处理原流程，不能覆盖恢复记录。')
    before_head = initial_head
    if repo.ancestor(upstream_ref, before_head):
        return {'status': 'unchanged', 'branch': branch, 'sha': before_head, 'pushed': False,
                'reason': '本地已包含指定主仓库分支的全部提交。'}
    if not allow_merge:
        if not repo.ancestor(before_head, upstream_ref):
            raise WorkflowError('主仓库与本地已分叉，默认同步不创建合并提交。', 'upstream_diverged',
                                '本次明确选择处理方式；只有显式要求业务合并时才使用 --allow-merge --confirmed。')
        repo.assert_identity(branch, before_head)
        tip = repo.sha(upstream_ref)
        repo.git('merge', '--ff-only', tip)
        repo.assert_identity(branch, tip)
        return {'status': 'synced', 'branch': branch, 'sha': repo.sha(), 'pushed': False, 'mode': 'fast_forward'}
    path = checkpoint_path(repo)
    if path.exists() and json.loads(path.read_text(encoding='utf-8')).get('phase') != 'done':
        raise WorkflowError('已有其他未完成合并。', 'checkpoint', '先处理原流程，不能覆盖恢复记录。')
    state: dict[str, Any] = {'version': 1, 'id': uuid.uuid4().hex, 'kind': 'upstream', 'merge_authorized': True, 'repo': str(repo.root), 'source': 'upstream/' + remote_branch, 'source_sha': repo.sha(upstream_ref), 'targets': [branch], 'index': 0, 'completed': [], 'start_branch': branch, 'push': False, 'phase': 'merging', 'target_before': repo.sha(), 'allow_missing_origin': not repo.exists(origin_ref)}
    atomic_json(path, state)
    try:
        repo.assert_identity(branch, before_head)
        repo.git('merge', '--no-commit', state['source_sha'])
    except WorkflowError as exc:
        state['error'] = exc.result()
        atomic_json(path, state)
        raise WorkflowError('主仓库合并已暂停。', 'upstream_merge', '在面板解决并暂存，再运行 resume；不重新启动 upstream-sync。', {'branch': branch, 'source_sha': state['source_sha'], 'checkpoint': str(path), 'conflicts': repo.conflicts(), 'cause': exc.result()}) from exc
    result = continue_merge(repo)
    result.update({'status': 'synced', 'branch': branch, 'sha': repo.sha(), 'message': repo.text('log', '-1', '--format=%s'), 'pushed': False})
    return result


def merge_fresh_gate(repo: Repo, state: dict[str, Any]) -> dict[str, Any]:
    """Re-fetch a pinned merge plan, including explicitly mapped upstream history."""
    upstream = state.get('kind') == 'upstream'
    result = repo.fresh_gate(allow_missing=bool(state.get('allow_missing_origin')), include_upstream=not upstream)
    if upstream and repo.sha('refs/remotes/' + state['source']) != state['source_sha']:
        raise WorkflowError('主仓库在合并期间又有更新。', 'upstream_changed', '重新确认新的来源范围，不能把旧基线当作最新同步。')
    return result

def checkpoint_path(repo: Repo) -> Path:
    """Scope resumable merges to canonical worktrees, including linked worktrees."""
    return DATA / 'workflows' / (repo.key + '-merge.json')


def start_merge(repo: Repo, source: str, targets: list[str], push: bool) -> dict[str, Any]:
    """Pin committed source history and save the plan before switching branches."""
    repo.idle()
    if repo.status():
        raise WorkflowError('合并前有未提交变更。', 'source_dirty', '包含修改则先提交，仅保存则明确 stash；暂存区和 stash 不参与分支 merge。', [change.path for change in repo.status()])
    source = branch_name(repo, source)
    targets = list(dict.fromkeys(branch_name(repo, value) for value in targets))
    if not targets or source in targets:
        raise WorkflowError('来源与目标无效。', 'merge_plan', '至少一个目标，且不能包含来源分支。')
    if not repo.exists('refs/heads/' + source):
        raise WorkflowError('本地来源分支不存在。', 'source', '确认来源分支及已提交内容。')
    repo.fetch()
    source_remote = 'refs/remotes/origin/' + source
    if repo.exists(source_remote) and not repo.ancestor(source_remote, 'refs/heads/' + source):
        raise WorkflowError('来源分支遗漏 origin 更新。', 'source_updates', '本次确认要先同步来源还是仅选取明确提交；不静默遗漏线上来源内容。')
    path = checkpoint_path(repo)
    if path.exists():
        previous = json.loads(path.read_text(encoding='utf-8'))
        if previous['phase'] != 'done':
            raise WorkflowError('还有未完成的合并。', 'checkpoint', '先恢复现有流程，或明确终止并保留已完成部分。', previous)
    state: dict[str, Any] = {'version': 1, 'id': uuid.uuid4().hex, 'repo': str(repo.root), 'source': source, 'source_sha': repo.sha('refs/heads/' + source), 'targets': targets, 'index': 0, 'completed': [], 'start_branch': repo.branch(), 'push': push, 'phase': 'next'}
    atomic_json(path, state)
    return continue_merge(repo)


def continue_merge(repo: Repo, interactive: bool = False, allow_merge: bool = False, confirmed: bool = False) -> dict[str, Any]:
    """Resume the recorded target without blindly replaying completed merges/pushes."""
    path = checkpoint_path(repo)
    if not path.exists():
        raise WorkflowError('没有合并检查点。', 'resume', '先创建明确的 A → B/C 合并计划。')
    state = json.loads(path.read_text(encoding='utf-8'))
    if state.get('repo') != str(repo.root) or state.get('version') != 1:
        raise WorkflowError('检查点与 worktree 不匹配。', 'checkpoint', '回到原 worktree，不跨项目复用。')
    if state.get('kind') == 'upstream' and not state.get('merge_authorized') and state['phase'] != 'done':
        if not (allow_merge and confirmed):
            raise WorkflowError('旧主仓库检查点没有本次合并授权。', 'merge_confirmation',
                                '核对现场；明确同意产生合并提交时才使用 resume --allow-merge --confirmed。')
        state['merge_authorized'] = True
        atomic_json(path, state)
    try:
        while state['index'] < len(state['targets']):
            target = state['targets'][state['index']]
            if state['phase'] == 'next':
                repo.idle()
                if repo.status():
                    raise WorkflowError('工作区不干净。', 'dirty', '先保存当前修改，再继续切分支。')
                repo.fetch()
                if not repo.exists('refs/heads/' + target):
                    if not repo.exists('refs/remotes/origin/' + target):
                        raise WorkflowError('目标本地和 origin 分支均不存在。', 'target', '确认目标名称，不创建空分支。', target)
                    repo.git('switch', '--track', '-c', target, 'origin/' + target)
                else:
                    repo.git('switch', target)
                repo.fresh_gate()
                state['target_before'] = repo.sha()
                state['phase'] = 'merging'
                atomic_json(path, state)
                repo.git('merge', '--no-commit', state['source_sha'])
            if state['phase'] == 'merging':
                if repo.branch() != target:
                    raise WorkflowError('当前分支不是暂停目标。', 'resume_branch', '回到记录的目标分支，不自动切走冲突现场。', target)
                repo.conflict_gate()
                operation = repo.operation()
                if operation == 'MERGE_HEAD':
                    if repo.sha('MERGE_HEAD') != state['source_sha']:
                        raise WorkflowError('合并来源与记录不同。', 'resume_source', '检查手工操作，不继续其他 merge。')
                    merge_fresh_gate(repo, state)
                    repo.assert_identity(target, state['target_before'])
                    perform_commit(repo, f'chore(merge): merge {state["source"]} into {target}', interactive=interactive)
                elif operation:
                    raise WorkflowError('用户启动了其他 Git 操作。', 'resume_operation', '先处理操作再核实检查点。', operation)
                head = repo.sha()
                if not repo.ancestor(state['source_sha'], head) or not repo.ancestor(state['target_before'], head):
                    raise WorkflowError('当前历史未包含来源或目标基线。', 'resume_history', '可能已中止 merge；检查日志后决定恢复。')
                if head not in (state['source_sha'], state['target_before']):
                    parents = repo.text('rev-list', '--parents', '-n', '1', 'HEAD').split()[1:]
                    if parents != [state['target_before'], state['source_sha']]:
                        raise WorkflowError('面板提交关系与预期合并不同。', 'resume_history', '核实新增或替换的提交范围，不按旧授权推送。', parents)
                    validate_message(repo.text('log', '-1', '--format=%s'))
                repo.conflict_gate(state['target_before'])
                if repo.status():
                    raise WorkflowError('合并后仍有未提交变更。', 'resume_dirty', '核实是否为冲突处理遗漏，不推送或处理下一分支。')
                state['result_sha'] = head
                state['phase'] = 'push'
                atomic_json(path, state)
            if state['phase'] == 'push':
                if repo.branch() != target or repo.sha() != state['result_sha']:
                    raise WorkflowError('待推送分支或提交已改变。', 'push_checkpoint', '核实新增提交范围，不用旧授权推送不同结果。')
                repo.idle()
                if repo.status():
                    raise WorkflowError('推送前出现新变更。', 'push_dirty', '核实修改，保持暂停。')
                if state['push']:
                    publish(repo, expected_branch=target, expected_head=state['result_sha'])
                else:
                    merge_fresh_gate(repo, state)
                state['completed'].append({'branch': target, 'sha': state['result_sha'], 'message': repo.text('log', '-1', '--format=%s'), 'pushed': state['push']})
                state['index'] += 1
                state['phase'] = 'next'
                atomic_json(path, state)
        state['phase'] = 'done'
        state.pop('error', None)
        atomic_json(path, state)
        return {'status': 'merged', 'source': state['source'], 'source_sha': state['source_sha'], 'completed': state['completed'], 'current_branch': repo.branch(), 'checkpoint': str(path)}
    except WorkflowError as exc:
        state['error'] = exc.result()
        atomic_json(path, state)
        raise WorkflowError('跨分支合并已暂停。', state['phase'], '处理具体问题后说“继续”；重新检查冲突、分支、提交关系及远程更新。', {'current_branch': repo.branch(), 'current_target': state['targets'][state['index']], 'completed': state['completed'], 'checkpoint': str(path), 'cause': exc.result()}) from exc


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Dispatch explicit requests; confirmation flags apply only to this call."""
    if args.command == 'exclude':
        if args.action == 'clear' and not args.confirmed:
            raise WorkflowError('清空排除数组尚未确认。', 'confirmation', '明确要求清空后传入 --confirmed。')
        return exclusion_change(args.action, args.pattern, args.match, args.scope, args.category)
    repo = Repo(args.repo)
    args._runtime_repo = repo
    if args.command == 'status':
        return {'status': 'ok', 'repo': str(repo.root), 'branch': repo.branch(), 'sha': repo.text('rev-parse', '--verify', 'HEAD', check=False), 'operation': repo.operation(), 'conflicts': repo.conflicts(), 'changes': [change.__dict__ for change in repo.status()]}
    with lock(DATA / 'workflows' / (repo.key + '.lock')):
        if args.command == 'preflight':
            repo.idle()
            baseline = repo.fresh_gate(allow_missing=args.allow_new_branch)
            changes = repo.status()
            rules = preferences()['exclusions']
            return {'status': 'ready', **baseline, 'changes': [change.__dict__ for change in changes],
                    'excluded': [change.path for change in changes if excluded(repo, change.path, rules, is_tracked(change))]}
        if args.command == 'commit':
            return commit(repo, args.message, args.all, args.allow_new_branch, args.interactive)
        if args.command == 'sync-origin':
            return sync_origin(repo, args.stash, args.confirmed)
        if args.command == 'sync-finish':
            return finish_sync(repo, args.confirmed, args.restored)
        if args.command == 'soft-undo':
            return soft_undo(repo, args.expected_head, args.confirmed)
        if args.command == 'upstream-sync':
            return upstream_sync(repo, args.upstream_branch, args.confirmed, args.mapping_confirmed, args.allow_merge)
        if args.command == 'merge':
            return start_merge(repo, args.source, args.targets, args.push)
        return continue_merge(repo, args.interactive, args.allow_merge, args.confirmed)


def main() -> int:
    """Output JSON for every outcome with nonzero exits for stopped operations."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    for command in ('status', 'preflight', 'commit', 'sync-origin', 'sync-finish', 'soft-undo', 'upstream-sync', 'merge', 'resume', 'exclude'):
        item = subs.add_parser(command)
        if command == 'exclude':
            item.add_argument('action', choices=('list', 'add', 'remove', 'clear', 'migrate'))
            item.add_argument('--pattern')
            item.add_argument('--match', choices=('path', 'directory', 'glob'), default='path')
            item.add_argument('--scope', default='global')
            item.add_argument('--category', choices=('untracked', 'tracked-local'), default='untracked')
            item.add_argument('--confirmed', action='store_true')
            continue
        item.add_argument('--repo', required=True)
        if command in ('preflight', 'commit'):
            item.add_argument('--allow-new-branch', action='store_true')
        if command in ('commit', 'resume'):
            item.add_argument('--interactive', action='store_true')
        if command == 'commit':
            item.add_argument('--message', required=True)
            item.add_argument('--all', action='store_true', help='Stage filtered current changes; otherwise use existing staging.')
        if command in ('sync-origin', 'sync-finish', 'soft-undo', 'upstream-sync', 'resume'):
            item.add_argument('--confirmed', action='store_true')
        if command == 'sync-origin':
            item.add_argument('--stash', action='store_true')
        if command == 'sync-finish':
            item.add_argument('--restored', action='store_true')
        if command == 'soft-undo':
            item.add_argument('--expected-head', required=True)
        if command in ('upstream-sync', 'resume'):
            item.add_argument('--allow-merge', action='store_true')
        if command == 'upstream-sync':
            item.add_argument('--upstream-branch', required=True)
            item.add_argument('--mapping-confirmed', action='store_true')
        if command == 'merge':
            item.add_argument('--source', required=True)
            item.add_argument('--targets', nargs='+', required=True)
            item.add_argument('--push', action='store_true')
    try:
        args = parser.parse_args()
        result = run(args)
        if hasattr(args, '_runtime_repo'):
            result['timings'] = args._runtime_repo.timing.report()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except WorkflowError as exc:
        result = exc.result()
        if 'args' in locals() and hasattr(args, '_runtime_repo'):
            result['timings'] = args._runtime_repo.timing.report()
        if 'args' in locals() and hasattr(args, 'repo'):
            try:
                repo = Repo(args.repo)
                result['current'] = {'repo': str(repo.root), 'branch': repo.branch(), 'sha': repo.text('rev-parse', '--verify', 'HEAD', check=False), 'operation': repo.operation(), 'conflicts': repo.conflicts(), 'staged': repo.staged()}
            except (WorkflowError, OSError):
                pass
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'status': 'error', 'step': 'runtime', 'problem': str(exc), 'advice': '检查环境、配置和检查点，保留仓库状态，不跳过错误。'}, ensure_ascii=False, indent=2))
        return 1


if __name__ == '__main__':
    sys.exit(main())
