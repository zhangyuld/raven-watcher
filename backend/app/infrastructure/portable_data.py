"""Allowlisted business snapshots; credentials arrive only as destination-encrypted ciphertext."""
from contextlib import closing
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import stat
import tempfile
import zipfile

DATABASE = 'raven-watcher.sqlite3'
DIRECTORIES = ('attachments', 'knowledge', 'memory', 'tools', 'skills', 'workspaces')
NAMES = (DATABASE, *DIRECTORIES)
MAX_TOTAL = 1024 * 1024 * 1024
MAX_ARCHIVE = 256 * 1024 * 1024

MODULES = {
    'settings': ((), ('settings', 'credentials', 'credential_backups', 'xiling_persona_v1'), ()),
    'chat': (('conversations', 'messages', 'runs', 'discussion_groups', 'chat_submission_receipts',
              'knowledge_citations', 'cognition_citations', 'task_notifications', 'chat_attachments', 'chat_drafts',
              'model_input_requests', 'conversation_context_checkpoints'), (), ('attachments',)),
    'knowledge': (('knowledge_libraries', 'knowledge_documents', 'knowledge_versions', 'knowledge_chunks',
                   'knowledge_fts', 'knowledge_jobs', 'knowledge_files'),
                  ('knowledge_embedding', 'knowledge_folders', 'knowledge_builtin_manifest', 'knowledge_development_user_manifest',
                   'knowledge_scan_reports', 'knowledge_batch', 'knowledge_retrieval_marks'), ('knowledge',)),
    'memory': (('memory_summaries', 'memory_records', 'memory_journal', 'memory_vectors', 'recall_scopes',
                'message_extractions', 'cognition_facts', 'cognition_sources', 'cognition_evidence', 'cognition_candidates',
                'cognition_candidate_evidence', 'cognition_jobs', 'cognition_guards', 'cognition_changes', 'cognition_quality',
                'cognition_archive', 'cognition_maintenance', 'cognition_merge_links', 'cognition_merge_targets'),
               ('persona_memory', 'memory_files', 'memory_index', 'memory_index_job', 'cognition', 'cognition_batches',
                'cognition_maintenance_last', 'cognition_maintenance_settings', 'cognition_guards_v1', 'cognition_auto_v2',
                'message_extractions_v1', 'cognition_success', 'cognition_diagnostics', 'graph_retrieval_marks',
                'graph_retrieval_options', 'graph_retrieval_examples'), ('memory',)),
    'tools': ((), ('skills',), ('tools', 'skills')),
    'workspaces': ((), (), ('workspaces',)),
}


def connect(path: Path, readonly: bool = False) -> sqlite3.Connection:
    """Load an existing vector extension only when the snapshot actually contains its tables."""
    db = sqlite3.connect(path.resolve().as_uri() + ('?mode=ro' if readonly else ''), uri=True)
    if db.execute("SELECT 1 FROM sqlite_master WHERE lower(sql) LIKE '%using vec0%'").fetchone():
        import sqlite_vec
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        db.enable_load_extension(False)
    return db


def validate_database(path: Path) -> int:
    """Reject corruption, unsupported schemas and non-application databases before installation."""
    with closing(connect(path)) as db, db:
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version > 20 or not db.execute("SELECT 1 FROM sqlite_master WHERE name='documents'").fetchone(): raise ValueError('数据版本不受支持或不是渡鸦数据库')
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok': raise ValueError('数据库完整性检查失败')
    db.close()
    return version


def snapshot(source: Path, output: Path) -> dict:
    """Copy a consistent SQLite backup and exact allowlisted files, excluding profile/OS secrets."""
    if not (source / DATABASE).is_file(): raise ValueError('未找到渡鸦数据库')
    entries = {}; total = 0
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='snapshot-') as temporary:
        database = Path(temporary) / DATABASE
        original = connect(source / DATABASE, True)
        credentials_row = original.execute("SELECT value FROM documents WHERE id='credentials'").fetchone()
        credentials = json.loads(credentials_row[0]) if credentials_row else {}
        with closing(sqlite3.connect(database)) as target: original.backup(target)
        original.close()
        with closing(connect(database)) as target, target:
            target.execute("DELETE FROM documents WHERE id IN ('credentials','credential_backups','web_credential','cognition_diagnostics')")
        target.close()
        with closing(connect(database)) as compact: compact.execute('VACUUM')
        version = validate_database(database)
        with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            files = [(DATABASE,database)]
            for name in DIRECTORIES:
                root = source / name
                if not root.exists(): continue
                if root.is_symlink() or root.is_junction(): raise ValueError('业务目录不能是链接或联接点')
                for parent, folders, names in os.walk(root, followlinks=False):
                    for folder in folders:
                        item = Path(parent) / folder
                        if item.is_symlink() or item.is_junction(): raise ValueError('业务资料含链接或联接点，请先整理')
                    for filename in names:
                        item = Path(parent) / filename
                        if item.is_symlink() or item.is_junction(): raise ValueError('业务资料含链接文件')
                        files.append((item.relative_to(source).as_posix(),item))
            if len(files) > 20000: raise ValueError('迁移文件超过20000个')
            for relative, file in files:
                size = file.stat().st_size; total += size
                if size > 256 * 1024 * 1024 or total > MAX_TOTAL: raise ValueError('迁移资料超过单文件256MB或总量1GB限制')
                data = file.read_bytes()
                entries[relative] = {'size':len(data),'sha256':hashlib.sha256(data).hexdigest()}
                archive.writestr(relative,data)
            archive.writestr('manifest.json',json.dumps({'schema':1,'database_schema':version,'source_root':str(source.resolve()),'source_roots':[str(source.absolute()),str(source.resolve())],'entries':entries},ensure_ascii=False))
        if output.stat().st_size > MAX_ARCHIVE: raise ValueError('压缩迁移资料超过256MB限制，请先整理资料')
    return {'credentials':credentials,'files':len(entries),'bytes':total,'schema':version}


def stage(archive_path: Path, destination: Path, credentials: dict, final_root: Path) -> dict:
    """Validate hashes and paths before extraction; rewrite only known filesystem metadata."""
    if destination.exists(): raise ValueError('迁移暂存目录已存在')
    destination.mkdir(parents=True)
    try:
        with zipfile.ZipFile(archive_path) as archive:
            infos = archive.infolist()
            if len(infos) > 20001 or sum(info.file_size for info in infos) > MAX_TOTAL + 8 * 1024 * 1024: raise ValueError('迁移包文件数量或解压体积超限')
            if len({info.filename for info in infos}) != len(infos): raise ValueError('迁移包包含重复路径')
            manifest_info = archive.getinfo('manifest.json')
            if manifest_info.file_size > 8 * 1024 * 1024: raise ValueError('迁移清单过大')
            manifest = json.loads(archive.read(manifest_info))
            if manifest.get('schema') != 1 or not isinstance(manifest.get('entries'),dict): raise ValueError('迁移清单版本无效')
            expected = set(manifest['entries'])
            if expected | {'manifest.json'} != {info.filename for info in infos} or DATABASE not in expected: raise ValueError('迁移文件清单不完整')
            windows_names = set()
            for relative in expected:
                item = PurePosixPath(relative)
                if str(item) != relative or item.is_absolute() or any(part in ('','.','..') or ':' in part or '\\' in part or part.endswith((' ','.')) for part in item.parts) or item.parts[0] not in NAMES: raise ValueError('迁移包路径越界')
                if item.parts[0] == DATABASE and len(item.parts) != 1: raise ValueError('数据库路径无效')
                if any(re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])', part.split('.')[0], re.I) for part in item.parts): raise ValueError('迁移包包含Windows保留设备名称')
                folded = relative.casefold()
                if folded in windows_names: raise ValueError('迁移包含大小写冲突路径')
                windows_names.add(folded)
                info = archive.getinfo(relative)
                if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16) or info.file_size > 256 * 1024 * 1024: raise ValueError('迁移包文件类型或大小无效')
                data = archive.read(info); record = manifest['entries'][relative]
                if len(data) != record['size'] or hashlib.sha256(data).hexdigest() != record['sha256']: raise ValueError('迁移资料校验失败')
                target = destination.joinpath(*item.parts); target.parent.mkdir(parents=True,exist_ok=True); target.write_bytes(data)
        validate_database(destination / DATABASE)
        with closing(connect(destination / DATABASE)) as db, db:
            db.execute("DELETE FROM documents WHERE id IN ('credentials','credential_backups','web_credential','cognition_diagnostics')")
            db.execute('INSERT INTO documents(id,value) VALUES (?,?)',('credentials',json.dumps(credentials)))
            source_roots = [value.replace('\\','/').rstrip('/') for value in manifest.get('source_roots',[manifest.get('source_root','')]) if isinstance(value,str)]
            # Conversation text and persona prompts are never string-replaced.
            for table, column in [('knowledge_libraries','directory'),('knowledge_files','path'),('conversations','workspace_path')]:
                columns = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
                if column not in columns: continue
                for rowid, value in db.execute(f'SELECT rowid,{column} FROM {table}').fetchall():
                    normalized = value.replace('\\','/') if isinstance(value,str) else ''
                    for source_root in source_roots:
                        if source_root and (normalized.casefold() == source_root.casefold() or normalized.casefold().startswith(source_root.casefold()+'/')):
                            relative = normalized[len(source_root):].lstrip('/')
                            if '..' in PurePosixPath(relative).parts: raise ValueError('资料目录元信息越界')
                            db.execute(f'UPDATE {table} SET {column}=? WHERE rowid=?',(str(final_root / relative),rowid))
                            break
        db.close()
        validate_database(destination / DATABASE)
        return {'files':len(expected)}
    except BaseException:
        if destination.resolve().parent == final_root.resolve() and destination.name.startswith('.migration-stage-'): shutil.rmtree(destination)
        raise


def identifier(name: str) -> str:
    """Quote a SQLite identifier from the local database schema."""
    return '"' + name.replace('"', '""') + '"'


def replace_module_table(db: sqlite3.Connection, table: str, source_names: set[str], target_names: set[str]) -> None:
    """Copy the selected table, preserving row IDs used by application cursors."""
    if table not in target_names:
        if table in source_names:
            raise ValueError('目标账号数据库需先通过当前版本初始化')
        return
    name = identifier(table)
    db.execute(f'DELETE FROM main.{name}')
    if table not in source_names:
        return
    source_columns = {row[1] for row in db.execute(f'PRAGMA incoming.table_info({name})')}
    target_columns = list(db.execute(f'PRAGMA main.table_info({name})'))
    if not source_columns.issubset({row[1] for row in target_columns}):
        raise ValueError('目标账号数据库版本低于备份')
    columns = [identifier(row[1]) for row in target_columns if row[1] in source_columns]
    has_integer_key = any(row[5] == 1 and row[2].upper() == 'INTEGER' for row in target_columns)
    if not has_integer_key:
        columns.insert(0, 'rowid')
    fields = ', '.join(columns)
    db.execute(f'INSERT INTO main.{name} ({fields}) SELECT {fields} FROM incoming.{name}')


def stage_modules(source: Path, target: Path, destination: Path, modules: list[str]) -> dict:
    """Overlay selected modules on a SQLite snapshot of the offline destination account."""
    if not isinstance(modules, list) or not modules or any(not isinstance(value, str) or value not in MODULES for value in modules):
        raise ValueError('请选择有效的恢复模块')
    if len(set(modules)) != len(modules):
        raise ValueError('恢复模块重复')
    if ('chat' in modules) != ('memory' in modules):
        raise ValueError('对话与记忆、认知图谱必须一并恢复')
    database = target / DATABASE
    if not database.is_file() or database.is_symlink() or database.is_junction():
        raise ValueError('请先登录目标账号初始化其数据')
    destination.mkdir()
    staged_db = destination / DATABASE
    with closing(connect(database, True)) as original, closing(sqlite3.connect(staged_db)) as copy:
        original.backup(copy)
    with closing(connect(staged_db)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('PRAGMA journal_mode=DELETE')
        db.execute('ATTACH DATABASE ? AS incoming', ((source / DATABASE).resolve().as_uri() + '?mode=ro',))
        source_names = {row[0] for row in db.execute("SELECT name FROM incoming.sqlite_master WHERE type='table'")}
        target_names = {row[0] for row in db.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
        previous_violations = set(db.execute('PRAGMA main.foreign_key_check'))
        with db:
            for module in modules:
                tables, documents, _ = MODULES[module]
                for table in tables:
                    replace_module_table(db, table, source_names, target_names)
                if documents:
                    placeholders = ','.join('?' for _ in documents)
                    db.execute(f'DELETE FROM main.documents WHERE id IN ({placeholders})', documents)
                    db.execute(f'INSERT INTO main.documents SELECT id,value FROM incoming.documents WHERE id IN ({placeholders})', documents)
            if set(db.execute('PRAGMA main.foreign_key_check')) - previous_violations:
                raise ValueError('恢复会产生无效的数据引用')
    validate_database(staged_db)
    directories = [name for module in modules for name in MODULES[module][2]]
    for name in directories:
        if (source / name).is_dir():
            (source / name).rename(destination / name)
    return {'directories': directories}


def main() -> None:
    """Private process protocol; never print input, credentials or arbitrary exception values."""
    import sys
    try:
        value = json.load(sys.stdin)
        if value['action'] == 'snapshot': result = snapshot(Path(value['source']),Path(value['output']))
        elif value['action'] == 'stage': result = stage(Path(value['archive']),Path(value['destination']),value['credentials'],Path(value['final_root']))
        elif value['action'] == 'select': result = stage_modules(Path(value['source']), Path(value['final_root']), Path(value['destination']), value['modules'])
        else: raise ValueError('不支持的迁移操作')
        print(json.dumps({'ok':True,**result},ensure_ascii=False))
    except Exception:
        print(json.dumps({'ok':False,'error':'迁移资料检查失败，请检查版本、文件、链接及大小限制'},ensure_ascii=False)); sys.exit(1)


if __name__ == '__main__': main()
