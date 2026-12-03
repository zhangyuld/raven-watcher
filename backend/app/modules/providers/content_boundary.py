"""Spark-specific answer boundaries; literal code examples remain untouched."""

import re


def spark_boundary_enabled(model: str) -> bool:
    """Limit the compatibility rule to the verified Spark model ID."""
    return model.lower().rsplit('/', 1)[-1] == 'spark-x2.6'


def clean_spark_content(content: str) -> str:
    """Discard tagged drafts, including prefixes before an orphan closing tag."""
    output: list[str] = []
    thinking = False
    position = 0
    tokens = re.finditer(r'```[\s\S]*?(?:```|\Z)|`[^`\n]*`|</?think>', content, re.I)
    for token in tokens:
        if not thinking:
            output.append(content[position:token.start()])
        value = token.group()
        if value.lower() == '<think>':
            thinking = True
        elif value.lower() == '</think>':
            if not thinking:
                output.clear()
            thinking = False
        elif not thinking:
            output.append(value)
        position = token.end()
    if not thinking:
        output.append(content[position:])
    return ''.join(output)
