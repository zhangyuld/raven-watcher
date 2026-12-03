#!/usr/bin/env python3
"""Read-only Git inspection for the git-workflow skill.

Covers rev-parse, log/rev-list, status, reflog, branches and remote references.
Nothing here mutates the repository: no fetch, no index writes, no ref updates,
so it is safe to call before deciding on a commit or a push.
"""
from __future__ import annotations
import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from git_workflow import Repo, WorkflowError

SEP = '\x1f'
CREDENTIAL = re.compile(r'(https?://)[^/\s@]+@')


def mask(value: str) -> str:
    """Hide credentials embedded in remote URLs before reporting."""
    return CREDENTIAL.sub(r'\1[credentials]@', value)


def records(text: str) -> list[list[str]]:
    """Split unit-separated output without breaking on spaces in subjects."""
    return [line.split(SEP) for line in text.splitlines() if SEP in line]


def cmd_rev_parse(repo: Repo) -> dict[str, Any]:
    """Report HEAD, current branch, upstream and resolved paths."""
    branch = repo.text('symbolic-ref', '--quiet', '--short', 'HEAD', check=False) or None
    upstream = repo.text('rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{upstream}', check=False) or None
    return {'status': 'ok', 'repo': str(repo.root), 'git_dir': str(repo.git_dir),
            'head': repo.text('rev-parse', '--verify', 'HEAD', check=False) or None,
            'branch': branch, 'detached': branch is None, 'upstream': upstream}


def cmd_log(repo: Repo, limit: int, ref: str, files: bool) -> dict[str, Any]:
    """List commits from a reference, newest first, optionally with file changes."""
    if not repo.git('rev-parse', '--verify', ref + '^{commit}', check=False).stdout.strip():
        raise WorkflowError('引用不存在。', 'ref', '确认分支名或提交哈希后重试，不猜测历史。', ref)
    fmt = SEP.join(['%H', '%h', '%an', '%ae', '%aI', '%P', '%s'])
    args = ['log', '--max-count=%d' % limit, '--format=' + fmt]
    if files:
        args.append('--name-status')
    args.append(ref)
    commits: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in repo.text(*args).splitlines():
        if SEP in line:
            sha, short, author, email, date, parents, subject = line.split(SEP, 6)
            current = {'sha': sha, 'short': short, 'author': author, 'email': email,
                       'date': date, 'parents': parents.split(), 'subject': subject,
                       'files': [] if files else None}
            commits.append(current)
        elif files and current is not None and line.strip():
            parts = line.split('\t')
            current['files'].append({'status': parts[0], 'path': parts[1] if len(parts) > 1 else ''})
    return {'status': 'ok', 'ref': ref, 'total_commits': int(repo.text('rev-list', '--count', ref) or 0),
            'returned': len(commits), 'commits': commits}


def cmd_status(repo: Repo) -> dict[str, Any]:
    """Report branch, HEAD, unfinished operation, conflicts and every change."""
    changes = repo.status()
    tracked = [item for item in changes if item.status != '??']
    return {'status': 'ok', 'repo': str(repo.root),
            'branch': repo.text('symbolic-ref', '--quiet', '--short', 'HEAD', check=False) or None,
            'head': repo.text('rev-parse', '--verify', 'HEAD', check=False) or None,
            'operation': repo.operation(), 'conflicts': repo.conflicts(), 'staged': repo.staged(),
            'modified': [item.path for item in tracked],
            'untracked': [item.path for item in changes if item.status == '??'],
            'changes': [{'status': item.status, 'path': item.path, 'old_path': item.old_path} for item in changes]}


def cmd_reflog(repo: Repo, limit: int) -> dict[str, Any]:
    """Report recent HEAD movements, including resets and rebases."""
    fmt = SEP.join(['%H', '%h', '%gd', '%gs', '%aI', '%an'])
    entries = [{'sha': row[0], 'short': row[1], 'selector': row[2], 'action': row[3],
                'date': row[4], 'author': row[5]}
               for row in records(repo.text('reflog', 'show', '--max-count=%d' % limit,
                                            '--format=' + fmt, check=False))]
    if not entries:
        return {'status': 'ok', 'count': 0, 'entries': [],
                'note': 'reflog 为空：新仓库或记录已被清理，不能据此推断历史移动。'}
    return {'status': 'ok', 'count': len(entries), 'entries': entries}


def cmd_branches(repo: Repo) -> dict[str, Any]:
    """List local and remote-tracking branches with their tip commits."""
    fmt = SEP.join(['%(refname:short)', '%(objectname)', '%(upstream:short)',
                    '%(committerdate:iso-strict)', '%(contents:subject)'])
    local = [{'name': row[0], 'sha': row[1], 'upstream': row[2] or None,
              'date': row[3], 'subject': row[4]}
             for row in records(repo.text('for-each-ref', '--format=' + fmt, 'refs/heads'))]
    remote: dict[str, list[dict[str, Any]]] = {}
    for name in repo.text('remote').splitlines():
        items = [{'name': row[0], 'sha': row[1], 'date': row[3], 'subject': row[4]}
                 for row in records(repo.text('for-each-ref', '--format=' + fmt, 'refs/remotes/' + name))]
        if items:
            remote[name] = items
    return {'status': 'ok', 'current': repo.text('symbolic-ref', '--quiet', '--short', 'HEAD', check=False) or None,
            'local': local, 'remote_tracking': remote}


def cmd_remote(repo: Repo, remote: str) -> dict[str, Any]:
    """Compare the local branch with the live remote heads without fetching."""
    remotes = repo.text('remote').splitlines()
    if remote not in remotes:
        raise WorkflowError('远程不存在。', 'remote', '先确认实际远程名称，不创建或猜测地址。', remotes)
    result = repo.git('ls-remote', '--heads', remote, check=False)
    if result.returncode:
        diagnostic = mask(result.stderr.decode('utf-8', 'replace').strip())
        raise WorkflowError('读取远程引用失败。', 'ls-remote',
                            '检查网络与凭据后重试；不基于旧引用判断领先或落后。', diagnostic)
    heads: dict[str, str] = {}
    for line in result.stdout.decode('utf-8', 'surrogateescape').splitlines():
        parts = line.split('\t')
        if len(parts) == 2 and parts[1].startswith('refs/heads/'):
            heads[parts[1][len('refs/heads/'):]] = parts[0]
    branch = repo.text('symbolic-ref', '--quiet', '--short', 'HEAD', check=False) or None
    tracking_ref = 'refs/remotes/%s/%s' % (remote, branch) if branch else None
    tracking = repo.text('rev-parse', '--verify', tracking_ref, check=False) if tracking_ref and branch and repo.exists(tracking_ref) else None
    comparison = repo.comparison(branch, remote) if branch else None
    live = heads.get(branch) if branch else None
    return {'status': 'ok', 'remote': remote, 'url': mask(repo.text('remote', 'get-url', remote, check=False)),
            'branch': branch, 'head': repo.text('rev-parse', '--verify', 'HEAD', check=False) or None,
            'remote_head': live, 'tracking_ref': tracking_ref if tracking else None,
            'tracking_sha': tracking, 'tracking_is_fresh': (tracking == live) if tracking else None,
            'ahead': comparison['ahead'] if comparison else None,
            'behind': comparison['behind'] if comparison else None,
            'remote_branches': heads,
            'note': 'ahead/behind 基于本地远程跟踪引用（上次 fetch 的结果），本命令不 fetch；'
                    'tracking_is_fresh 为 false 表示远程已变化，推送前需刷新。'}


def main() -> int:
    """Emit JSON for every outcome; read-only failures stay nonzero."""
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    for command in ('rev-parse', 'log', 'status', 'reflog', 'branches', 'remote'):
        item = subs.add_parser(command)
        item.add_argument('--repo', required=True)
        if command == 'log':
            item.add_argument('--limit', type=int, default=20)
            item.add_argument('--ref', default='HEAD')
            item.add_argument('--files', action='store_true', help='Include each commit file list.')
        if command == 'reflog':
            item.add_argument('--limit', type=int, default=20)
        if command == 'remote':
            item.add_argument('--remote', default='origin')
    try:
        args = parser.parse_args()
        repo = Repo(args.repo)
        if args.command == 'rev-parse':
            result = cmd_rev_parse(repo)
        elif args.command == 'log':
            result = cmd_log(repo, args.limit, args.ref, args.files)
        elif args.command == 'status':
            result = cmd_status(repo)
        elif args.command == 'reflog':
            result = cmd_reflog(repo, args.limit)
        elif args.command == 'branches':
            result = cmd_branches(repo)
        else:
            result = cmd_remote(repo, args.remote)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except WorkflowError as exc:
        print(json.dumps(exc.result(), ensure_ascii=False, indent=2))
        return 2
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'status': 'error', 'step': 'runtime', 'problem': str(exc),
                          'advice': '检查仓库路径与 Git 环境；只读查询不修改仓库。'},
                         ensure_ascii=False, indent=2))
        return 1


if __name__ == '__main__':
    sys.exit(main())
