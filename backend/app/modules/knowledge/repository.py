"""Knowledge-owned schema and atomic index publication in the existing SQLite database."""

import json
import sqlite_vec
from app.infrastructure.storage import Storage, now
from app.modules.cognition.scopes import RecallScopes


class KnowledgeRepository:
    """Keep versioned sources, staging jobs and provenance separate from generic settings documents."""

    def __init__(self, storage: Storage) -> None:
        """Load the pinned extension only while extension loading is explicitly enabled."""
        self.db = storage.db
        self.scopes = RecallScopes(storage)
        self.db.enable_load_extension(True)
        try:
            sqlite_vec.load(self.db)
        finally:
            self.db.enable_load_extension(False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS knowledge_libraries (id TEXT PRIMARY KEY, name TEXT NOT NULL, is_default INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS knowledge_documents (
                id TEXT PRIMARY KEY, library_id TEXT NOT NULL REFERENCES knowledge_libraries(id) ON DELETE CASCADE,
                name TEXT NOT NULL, active_version TEXT NOT NULL DEFAULT '', indexed_fingerprint TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS knowledge_versions (
                id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
                hash TEXT NOT NULL, extension TEXT NOT NULL, source BLOB NOT NULL, sections TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS knowledge_chunks (
                id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
                version_id TEXT NOT NULL REFERENCES knowledge_versions(id) ON DELETE CASCADE,
                text TEXT NOT NULL, locator TEXT NOT NULL, embedding BLOB
            );
            CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_version ON knowledge_chunks(version_id);
            CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(chunk_id UNINDEXED, terms, tokenize='unicode61');
            CREATE TABLE IF NOT EXISTS knowledge_jobs (
                id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
                version_id TEXT NOT NULL REFERENCES knowledge_versions(id) ON DELETE CASCADE,
                status TEXT NOT NULL, progress INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS knowledge_citations (
                id TEXT PRIMARY KEY, message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                chunk_id TEXT NOT NULL, document_id TEXT NOT NULL, label TEXT NOT NULL, name TEXT NOT NULL, locator TEXT NOT NULL
            );
        """)
        if "base_version" not in {row[1] for row in self.db.execute("PRAGMA table_info(knowledge_jobs)")}:
            self.db.execute("ALTER TABLE knowledge_jobs ADD COLUMN base_version TEXT NOT NULL DEFAULT ''")
        for column in ("finished_at", "hidden_at"):
            if column not in {row[1] for row in self.db.execute("PRAGMA table_info(knowledge_jobs)")}:
                self.db.execute(f"ALTER TABLE knowledge_jobs ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        library_columns = {row[1] for row in self.db.execute("PRAGMA table_info(knowledge_libraries)")}
        for column, default in (("kind", "user"), ("directory", "")):
            if column not in library_columns:
                self.db.execute(f"ALTER TABLE knowledge_libraries ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'")
        if "source_missing" not in {row[1] for row in self.db.execute("PRAGMA table_info(knowledge_documents)")}:
            self.db.execute("ALTER TABLE knowledge_documents ADD COLUMN source_missing INTEGER NOT NULL DEFAULT 0")
        self.db.execute("""CREATE TABLE IF NOT EXISTS knowledge_files (
            document_id TEXT PRIMARY KEY REFERENCES knowledge_documents(id) ON DELETE CASCADE,
            library_id TEXT NOT NULL REFERENCES knowledge_libraries(id) ON DELETE CASCADE,
            path TEXT NOT NULL, digest TEXT NOT NULL, version_id TEXT NOT NULL,
            UNIQUE(library_id,path))""")
        self.db.execute("UPDATE knowledge_jobs SET status='interrupted',error='上次索引被中断，可重试；原可用索引保留',finished_at=? WHERE status IN ('pending','running')", (now(),))
        if self.db.execute("PRAGMA user_version").fetchone()[0] < 14:
            self.db.execute("PRAGMA user_version=14")
        self.db.commit()

    def libraries(self) -> list[dict]:
        """List collections and source counts for both settings and composer selection."""
        return [dict(row) for row in self.db.execute("SELECT l.*,count(d.id) AS document_count FROM knowledge_libraries l LEFT JOIN knowledge_documents d ON d.library_id=l.id GROUP BY l.id ORDER BY l.rowid")]

    def document(self, identity: str) -> dict:
        """Resolve a document or fail before mutating any owned source."""
        row = self.db.execute("SELECT * FROM knowledge_documents WHERE id=?", (identity,)).fetchone()
        if not row:
            raise ValueError("资料不存在或已删除")
        return dict(row)

    def job(self, identity: str) -> dict:
        """Resolve persisted work including its source version."""
        row = self.db.execute("SELECT j.*,d.name FROM knowledge_jobs j JOIN knowledge_documents d ON d.id=j.document_id WHERE j.id=?", (identity,)).fetchone()
        if not row:
            raise ValueError("索引任务不存在或已删除")
        return dict(row)

    def set_job(self, identity: str, status: str, progress: int = 0, error: str = "") -> None:
        """Persist task progress independently from active index visibility."""
        with self.db:
            terminal = status not in {"pending", "running"}
            self.db.execute("UPDATE knowledge_jobs SET status=?,progress=?,error=?,finished_at=? WHERE id=?", (status, progress, error, now() if terminal else "", identity))

    def remove_indexes(self, document_id: str) -> None:
        """Clear searchable rows while callers control the surrounding publication transaction."""
        self.db.execute("DELETE FROM knowledge_fts WHERE chunk_id IN (SELECT id FROM knowledge_chunks WHERE document_id=?)", (document_id,))
        self.db.execute("UPDATE knowledge_chunks SET embedding=NULL WHERE document_id=?", (document_id,))

    def preview(self, document_id: str, offset: int = 0) -> dict:
        """Return bounded extracted original sections, never an unrestricted filesystem path."""
        document = self.document(document_id)
        row = self.db.execute("SELECT sections FROM knowledge_versions WHERE id=?", (document["active_version"],)).fetchone()
        sections = json.loads(row[0]) if row else []
        # A large page is sliced for preview; precise citation chunks remain fully available.
        sections = [{**item, "text": item["text"][index:index + 12000]} for item in sections for index in range(0, len(item["text"]), 12000)]
        return {"available": bool(sections), "name": document["name"], "sections": sections[offset:offset + 10], "total": len(sections), "offset": offset}

    def citation(self, identity: str) -> dict:
        """Resolve observed evidence live so deleted documents never leave a valid-looking citation."""
        row = self.db.execute("SELECT c.name,k.text,k.locator FROM knowledge_citations c LEFT JOIN knowledge_chunks k ON k.id=c.chunk_id WHERE c.id=?", (identity,)).fetchone()
        return {"available": bool(row and row["text"]), "name": row["name"] if row else "来源已失效", "sections": [{"text": row["text"], "locator": row["locator"]}] if row and row["text"] else [], "total": 1 if row and row["text"] else 0, "offset": 0}
