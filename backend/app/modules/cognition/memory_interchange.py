"""Explicit, bounded spreadsheet import for persona-scoped long-term memories."""
import io
import time
from openpyxl import Workbook
from app.modules.cognition.contracts import MemoryInput
from app.modules.cognition.interchange import GraphInterchange
from app.modules.cognition.retention import GraphRetention
from app.modules.cognition.service import CognitionService


class MemoryInterchange(GraphInterchange):
    """Reuse the existing workbook bounds and preview lifecycle without importing graph rows."""

    headers = {'记忆': ['所属人格', '分类', '记忆键', '内容', '有效期', '是否重要', '是否长久保留']}

    def __init__(self, service: CognitionService) -> None:
        super().__init__(service.repo)
        self.service = service

    def template(self) -> bytes:
        """Include current persona identities and separate instructions from importable data."""
        book = Workbook(); instructions = book.active; instructions.title = '说明'
        for text in ['填写记忆工作表，保留第一行列名；每个文件最多1000行、2MB。', '所属人格填准确ID或唯一名称；留空或填“用户通用”表示通用记忆，不会自动创建人格。', '分类、记忆键、内容必填；有效期可留空或填ISO日期时间。过期记忆保存但不参与检索。', '是否重要填是/否，留空默认否；是否长久保留填是/否，留空默认是。', '完全重复内容跳过，同人格同分类同键的不同内容保留并列，不覆盖旧值。', '导入记录作为独立人工来源保存。预览确认后只导入有效行；不支持公式、宏或图片。']:
            instructions.append([text])
        instructions.append(['当前人格ID', '人格名称'])
        for profile in self.service.preferences.get().personas:
            instructions.append([profile.id, profile.name])
        instructions.column_dimensions['A'].width = 110; instructions.column_dimensions['B'].width = 28
        sheet = book.create_sheet('记忆'); sheet.append(self.headers['记忆']); sheet.freeze_panes = 'A2'
        for column in sheet.columns: sheet.column_dimensions[column[0].column_letter].width = 26
        sheet.column_dimensions['D'].width = 60
        output = io.BytesIO(); book.save(output)
        return output.getvalue()

    @staticmethod
    def flag(value: str, default: bool) -> bool:
        """Normalize explicit spreadsheet booleans while rejecting mistyped protection choices."""
        if not value: return default
        if value.casefold() in {'是', 'true', '1'}: return True
        if value.casefold() in {'否', 'false', '0'}: return False
        raise ValueError('重要/长久保留请填是或否')

    def validate(self, rows: dict) -> tuple[list[dict], list[dict]]:
        """Resolve owners and classify duplicates or parallel facts without writes."""
        profiles = self.service.preferences.get().personas
        available = {profile.id for profile in profiles}
        existing = self.repo.all('memory')
        fields = ('persona_id', 'category', 'key', 'content', 'expires_at')
        signatures = {tuple(item.get(key, '') for key in fields) for item in existing}
        keys = {(item.get('persona_id', ''), item['category'], item['key']) for item in existing}
        report, actions = [], []
        for row, cells in rows['记忆']:
            entry = {'sheet': '记忆', 'row': row, 'status': 'valid', 'message': cells[2]}
            try:
                owner = cells[0]
                if owner in {'', '用户通用', '通用'}: owner = ''
                elif owner not in available:
                    matches = [profile.id for profile in profiles if profile.name == owner]
                    if len(matches) != 1: raise ValueError('所属人格不存在或名称不唯一，请填写准确人格ID')
                    owner = matches[0]
                value = MemoryInput(persona_id=owner, category=cells[1], key=cells[2], content=cells[3], expires_at=cells[4]).model_dump()
                pinned, retained = self.flag(cells[5], False), self.flag(cells[6], True)
                signature = tuple(value[key] for key in fields)
                key = (owner, value['category'], value['key'])
                if signature in signatures:
                    entry.update(status='skipped', message=cells[2] + '：相同内容已存在，未覆盖')
                else:
                    entry['message'] += '：保留并列事实，不覆盖旧值' if key in keys else '：新增记忆'
                    signatures.add(signature); keys.add(key)
                    actions.append({'value': value, 'pinned': pinned, 'retained': retained})
            except ValueError as error:
                entry.update(status='invalid', message=str(error)[:400])
            report.append(entry)
        return report, actions

    def confirm(self, identity: str) -> dict:
        """Revalidate live owners and publish explicit manual assertions atomically."""
        preview = self.previews.get(identity)
        if not preview or preview['expires'] <= time.monotonic(): raise ValueError('预览已过期，请重新选择文件')
        self.repo.reconcile()
        report, actions = self.validate(preview['rows'])
        if report != preview['report'] or actions != preview['actions']:
            raise ValueError('记忆或人格数据已变化，请重新预览后导入')
        result = {'memories': 0, 'skipped': sum(item['status'] == 'skipped' for item in report), 'invalid': sum(item['status'] == 'invalid' for item in report)}
        with self.repo.transaction():
            for action in actions:
                saved = self.repo.save('memory', action['value'], reconcile=False)
                # The approved preview explicitly accepts parallel and historical expired facts.
                self.repo.set_status(saved['id'], 'confirmed')
                self.repo.mark_reviewed(saved['id'])
                self.service.governance.store(saved['id'], {**self.service.governance.read(saved['id']), 'pinned': action['pinned']})
                if action['retained']: GraphRetention(self.repo).set('memory', saved['id'], True, reconcile=False)
                result['memories'] += 1
        self.repo.reconcile(); self.previews.pop(identity, None)
        if self.service.memory: self.service.memory.sync()
        return result
