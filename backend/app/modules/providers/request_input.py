"""Project the outgoing provider input into account-local, displayable text."""

import json
import re
from typing import Any, Literal

from app.contracts import ModelInputEntry, ModelInputRequest

RequestStage = Literal["intent", "reply", "tool", "image"]
ATTACHMENT_HEADER = re.compile(r'(\n\[附件 [0-9a-f]{32}，文件名 "(?:[^"\\]|\\.)*"\]\n)')
ATTACHMENT_EXCERPT = re.compile(r'^共\d+字符；以下为节选，完整内容可用attachment_read分页或定位关键词。\n')


def without_attachment_excerpts(text: str) -> str:
    """Keep file names while omitting document excerpts projected into user input."""
    sections = ATTACHMENT_HEADER.split(text)
    for index in range(2, len(sections), 2):
        if ATTACHMENT_EXCERPT.match(sections[index]):
            sections[index] = "[文档节选]\n"
    return "".join(sections)


def input_text(content: Any) -> str:
    """Preserve text blocks and replace media payloads with type placeholders."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind in {"text", "input_text", "output_text", "refusal"}:
            text = block.get("text", block.get("refusal"))
            if isinstance(text, str):
                parts.append(text)
        elif kind in {"image_url", "input_image", "output_image"}:
            parts.append("[图片]")
        elif kind in {"input_file", "file"}:
            name = block.get("filename")
            parts.append(f"[文件：{name}]" if isinstance(name, str) else "[文件]")
        elif kind in {"input_audio", "audio"}:
            parts.append("[音频]")
    return "\n".join(parts)


def tool_call_entry(function: dict) -> ModelInputEntry:
    """Show the function name and the text arguments sent back to the model."""
    name = function.get("name", "")
    arguments = input_text(function.get("arguments"))
    if name == "run_python" and arguments:
        try:
            values = json.loads(arguments)
        except ValueError:
            arguments = "[未解析的 Python 工具参数]"
        else:
            if isinstance(values, dict) and "source" in values:
                values["source"] = "[一次性脚本]"
                arguments = json.dumps(values, ensure_ascii=False)
    return ModelInputEntry(role="tool_call", content=f"{name}\n{arguments}".rstrip())


def project_model_input(payload: dict, stage: RequestStage) -> ModelInputRequest:
    """Preserve provider order while excluding headers and opaque provider state."""
    source = payload.get("input", payload.get("messages", []))
    entries: list[ModelInputEntry] = []
    if isinstance(source, str):
        entries.append(ModelInputEntry(role="user", content=source))
    else:
        for item in source:
            role = item.get("role")
            kind = item.get("type")
            if isinstance(role, str):
                content = input_text(item.get("content"))
                if role == "user":
                    content = without_attachment_excerpts(content)
                if content:
                    entries.append(ModelInputEntry(role=role, content=content))
                for call in item.get("tool_calls", []):
                    entries.append(tool_call_entry(call["function"]))
            elif kind == "function_call_output":
                entries.append(ModelInputEntry(role="tool", content=input_text(item.get("output"))))
            elif kind == "function_call":
                entries.append(tool_call_entry(item))
            elif kind == "reasoning":
                entries.append(ModelInputEntry(role="reasoning", content="[供应商推理上下文]"))
            elif isinstance(kind, str):
                entries.append(ModelInputEntry(role="provider", content=f"[{kind}]"))
    if stage == "reply" and any(entry.role == "tool" for entry in entries):
        stage = "tool"
    return ModelInputRequest(stage=stage, model=payload["model"], entries=entries)
