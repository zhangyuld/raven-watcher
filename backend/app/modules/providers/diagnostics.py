"""Bounded exception locations without credentials, model text or exception messages."""

import json
import traceback
from pathlib import Path
from app.infrastructure.storage import now
from app.modules.providers.images import ImageUpstreamError


def record_failure(directory: Path, run_id: str, error: Exception) -> None:
    """Keep code locations for failed runs without serializing exception values or locals."""
    try:
        folder = directory / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "model-errors.jsonl"
        if path.exists() and path.stat().st_size >= 1024 * 1024:
            path.replace(folder / "model-errors.1.jsonl")
        frames = [{"file": Path(frame.filename).name, "function": frame.name, "line": frame.lineno}
                  for frame in traceback.extract_tb(error.__traceback__)[-8:]]
        row = {"created_at": now(), "run_id": run_id, "exception": type(error).__name__, "frames": frames}
        if isinstance(error, ImageUpstreamError):
            row["upstream"] = error.diagnostics
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass
