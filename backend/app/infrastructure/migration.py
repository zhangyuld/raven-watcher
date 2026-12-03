"""Copy historical user data with a consistent SQLite backup before opening the new store."""

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


def migrate_user_data(destination: Path, candidates: list[Path]) -> bool:
    """Prefer an existing Raven store, otherwise migrate once without modifying the source."""
    database = destination / "raven-watcher.sqlite3"
    if database.exists():
        return False
    source = next((folder for folder in candidates if (folder / "workbench.sqlite3").is_file()), None)
    if source is None:
        return False
    destination.mkdir(parents=True, exist_ok=True)
    names = [] if source.resolve() == destination.resolve() else [name for name in ("tools", "skills", "workspaces", "credential.bin") if (source / name).exists()]
    if any((destination / name).exists() for name in names):
        raise ValueError("新数据目录存在未完成迁移的数据，请保留两侧文件并检查后重试")
    with TemporaryDirectory(prefix=".migration-", dir=destination) as temporary:
        stage = Path(temporary)
        with closing(sqlite3.connect((source / "workbench.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)) as old:
            with closing(sqlite3.connect(stage / database.name)) as new:
                old.backup(new)
                if new.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("历史数据库完整性检查失败，已保留原始数据")
        for name in names:
            item = source / name
            if item.is_dir():
                shutil.copytree(item, stage / name)
            else:
                shutil.copy2(item, stage / name)
        (stage / "migration.json").write_text(json.dumps({"source": str(source), "database": database.name}, ensure_ascii=False), encoding="utf-8")
        moved: list[str] = []
        try:
            for name in [*names, "migration.json", database.name]:
                (stage / name).rename(destination / name)
                moved.append(name)
        except OSError:
            for name in reversed(moved):
                (destination / name).rename(stage / name)
            raise
    return True
