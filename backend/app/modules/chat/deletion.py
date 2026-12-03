"""Source-aware deletion shared by complete conversations and selected turns."""
from app.infrastructure.storage import Storage
from app.modules.chat.attachments import AttachmentService
from app.modules.chat.drafts import ChatDrafts
from app.modules.cognition.service import CognitionService
from app.modules.runs.service import RunManager


class ChatDeletion:
    """Stop affected writers before removing history and reconciling derived memory."""

    def __init__(self, storage: Storage, manager: RunManager, cognition: CognitionService, attachments: AttachmentService, drafts: ChatDrafts) -> None:
        """Reuse the application's repositories and cancellable background services."""
        self.storage, self.manager, self.cognition = storage, manager, cognition
        self.attachments, self.drafts = attachments, drafts

    async def remove(self, conversation_id: str, turn_ids: list[str] | None = None) -> dict:
        """Resolve full turns from all history, never from the client's paginated window."""
        records = self.storage.messages(conversation_id)
        selected = set(turn_ids or [])
        if turn_ids is not None:
            eligible = {item['id'] for item in records if item['role'] == 'user'}
            if not selected or not selected <= eligible:
                raise ValueError('所选消息已删除或不属于此对话，请刷新后重试')
            records = [item for item in records if item['turn_user_id'] in selected]
        identities = {item['id'] for item in records}
        affected = [identity for identity, run in self.manager.runs.items() if run.conversation_id == conversation_id and
                    (turn_ids is None or run.source_id in identities or run.view['message_id'] in identities)]
        for identity in affected:
            await self.manager.cancel(identity)
        # Cancellation may persist a final discussion event; include it before the transaction.
        records = [item for item in self.storage.messages(conversation_id) if turn_ids is None or item['turn_user_id'] in selected]
        identities = {item['id'] for item in records}
        await self.manager.cancel_followups(list(identities))
        for job in self.cognition.db.execute("SELECT id,source_id FROM cognition_jobs WHERE source_kind='message'").fetchall():
            if job['source_id'] in identities:
                await self.cognition.cancel(job['id'])
        attachment_ids = {identity for item in records for identity in item.get('attachment_ids', [])}
        if turn_ids is None:
            attachment_ids.update(self.drafts.all().get(conversation_id, {}).get('attachment_ids', []))
            self.storage.delete_conversation(conversation_id)
        else:
            with self.storage.db:
                for identity in identities:
                    self.storage.db.execute('DELETE FROM runs WHERE message_id=?', (identity,))
                for identity in identities:
                    self.storage.db.execute('DELETE FROM messages WHERE id=?', (identity,))
        self.attachments.collect(list(attachment_ids))
        await self.cognition.reconcile()
        for identity in list(self.manager.runs):
            run = self.manager.runs[identity]
            if run.conversation_id == conversation_id and (turn_ids is None or run.view['message_id'] in identities):
                self.manager.runs.pop(identity)
        return {'deleted': True, 'message_ids': list(identities), 'turn_count': len({item['turn_user_id'] for item in records if item['turn_user_id']})}
