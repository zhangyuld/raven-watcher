from pathlib import Path
import subprocess


def main(params):
    repo = params["repo"]
    if not Path(repo).is_absolute():
        return {"error": "Repository path must be absolute"}
    remote = params.get('remote') or 'origin'
    branch = (params.get('branch') or '').strip()
    if not branch:
        p = subprocess.run(
            ['git', '-C', repo, 'rev-parse', '--abbrev-ref', 'HEAD'],
            capture_output=True, text=True)
        if p.returncode != 0:
            return {'status': 'error', 'error': p.stderr.strip() or '无法确定当前分支'}
        branch = p.stdout.strip()
    cmd = ['git', '-C', repo, 'push', remote, 'HEAD:refs/heads/' + branch]
    p = subprocess.run(cmd, capture_output=True, text=True)
    return {
        'status': 'ok' if p.returncode == 0 else 'error',
        'command': ' '.join(cmd),
        'branch': branch,
        'remote': remote,
        'stdout': p.stdout.strip(),
        'stderr': p.stderr.strip(),
    }
