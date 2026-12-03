# -*- coding: utf-8 -*-
"""只读 git 仓库核查：纯标准库解析 .git 目录，不调用 git 命令，不改动仓库。"""
import os, json, zlib, hashlib

def read_file(p):
    with open(p, "rb") as f:
        return f.read()

def git_object(sha):
    p = os.path.join(GIT, "objects", sha[:2], sha[2:])
    return zlib.decompress(read_file(p))

def parse_commit(data):
    text = data.decode("utf-8", "replace")
    head, _, msg = text.partition("\n\n")
    info = {}
    for line in head.split("\n"):
        if line.startswith("tree "):
            info["tree"] = line[5:].strip()
        elif line.startswith("parent "):
            info.setdefault("parents", []).append(line[7:].strip())
        elif line.startswith("author "):
            info["author"] = line[7:].strip()
    info["message"] = msg.strip().replace("\n", " ")
    return info

def rev_parse():
    head = read_file(os.path.join(GIT, "HEAD")).decode("utf-8", "replace").strip()
    res = {"HEAD": head}
    if head.startswith("ref:"):
        branch = head[4:].strip()
        res["branch"] = branch
        ref = os.path.join(GIT, branch)
        if os.path.exists(ref):
            res["branch_sha"] = read_file(ref).decode().strip()
    elif len(head) == 40:
        res["branch"] = None
        res["branch_sha"] = head
    return res

def reflog(limit=12):
    p = os.path.join(GIT, "logs", "HEAD")
    out = []
    if os.path.exists(p):
        for line in read_file(p).decode("utf-8", "replace").splitlines():
            parts = line.split(" ", 2)
            if len(parts) >= 2:
                out.append({"old": parts[0], "new": parts[1], "rest": parts[2][:60] if len(parts) > 2 else ""})
    return out[-limit:]

def log_chain(sha, maxn=6):
    out = []
    seen = set()
    while sha and sha not in seen and len(out) < maxn:
        seen.add(sha)
        try:
            c = parse_commit(git_object(sha))
        except Exception as e:
            out.append({"sha": sha[:8], "error": str(e)})
            break
        out.append({"sha": sha[:8], "parents": [p[:8] for p in c.get("parents", [])],
                    "author": c.get("author", ""), "message": c.get("message", "")})
        parents = c.get("parents", [])
        sha = parents[0] if parents else None
    return out

def blob_sha(path):
    with open(path, "rb") as f:
        data = f.read()
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()

def parse_index():
    entries = {}
    p = os.path.join(GIT, "index")
    if not os.path.exists(p):
        return entries
    data = read_file(p)
    if data[:4] != b"DIRC":
        return entries
    count = int.from_bytes(data[8:12], "big")
    off = 12
    for _ in range(count):
        if off + 62 > len(data):
            break
        sha = data[off+40:off+60].hex()
        nul = data.index(b"\0", off + 62)
        path = data[off+62:nul].decode("utf-8", "replace")
        entries[path] = sha
        off = nul + 1
        while off % 8 != 0 and off < len(data):
            off += 1
    return entries

def worktree_status(limit=30):
    out = {"modified": [], "untracked": [], "index_count": 0}
    entries = parse_index()
    out["index_count"] = len(entries)
    tracked = set()
    for rel in entries:
        tracked.add(rel)
        full = os.path.join(REPO, rel.replace("/", os.sep))
        if os.path.exists(full):
            try:
                if blob_sha(full) != entries[rel]:
                    out["modified"].append(rel)
            except OSError:
                pass
    ignore = set()
    gi = os.path.join(REPO, ".gitignore")
    if os.path.exists(gi):
        for line in read_file(gi).decode("utf-8", "replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                ignore.add(line)
    for dirpath, dirnames, filenames in os.walk(REPO):
        if ".git" in dirnames:
            dirnames.remove(".git")
        for fn in filenames:
            rel = os.path.relpath(os.path.join(dirpath, fn), REPO).replace(os.sep, "/")
            if rel in tracked:
                continue
            if any(rel.startswith(ig.rstrip("/")) or rel == ig for ig in ignore):
                continue
            out["untracked"].append(rel)
    if len(out["modified"]) > limit:
        out["modified"] = out["modified"][:limit] + ["...(truncated)"]
    if len(out["untracked"]) > limit:
        out["untracked"] = out["untracked"][:limit] + ["...(truncated)"]
    return out

def main(params):
    global REPO, GIT
    REPO = params["repo"]
    if not os.path.isabs(REPO):
        return {"error": "Repository path must be absolute"}
    GIT = os.path.join(REPO, ".git")
    res = {"repo": REPO, "error": None}
    try:
        rp = rev_parse()
        res["rev_parse"] = rp
        res["reflog"] = reflog()
        res["log"] = log_chain(rp.get("branch_sha", ""))
        res["status"] = worktree_status()
    except Exception as e:
        res["error"] = str(e)
    return res

if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
