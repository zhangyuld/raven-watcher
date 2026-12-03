"""Conservative extraction-envelope compatibility without inventing facts or citations."""
import json
import re
from pydantic import ValidationError
from app.modules.cognition.contracts import Candidates

OUTPUT_LIMIT = 30000
CANDIDATE_KEYS = ('memories', 'entities', 'relations')


class CandidateFormatError(ValueError):
    """A bounded field-oriented error safe to display without rejected input values."""


def scan_objects(output: str) -> tuple[list[dict], json.JSONDecodeError | None]:
    """Find JSON objects while preserving line and column offsets in the original text."""
    raw = re.sub(r'<think>.*?</think>', lambda match: re.sub(r'[^\r\n]', ' ', match[0]), output, flags=re.S)
    decoder = json.JSONDecoder()
    objects = []
    syntax_error = None
    position = 0
    while position < len(raw):
        start = raw.find('{', position)
        if start < 0:
            break
        try:
            value, end = decoder.raw_decode(raw, start)
            if isinstance(value, dict): objects.append(value)
            position = end
        except json.JSONDecodeError as error:
            if syntax_error is None:
                syntax_error = error
            position = start + 1
    return objects, syntax_error


def unwrap_candidates(value: dict) -> dict:
    """Resolve supported envelopes without normalizing any candidate field values."""
    if len(value) == 1 and next(iter(value)) in {'data', 'result', 'candidates'}:
        inner = next(iter(value.values()))
        if isinstance(inner, dict):
            return inner
    return value


def describe_output(output: str) -> dict:
    """Preview observed fields and locate syntax failures without repairing the response."""
    try:
        objects, error = scan_objects(output)
    except (ValueError, RecursionError):
        return {'object_count': None, 'fields': [], 'syntax': None}
    syntax = None
    if error:
        syntax = {'line': error.lineno, 'column': error.colno, 'message': error.msg,
                  'excerpt': output[max(0, error.pos - 60):error.pos + 60]}
    fields = []
    if len(objects) == 1 and error is None:
        value = unwrap_candidates(objects[0])
        for key in CANDIDATE_KEYS:
            if key not in value:
                status, rendered = 'missing', ''
            else:
                entry = value[key]
                status = ('array' if entry else 'empty') if isinstance(entry, list) else 'invalid'
                rendered = json.dumps(entry, ensure_ascii=False).encode('utf-8', 'backslashreplace').decode('utf-8')
            fields.append({'name': key, 'status': status, 'value': rendered})
    return {'object_count': len(objects), 'fields': fields, 'syntax': syntax}


def parse_candidates(output: str, mode: str) -> Candidates:
    """Accept one unambiguous object, harmless optional nulls and common field envelopes."""
    if len(output) > OUTPUT_LIMIT:
        raise CandidateFormatError('提取输出超过30000字符')
    try:
        objects, syntax_error = scan_objects(output)
    except (ValueError, RecursionError):
        raise CandidateFormatError('JSON 数值或嵌套深度超出解析范围') from None
    if len(objects) > 1:
        raise CandidateFormatError(f'发现 {len(objects)} 个 JSON 对象；只允许一个提取对象')
    if syntax_error and (not objects or not any(key in unwrap_candidates(objects[0]) for key in CANDIDATE_KEYS)):
        raise CandidateFormatError(f'JSON 语法错误（第 {syntax_error.lineno} 行，第 {syntax_error.colno} 列）')
    if len(objects) != 1:
        raise CandidateFormatError('未找到 JSON 对象；需要包含 memories、entities 或 relations')
    value = unwrap_candidates(objects[0])
    if not any(key in value for key in CANDIDATE_KEYS):
        raise CandidateFormatError('根对象缺少memories/entities/relations提取数组')
    allowed = {'memories': {'category', 'key', 'content', 'expires_at', 'persona_id', 'quote'}, 'entities': {'name', 'entity_type', 'aliases', 'quote'}, 'relations': {'subject', 'predicate', 'object', 'quote'}}
    value = {key: value.get(key) if value.get(key) is not None else [] for key in allowed}
    for key, fields in allowed.items():
        if not isinstance(value[key], list):
            raise CandidateFormatError(key + '必须为数组')
        for index, item in enumerate(value[key]):
            if not isinstance(item, dict):
                raise CandidateFormatError(f'{key}[{index}]必须为对象')
            # Extra prose/scoring fields are not evidence and never reach persistence.
            item = {field: entry for field, entry in item.items() if field in fields}
            for field in ('expires_at', 'persona_id'):
                if field in fields and item.get(field) is None: item[field] = ''
            if 'aliases' in fields:
                if item.get('aliases') is None: item['aliases'] = []
                elif isinstance(item['aliases'], str): item['aliases'] = [part.strip() for part in re.split('[、,，;；]', item['aliases']) if part.strip()]
            value[key][index] = item
    try:
        candidates = Candidates.model_validate(value)
    except ValidationError as error:
        labels = {'missing': '缺少必填字段', 'string_type': '应为字符串', 'list_type': '应为数组', 'string_too_short': '内容不能为空', 'string_too_long': '文本超过长度限制', 'too_long': '条目数量超过限制', 'value_error': '字段值或日期无效'}
        issues = ['.'.join(str(part) for part in entry['loc']) + '：' + labels.get(entry['type'],entry['type']) for entry in error.errors(include_input=False)[:8]]
        raise CandidateFormatError('候选字段校验失败：' + '；'.join(issues)) from None
    if mode == 'memory' and (candidates.entities or candidates.relations) or mode == 'graph' and candidates.memories:
        raise CandidateFormatError('返回了不属于本次提取类型的候选')
    return candidates
