"""Bounded XLSX templates, non-mutating previews and explicit atomic graph imports."""
import io
import re
import time
import zipfile
from uuid import uuid4
from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from xml.etree.ElementTree import ParseError
from app.modules.cognition.contracts import EntityInput, RelationInput
from app.modules.cognition.retention import GraphRetention
from app.modules.cognition.repository import CognitionRepository

HEADERS = {'实体': ['名称', '类型', '别名（顿号分隔）'], '关系': ['起点名称', '起点类型', '关系', '终点名称', '终点类型', '说明', '生效时间', '失效时间']}


class GraphInterchange:
    """Keep previews local to the authenticated account and revalidate before publication."""

    headers = HEADERS

    def __init__(self, repo: CognitionRepository) -> None:
        self.repo = repo
        self.previews: dict[str, dict] = {}

    def template(self) -> bytes:
        """Produce an empty template with instructions separate from importable rows."""
        book = Workbook()
        sheet = book.active; sheet.title = '说明'
        for text in ['填写实体、关系工作表，保留第一行列名；示例不要填写到数据表中。', '实体：名称=项目 A，类型=项目；名称=任务 B，类型=任务。', '关系：起点名称=项目 A，起点类型=项目，关系=包含，终点名称=任务 B，终点类型=任务。', '端点按名称+类型准确匹配；可引用本次实体表或已确认实体。重复行跳过，不覆盖已有数据。', '时间为可选ISO日期时间，如2026-11-05T12:00:00+08:00；导入数据作为独立人工来源保存。', '每张数据表最多1000行；不支持公式、宏或图片。预览后只导入校验通过的行。']:
            sheet.append([text])
        sheet.column_dimensions['A'].width = 110
        for title, headers in HEADERS.items():
            sheet = book.create_sheet(title); sheet.append(headers); sheet.freeze_panes = 'A2'
            for column in sheet.columns:
                sheet.column_dimensions[column[0].column_letter].width = 24
        output = io.BytesIO(); book.save(output)
        return output.getvalue()

    def parse(self, data: bytes) -> dict:
        """Reject oversized archives and formulas before reading bounded plain cell values."""
        if not data or len(data) > 2 * 1024 * 1024:
            raise ValueError('请选择不超过2MB的xlsx文件')
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if len(archive.infolist()) > 100 or sum(item.file_size for item in archive.infolist()) > 12 * 1024 * 1024:
                    raise ValueError('Excel解压后内容过大')
                if any('vbaproject' in item.filename.lower() or item.filename.startswith('xl/media/') for item in archive.infolist()):
                    raise ValueError('模板不支持宏或图片')
            book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
            rows = {}
            try:
                for name, headers in self.headers.items():
                    if name not in book.sheetnames:
                        raise ValueError('请使用模板中的工作表：' + '、'.join(self.headers))
                    sheet = book[name]
                    if (sheet.max_row or 0) > 1001 or (sheet.max_column or 0) > len(headers):
                        raise ValueError('数据表最多1000行，请保留模板列结构')
                    values = list(sheet.iter_rows(max_row=min(sheet.max_row or 1, 1002), max_col=len(headers), values_only=True))
                    if not values or list(values[0][:len(headers)]) != headers:
                        raise ValueError('模板列名已变更，请重新下载模板')
                    rows[name] = []
                    for index, values_row in enumerate(values[1:], 2):
                        values_row = list(values_row) + [''] * (len(headers) - len(values_row))
                        if not any(value is not None and str(value).strip() for value in values_row):
                            continue
                        text = [str(value).strip() if value is not None else '' for value in values_row[:len(headers)]]
                        if any(value.startswith('=') for value in text) or any(len(value) > 4000 for value in text):
                            raise ValueError(f'{name}第{index}行包含公式或超长内容')
                        rows[name].append((index, text))
            finally:
                book.close()
            return rows
        except (zipfile.BadZipFile, KeyError, OSError, InvalidFileException, ParseError, TypeError, SyntaxError) as error:
            raise ValueError('文件不是有效的Excel模板') from error

    def validate(self, rows: dict) -> tuple[list[dict], list[dict]]:
        """Resolve unambiguous confirmed endpoints and classify rows without writing facts."""
        entities = {}
        for item in self.repo.all('entity'):
            key = (item['name'].casefold(), item['entity_type'].casefold())
            entities.setdefault(key, []).append(item)
        report, actions = [], []
        for row, cells in rows['实体']:
            entry = {'sheet': '实体', 'row': row, 'status': 'valid', 'message': cells[0]}
            try:
                value = EntityInput(name=cells[0], entity_type=cells[1], aliases=[word.strip() for word in re.split('[、，,]', cells[2]) if word.strip()]).model_dump()
                key = (value['name'].casefold(), value['entity_type'].casefold())
                matches = entities.get(key, [])
                if matches:
                    if len(matches) != 1 or matches[0]['status'] != 'confirmed':
                        raise ValueError('存在同名歧义或未确认实体，请先维护实体')
                    entry.update(status='skipped', message=cells[0] + '：实体已存在，未覆盖')
                else:
                    entities[key] = [{'id': '', 'status': 'confirmed', **value}]
                    actions.append({'kind': 'entity', 'value': value})
            except ValueError as error:
                entry.update(status='invalid', message=str(error)[:400])
            report.append(entry)
        edges = {(item['subject_id'], item['predicate'].strip(), item['object_id']) for item in self.repo.all('relation') if item['status'] == 'confirmed'}
        new_edges = set()
        for row, cells in rows['关系']:
            entry = {'sheet': '关系', 'row': row, 'status': 'valid', 'message': f'{cells[0]} → {cells[2]} → {cells[3]}'}
            try:
                keys = [(cells[0].casefold(), cells[1].casefold()), (cells[3].casefold(), cells[4].casefold())]
                endpoints = [entities.get(key, []) for key in keys]
                if any(len(items) != 1 or items[0]['status'] != 'confirmed' for items in endpoints):
                    raise ValueError('端点不存在、未确认或有同名歧义，请填写准确名称及类型')
                if keys[0] == keys[1]:
                    raise ValueError('关系两端不能是同一个实体')
                value = RelationInput(subject_id=endpoints[0][0]['id'] or 'new-subject', predicate=cells[2], object_id=endpoints[1][0]['id'] or 'new-object', note=cells[5], valid_from=cells[6], valid_until=cells[7]).model_dump()
                signature = (keys[0], value['predicate'], keys[1])
                if signature in new_edges or (value['subject_id'], value['predicate'], value['object_id']) in edges:
                    entry.update(status='skipped', message=entry['message'] + '：关系已存在，未覆盖')
                else:
                    new_edges.add(signature)
                    actions.append({'kind': 'relation', 'value': value, 'endpoints': keys})
            except ValueError as error:
                entry.update(status='invalid', message=str(error)[:400])
            report.append(entry)
        return report, actions

    def preview(self, data: bytes) -> dict:
        """Cache a short-lived bounded preview without importing any records."""
        self.repo.reconcile()
        self.previews = {key: value for key, value in self.previews.items() if value['expires'] > time.monotonic()}
        if len(self.previews) >= 5:
            self.previews.pop(next(iter(self.previews)))
        rows = self.parse(data)
        report, actions = self.validate(rows)
        if not report:
            raise ValueError('模板没有可预览的数据')
        identity = uuid4().hex
        self.previews[identity] = {'expires': time.monotonic() + 900, 'rows': rows, 'report': report, 'actions': actions}
        return {'preview_id': identity, 'items': report, 'valid': sum(item['status'] == 'valid' for item in report), 'skipped': sum(item['status'] == 'skipped' for item in report), 'invalid': sum(item['status'] == 'invalid' for item in report)}

    def confirm(self, identity: str) -> dict:
        """Revalidate live data and publish all valid rows atomically, never overwriting facts."""
        preview = self.previews.get(identity)
        if not preview or preview['expires'] <= time.monotonic():
            raise ValueError('预览已过期，请重新选择文件')
        self.repo.reconcile()
        report, actions = self.validate(preview['rows'])
        if report != preview['report'] or actions != preview['actions']:
            raise ValueError('图谱数据已变化，请重新预览后导入')
        counts = {'entities': 0, 'relations': 0, 'skipped': sum(item['status'] == 'skipped' for item in report), 'invalid': sum(item['status'] == 'invalid' for item in report)}
        with self.repo.transaction():
            endpoints = {(item['name'].casefold(), item['entity_type'].casefold()): item['id'] for item in self.repo.all('entity') if item['status'] == 'confirmed'}
            for action in actions:
                value = dict(action['value'])
                if action['kind'] == 'relation':
                    value['subject_id'], value['object_id'] = [endpoints[tuple(key)] for key in action['endpoints']]
                saved = self.repo.save(action['kind'], value, reconcile=False)
                if action['kind'] == 'relation':
                    GraphRetention(self.repo).set('relation', saved['id'], True, reconcile=False)
                if action['kind'] == 'entity':
                    endpoints[(saved['name'].casefold(), saved['entity_type'].casefold())] = saved['id']
                counts['entities' if action['kind'] == 'entity' else 'relations'] += 1
        self.repo.reconcile()
        self.previews.pop(identity, None)
        return counts
