"""Declarative compositions of bounded read-only capabilities; no generated code execution."""

import copy
import json
from collections.abc import Awaitable, Callable
from jsonschema import Draft202012Validator
from app.contracts import WorkflowDraft


def resolve(value: object, params: dict, results: list[dict], depth: int = 0) -> object:
    """Resolve exact JSON references such as {'$ref': 'params.query'} or 'steps.0.results.0.url'."""
    if depth > 20:
        raise ValueError("流程参数嵌套过深")
    if isinstance(value, dict):
        if set(value) == {"$ref"}:
            path = value["$ref"]
            if not isinstance(path, str) or len(path) > 500:
                raise ValueError("流程引用无效")
            parts = path.split(".")
            target: object = params if parts[0] == "params" else results if parts[0] == "steps" else None
            try:
                for part in parts[1:]:
                    target = target[int(part)] if isinstance(target, list) else target[part]
            except (TypeError, KeyError, IndexError, ValueError) as error:
                raise ValueError("流程引用不存在，只能引用入参和已完成步骤") from error
            if target is None:
                raise ValueError("流程引用需以 params 或 steps 开头")
            return copy.deepcopy(target)
        return {key: resolve(item, params, results, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, params, results, depth + 1) for item in value]
    return value


async def execute_workflow(draft: WorkflowDraft, arguments: dict, execute: Callable[[str, dict], Awaitable[str]]) -> dict:
    """Validate input and execute at most six allowlisted read-only steps."""
    Draft202012Validator.check_schema(draft.parameters)
    if draft.parameters.get("type") != "object" or len(json.dumps(draft.model_dump())) > 60000:
        raise ValueError("流程需使用 object 参数结构，定义不能超过 60KB")
    validate_schema(draft.parameters)
    Draft202012Validator(draft.parameters).validate(arguments)
    results: list[dict] = []
    for step in draft.steps:
        resolved = resolve(step.arguments, arguments, results)
        result = json.loads(await execute(step.tool, resolved))
        if not isinstance(result, dict) or result.get("error"):
            raise ValueError("流程试运行失败，未保存工具")
        if step.tool == "web_search" and not result.get("results"):
            raise ValueError("流程搜索未获得结果，请调整查询后再验证，未保存工具")
        results.append(result)
    return {"steps": results, "result": results[-1]}


def validate_schema(value: object, depth: int = 0) -> None:
    """Reject external schema retrieval, executable regexes and excessive schema nesting."""
    if depth > 15:
        raise ValueError("流程参数 Schema 嵌套过深")
    if isinstance(value, dict):
        if "$ref" in value or "pattern" in value or "patternProperties" in value:
            raise ValueError("受控流程参数不支持 Schema 引用或正则表达式，请使用直接字段类型")
        for item in value.values():
            validate_schema(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            validate_schema(item, depth + 1)
