"""渡鸦 SQLite 表说明与软删除清理。使用 Python 3.12，无第三方依赖。

先正常退出渡鸦。以下命令在 PowerShell 中运行：
  python packaging/maintain-raven-db.py "$env:APPDATA/Raven-Watcher/Raven-Watcher-electron/raven-watcher.sqlite3"
  python packaging/maintain-raven-db.py "$env:APPDATA/Raven-Watcher/Raven-Watcher-electron/raven-watcher.sqlite3" --install-descriptions
  python packaging/maintain-raven-db.py "$env:APPDATA/Raven-Watcher/Raven-Watcher-electron/raven-watcher.sqlite3" --apply

默认只读预览。--install-descriptions 将中文注释写进建表 SQL，可在 Navicat 的 DDL 面板查看。
--add-common-fields 为选定业务表补齐通用列，历史未知值为 NULL。
--apply 清空已删除记忆的 payload 并移除其向量，保留删除标记以防重新生成。
审计日志、历史导出、已归档记录、缺失源文件及防复活规则不属于清理范围。
写入前在数据库旁生成包含已提交 WAL 数据的备份。可合并两个写入选项。
其他账户请明确传入该账户的 accounts/<账户ID>/raven-watcher.sqlite3。
"""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from uuid import uuid4


DESCRIPTIONS = {
    "documents": "应用设置、凭据密文及迁移标记等 JSON 配置",
    "conversations": "聊天会话及其标题、置顶和选择配置",
    "messages": "用户消息、助手回复及其状态和活动记录",
    "runs": "聊天执行任务与运行状态",
    "task_notifications": "任务完成等通知与已读状态",
    "discussion_groups": "多人格讨论分组、来源消息和发言预算",
    "chat_drafts": "会话输入草稿及其版本",
    "chat_submission_receipts": "移动端发送受理回执及重试去重标记",
    "chat_attachments": "用户上传附件的元数据",
    "knowledge_libraries": "知识库分组与默认库",
    "knowledge_documents": "知识文档及其当前索引状态",
    "knowledge_versions": "知识文档的内容版本",
    "knowledge_chunks": "文档切片及其检索数据",
    "knowledge_fts": "知识切片全文检索虚拟表",
    "knowledge_jobs": "知识库索引任务及错误记录",
    "rag_document_tasks": "已下线的聊天文档生成任务及草稿（旧版本数据）",
    "knowledge_files": "文件夹扫描路径与知识文档的对应关系",
    "knowledge_citations": "回复引用的知识文档证据",
    "cognition_citations": "回复引用的记忆和图谱证据",
    "cognition_facts": "长期记忆、图谱实体与关系等事实",
    "cognition_sources": "支持事实或候选的来源快照",
    "cognition_evidence": "事实与支持来源的关联",
    "cognition_candidates": "待审核或已处理的提取候选",
    "cognition_candidate_evidence": "候选与支持来源的关联",
    "cognition_jobs": "记忆与图谱的提取任务",
    "message_extractions": "消息与提取任务、错误结果的关联",
    "cognition_guards": "防止已删除、已拒绝或已合并事实重新提取的规则",
    "cognition_changes": "事实的增删改审计记录",
    "cognition_quality": "记忆与图谱记录的质量评分信息",
    "cognition_archive": "归档、淘汰与恢复状态记录",
    "cognition_maintenance": "记忆与图谱维护批次记录",
    "cognition_merge_links": "实体合并时关系端点的变更快照",
    "cognition_merge_targets": "实体合并目标与回退快照",
    "recall_scopes": "检索记录的人格归属与显式设置",
    "memory_summaries": "按人格和会话保存的摘要及提取进度",
    "memory_records": "长期记忆账本，含版本与软删除标记",
    "memory_journal": "记忆账本的历史变更快照",
    "memory_vectors": "按索引代次保存的记忆向量",
    "raven_table_descriptions": "本脚本维护的表名与中文说明",
}

VECTOR_FILTER = "record_id IN (SELECT id FROM memory_records WHERE deleted = 1)"
PAYLOAD_FILTER = "deleted = 1 AND payload <> '{}'"


def describe(name: str, kind: str) -> str:
    """Identify internal tables without treating them as cleanup targets."""
    if name in DESCRIPTIONS:
        return DESCRIPTIONS[name]
    if name.startswith("sqlite_"):
        return "SQLite 内部维护表"
    if name.startswith("knowledge_fts_"):
        return "知识库 FTS5 全文索引内部表"
    if kind == "shadow":
        return "虚拟表内部存储，由 SQLite 扩展维护"
    return "未识别的版本扩展表，需查阅对应版本的建表代码"


AUDIT_FIELDS = ("created_at", "updated_at", "created_by", "updated_by")
AUDIT_TABLES = ("conversations", "messages", "knowledge_documents", "cognition_facts", "memory_records")


def add_common_fields(db: sqlite3.Connection, tables: dict[str, str]) -> None:
    """Add missing nullable audit columns to known business tables."""
    for table in AUDIT_TABLES:
        if tables.get(table) != "table":
            continue
        columns = {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}
        fields = AUDIT_FIELDS
        if table == "memory_records":
            fields += ("deleted_at", "deleted_by")
        for field in fields:
            if field not in columns:
                db.execute(f'ALTER TABLE "{table}" ADD COLUMN "{field}" TEXT')
                print(f"新增字段：{table}.{field}")


def install_comments(db: sqlite3.Connection, tables: dict[str, str]) -> None:
    """Embed descriptions in ordinary table DDL without rebuilding their data."""
    version = db.execute("PRAGMA schema_version").fetchone()[0]
    db.execute("PRAGMA writable_schema = ON")
    try:
        for name, sql in db.execute("SELECT name,sql FROM sqlite_schema WHERE type='table' AND sql IS NOT NULL").fetchall():
            if tables.get(name) != "table" or name not in DESCRIPTIONS or name == "raven_table_descriptions":
                continue
            comment = f"/* 渡鸦表注释：{DESCRIPTIONS[name]} */"
            if comment in sql:
                continue
            start = sql.index("(") + 1
            db.execute("UPDATE sqlite_schema SET sql=? WHERE type='table' AND name=?", (sql[:start] + comment + " " + sql[start:], name))
        db.execute(f"PRAGMA schema_version = {version + 1}")
    finally:
        db.execute("PRAGMA writable_schema = RESET")
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise RuntimeError("表注释修改后完整性检查失败，事务已回滚")


def main() -> None:
    """Inspect one explicit database and apply only the selected maintenance actions."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("database", type=Path)
    parser.add_argument("--install-descriptions", action="store_true")
    parser.add_argument("--add-common-fields", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    target = args.database.resolve(strict=True)
    writing = args.install_descriptions or args.add_common_fields or args.apply
    with closing(sqlite3.connect(f"{target.as_uri()}?mode={'rw' if writing else 'ro'}", uri=True)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        tables = {row[1]: row[2] for row in db.execute("PRAGMA table_list") if row[0] == "main" and row[2] != "view"}
        if not {"conversations", "messages", "documents"} <= tables.keys():
            parser.error("目标不是已识别的渡鸦数据库")
        print(f"数据库：{target}")
        for name, kind in sorted(tables.items()):
            print(f"{name}  {describe(name, kind)}")
        if "memory_records" in tables:
            count = db.execute(f"SELECT count(*) FROM memory_records WHERE {PAYLOAD_FILTER}").fetchone()[0]
            print(f"待清空的软删除记忆正文：{count}")
            if "memory_vectors" in tables:
                count = db.execute(f"SELECT count(*) FROM memory_vectors WHERE {VECTOR_FILTER}").fetchone()[0]
                print(f"待移除的软删除记忆向量：{count}")
        if not writing:
            return
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = target.with_name(f"{target.name}.{stamp}.{uuid4().hex[:8]}.bak")
        with closing(sqlite3.connect(backup)) as destination:
            db.backup(destination)
        print(f"备份：{backup}")
        with db:
            db.execute("BEGIN IMMEDIATE")
            if args.add_common_fields:
                add_common_fields(db, tables)
            if args.install_descriptions:
                install_comments(db, tables)
            if args.apply and "memory_records" in tables:
                if "memory_vectors" in tables:
                    db.execute(f"DELETE FROM memory_vectors WHERE {VECTOR_FILTER}")
                db.execute(f"UPDATE memory_records SET payload = '{{}}' WHERE {PAYLOAD_FILTER}")
        print("维护已提交。")


if __name__ == "__main__":
    main()
