"""Literal keyword search over a conversation's saved messages."""

import sqlite3
from contextlib import closing
from pathlib import Path


def search_chat(directory: Path, conversation_id: str, query: str, before: str | None, limit: int,
                answers: bool = True, questions: bool = False) -> dict | None:
    """Return newest-first cursor pages scoped to one chat and the selected roles."""
    query = query.strip()
    if not query:
        raise ValueError("请输入搜索关键词")
    cursor = before if before is not None else "0"
    if not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 18:
        raise ValueError("搜索游标无效")
    boundary = int(cursor)
    rows = []
    database = (directory / "raven-watcher.sqlite3").resolve().as_uri()
    with closing(sqlite3.connect(database + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM conversations WHERE id=?", (conversation_id,)).fetchone():
            return None
        if answers or questions:
            rows = db.execute("""
                SELECT m.rowid AS cursor, m.role, m.conversation_id,
                       m.id AS message_id, COALESCE(NULLIF(m.sent_at, ''), m.created_at) AS created_at, m.content AS body,
                       instr(lower(m.content), lower(:query)) AS hit
                FROM messages m
                WHERE m.conversation_id = :conversation AND (:boundary = 0 OR m.rowid < :boundary)
                  AND ((:answers AND m.role = 'assistant') OR (:questions AND m.role = 'user')) AND hit > 0
                ORDER BY m.rowid DESC LIMIT :limit
            """, {"conversation": conversation_id, "query": query, "boundary": boundary,
                  "answers": answers, "questions": questions, "limit": limit + 1}).fetchall()
    items = []
    for row in rows[:limit]:
        body = row["body"]
        start = max(0, row["hit"] - 41)
        excerpt = ("…" if start else "") + body[start:start + 260] + ("…" if start + 260 < len(body) else "")
        items.append({key: row[key] for key in ("role", "conversation_id", "message_id", "created_at")} | {"excerpt": excerpt})
    last = rows[limit - 1] if len(rows) > limit else None
    return {"items": items, "next_cursor": str(last["cursor"]) if last else None}
