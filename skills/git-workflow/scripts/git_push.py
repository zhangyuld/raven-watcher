#!/usr/bin/env python3
"""Publish already-committed work from the git-workflow skill.

Order is fixed: verify the worktree is idle, fetch the remote, compare
ahead/behind, refuse when behind, push only a verified commit SHA to `refs/heads/<branch>`, then
re-read the remote head to confirm the result. There is no unprotected force.
"""
from __future__ import annotations
import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from git_workflow import DATA, Repo, WorkflowError, lock, publish

CREDENTIAL = re.compile(r'(https?://)[^/\s@]+@')


def mask(value: str) -> str:
    """Hide credentials embedded in remote URLs before reporting."""
    return CREDENTIAL.sub(r'\1[credentials]@', value)


def remote_head(repo: Repo, remote: str, branch: str) -> str | None:
    """Read the live remote tip without touching local refs."""
    result = repo.git('ls-remote', '--heads', remote, 'refs/heads/' + branch, check=False)
    if result.returncode:
        raise WorkflowError('读取远程引用失败。', 'ls-remote',
                            '检查网络与凭据后重试；不基于旧引用判断推送结果。',
                            mask(result.stderr.decode('utf-8', 'replace').strip()))
    line = result.stdout.decode('utf-8', 'surrogateescape').strip()
    return line.split('\t')[0] if line else None


def push(repo: Repo, remote: str, branch: str | None, dry_run: bool, allow_new_branch: bool,
         force_with_lease: bool, confirmed: bool) -> dict[str, Any]:
    """Fetch, gate on ahead/behind, push the current commit and verify it."""
    result = publish(repo, remote=remote, target=branch, allow_missing=allow_new_branch,
                     dry_run=dry_run, force_with_lease=force_with_lease, confirmed=confirmed)
    result['url'] = mask(repo.text('remote', 'get-url', remote, check=False))
    return result


def main() -> int:
    """Emit JSON for every outcome with nonzero exits for stopped pushes."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    item = subs.add_parser('push')
    item.add_argument('--repo', required=True)
    item.add_argument('--remote', default='origin')
    item.add_argument('--branch')
    item.add_argument('--allow-new-branch', action='store_true')
    item.add_argument('--dry-run', action='store_true', help='Fetch and gate, then push --dry-run only.')
    item.add_argument('--force-with-lease', action='store_true')
    item.add_argument('--confirmed', action='store_true')
    try:
        args = parser.parse_args()
        repo = Repo(args.repo)
        with lock(DATA / 'workflows' / (repo.key + '.lock')):
            result = push(repo, args.remote, args.branch, args.dry_run, args.allow_new_branch,
                          args.force_with_lease, args.confirmed)
        result['timings'] = repo.timing.report()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except WorkflowError as exc:
        result = exc.result()
        if 'args' in locals() and getattr(args, 'repo', None):
            try:
                repo = Repo(args.repo)
                result['current'] = {'repo': str(repo.root), 'branch': repo.branch(),
                                     'operation': repo.operation(), 'conflicts': repo.conflicts()}
            except (WorkflowError, OSError):
                pass
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'status': 'error', 'step': 'runtime', 'problem': str(exc),
                          'advice': '检查仓库路径与 Git 环境，保留现场，不跳过失败步骤。'},
                         ensure_ascii=False, indent=2))
        return 1


if __name__ == '__main__':
    sys.exit(main())
