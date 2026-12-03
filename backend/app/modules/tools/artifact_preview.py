"""Bounded readonly projections of host-registered generated documents."""
from pathlib import Path
import codecs
from app.modules.knowledge.documents import parse_document

MAX_PREVIEW = 100_000
TEXT_EXTENSIONS = {".md", ".markdown", ".txt", ".json", ".py", ".js", ".ts", ".css", ".html", ".xml", ".yaml", ".yml", ".log"}


def preview_artifact(path: Path, name: str) -> dict:
    """Extract a capped text projection without executing document content."""
    extension = Path(name).suffix.lower()
    if extension in TEXT_EXTENSIONS:
        with path.open("rb") as stream:
            data = stream.read(MAX_PREVIEW * 4 + 4)
        bounded = path.stat().st_size > len(data)
        try:
            text = codecs.getincrementaldecoder("utf-8-sig")().decode(data, final=not bounded)
        except UnicodeDecodeError:
            text = codecs.getincrementaldecoder("gb18030")().decode(data, final=not bounded)
        if "\x00" in text:
            raise ValueError("文件不是有效文本，请下载查看")
    elif extension in {".docx", ".xlsx", ".xls", ".csv", ".tsv", ".pdf"}:
        if path.stat().st_size > 20 * 1024 * 1024:
            raise ValueError("文件超过 20 MB 预览上限，请下载查看")
        sections = parse_document(path.read_bytes(), extension, allow_empty_pdf=True)
        text = "\n\n".join(f"{section['locator']}\n{section['text']}" for section in sections)
    else:
        raise ValueError("此格式暂不支持预览，请下载查看")
    return {"kind": "markdown" if extension in {".md", ".markdown"} else "text", "text": text[:MAX_PREVIEW], "truncated": len(text) > MAX_PREVIEW or (extension in TEXT_EXTENSIONS and path.stat().st_size > MAX_PREVIEW * 4 + 4)}


def retain_final_artifacts(activities: list[dict]) -> None:
    """Keep the last successful snapshot per output path within one assistant turn."""
    seen: set[str] = set()
    for activity in reversed(activities):
        retained: list[dict] = []
        for artifact in reversed(activity.get("artifacts", [])):
            key = artifact.get("output_key") or artifact["id"]
            if key not in seen:
                retained.append(artifact)
                seen.add(key)
        if "artifacts" in activity:
            activity["artifacts"] = list(reversed(retained))
