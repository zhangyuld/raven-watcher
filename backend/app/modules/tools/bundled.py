"""Curated tool catalog, persisted activation and generated-file references."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import uuid
from typing import Any
from jsonschema import Draft202012Validator


class BundledTools:
    """Keep shipped source immutable and user activation separate from the catalog."""

    def __init__(self, source: Path, storage: Path) -> None:
        """Load the curated catalog only from application resources."""
        self.source, self.storage = source, storage
        self.state = storage / "bundled-enabled.json"
        self.artifacts = storage / "artifacts"
        path = source / "catalog.json"
        self.entries: list[dict[str, Any]] = []
        if path.exists():
            for item in json.loads(path.read_text(encoding="utf-8"))["tools"]:
                script = source / item["script"]
                if script.resolve().parent != source.resolve() or not script.is_file():
                    raise ValueError("内置工具入口无效")
                Draft202012Validator.check_schema(item["parameters"])
                version = hashlib.sha256(script.read_bytes()).hexdigest()[:12]
                self.entries.append({**item, "version": version, "builtin": True, "configurable": True, "kind": "bundled"})

    def list(self) -> list[dict[str, Any]]:
        """Read activation on every turn so settings immediately take effect."""
        try:
            state = json.loads(self.state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        return [{**item, "enabled": state.get(item["name"], item["enabled"]) is True} for item in self.entries]

    def set_enabled(self, name: str, enabled: bool) -> None:
        """Persist reviewed activation without editing bundled manifests."""
        state = {item["name"]: item["enabled"] for item in self.list()}
        state[name] = enabled
        temporary = self.state.with_suffix(".tmp")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        temporary.replace(self.state)

    def capture_artifact(self, name: str, result: dict[str, Any]) -> dict[str, Any]:
        """Snapshot successful generated files; never expose arbitrary model-supplied paths."""
        writers = {"write_text", "write_document", "write_spreadsheet", "draw_chart", "filter_table", "pivot_table", "lookup_table", "dedupe_table", "clean_table"}
        raw = result.get("out_path") or (result.get("path") if name in {"write_text", "write_document", "write_spreadsheet", "draw_chart"} else None)
        if name not in writers or not isinstance(raw, str) or result.get("ok") is False:
            return result
        path = Path(raw)
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 50 * 1024 * 1024:
            return result
        self.artifacts.mkdir(exist_ok=True)
        identity = uuid.uuid4().hex
        shutil.copyfile(path, self.artifacts / identity)
        output_key = hashlib.sha256(os.path.normcase(str(path.resolve())).encode("utf-8")).hexdigest()
        metadata = {"id": identity, "name": path.name, "size": path.stat().st_size, "preview": path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".md", ".markdown", ".txt", ".docx", ".xlsx", ".xls", ".csv", ".tsv", ".json", ".py", ".js", ".ts", ".css", ".html", ".xml", ".yaml", ".yml", ".log"}, "output_key": output_key}
        (self.artifacts / f"{identity}.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
        return {**result, "artifacts": [metadata]}

    def artifact(self, identity: str) -> tuple[Path, dict[str, Any]]:
        """Resolve only host-issued immutable artifact identifiers."""
        if not re.fullmatch(r"[0-9a-f]{32}", identity):
            raise ValueError("文件不存在")
        path = self.artifacts / identity
        try:
            metadata = json.loads((self.artifacts / f"{identity}.json").read_text(encoding="utf-8"))
            if not path.is_file():
                raise OSError()
        except (OSError, ValueError) as error:
            raise ValueError("生成文件已移除") from error
        return path, metadata
