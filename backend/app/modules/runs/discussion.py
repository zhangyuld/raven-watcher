"""Finite multi-persona discussion routing over independently streamed LangGraph turns."""
from __future__ import annotations

import asyncio
import hashlib
from difflib import SequenceMatcher
import json
import re
from typing import TYPE_CHECKING, TypedDict
from langgraph.graph import END, START, StateGraph
from app.contracts import Persona, PersonaProfile, RunInput, Settings
from app.modules.providers.client import Provider
from app.modules.providers.usage import usage_scope
from app.modules.runs.routing import route_speaker, record_diagnostic

if TYPE_CHECKING:
    from app.modules.runs.service import ActiveRun, RunManager


class DiscussionState(TypedDict):
    """Only scheduling progress crosses graph segments; credentials stay in closures."""
    index: int
    done: bool


def persona_label(profile: PersonaProfile) -> str:
    """Distinguish saved roles even when several personas share the same assistant nickname."""
    return profile.name if profile.name == profile.assistant_name else f'{profile.name}（{profile.assistant_name}）'


def persona_settings(settings: Settings, conversation: dict, identity: str) -> Settings:
    """Resolve explicit models and fall back from obsolete conversation connections."""
    result = settings.model_copy(deep=True)
    profile = next((item for item in result.personas if item.id == identity), None)
    if not profile:
        raise ValueError("人格已被删除，请调整当前成员")
    conversation_connection = conversation.get('connection_id')
    has_override = any(item.id == conversation_connection and not item.image_only for item in result.connections)
    connection_id = profile.connection_id or (conversation_connection if has_override else result.active_connection_id)
    connection = next((item for item in result.connections if item.id == connection_id), None)
    if not connection:
        raise ValueError(f"{profile.name}的连接已删除，请重新配置")
    if profile.connection_id:
        connection.model = profile.model
    elif has_override:
        connection.model = conversation.get('model') or connection.model
    if not profile.connection_id and has_override and conversation.get("model_mode"):
        connection.model_mode = conversation["model_mode"]
    if not connection.model:
        raise ValueError(f"{profile.name}尚未配置模型")
    result.active_connection_id = connection.id
    result.persona = Persona(**profile.model_dump())
    result.default_persona_id = profile.id
    return result


async def conduct_discussion(manager: RunManager, parent: ActiveRun, value: RunInput, initial: Settings, initial_key: str) -> None:
    """Schedule bounded utterances, projecting child streams into one cancellable group stream."""
    child = None
    first = True
    completed = 0
    succeeded = 0
    failed = set()
    last_speaker = ''
    leader = ''
    reason = '已达到本轮发言预算'
    status = 'completed'
    signatures: list[str] = []
    last_success = None
    routing_notice = False
    incompatible_route: tuple | None = None
    round_signature: tuple | None = None
    round_turns = 0
    parent_id = parent.view['id']
    manager.discussion_cache[parent_id] = {}
    settings, key = initial, initial_key
    try:
        budget = initial.discussion.max_turns
        async def next_utterance(state: DiscussionState) -> DiscussionState:
            """Route and stream one participant, then yield control for cancellation or membership changes."""
            nonlocal child, first, completed, succeeded, last_speaker, leader, reason, settings, key, last_success, routing_notice, incompatible_route, round_signature, round_turns
            index = state['index']
            current, keys = manager.discussion_context(parent.conversation_id) if manager.discussion_context else (initial, {initial.active_connection_id: initial_key})
            conversation = manager.storage.conversation(parent.conversation_id)
            identities = conversation.get('persona_ids') or [conversation.get('persona_id') or current.default_persona_id]
            by_id = {profile.id: profile for profile in current.personas}
            profiles = [by_id[identity] for identity in identities if identity in by_id]
            mentions = [profile.id for profile in profiles if re.search(r'@' + re.escape(profile.name) + r'(?=$|[\s，。！？,:：])', value.text)]
            if mentions:
                profiles = [profile for profile in profiles if profile.id in mentions]
                if completed and len(profiles) == 1:
                    reason = '指定人格发言失败，可在消息中重试' if failed else '指定人格已完成回应'; return {'index': index, 'done': True}
            profiles = [profile for profile in profiles if profile.id not in failed]
            if len(identities) == 1 and completed:
                reason = '当前只有一个人格，等待你的下一条消息'; return {'index': index, 'done': True}
            start = next((position+1 for position,profile in enumerate(profiles) if profile.id==last_speaker),0)
            ordered = profiles[start:] + profiles[:start]
            candidates = [profile for profile in ordered if profile.id != last_speaker]
            if not candidates:
                reason = '没有需要继续回应的可用成员'; return {'index': index, 'done': True}
            records = manager.storage.messages(parent.conversation_id)
            transcript = [{'id': item['id'], 'role': item['role'], 'speaker': item.get('assistant_name') or ('用户' if item['role'] == 'user' else '系统'), 'content': (item['content'] or '请查看所附文件：' + json.dumps([attachment['name'] for attachment in item.get('attachments', [])], ensure_ascii=False))[:5000]} for item in records if (item['content'] or item.get('attachment_ids')) and item.get('event_kind') not in {'discussion_pending', 'member_join', 'member_leave'} and (item['role'] != 'assistant' or item['status'] == 'completed')]
            routing = current.model_copy(deep=True)
            routing.active_connection_id = current.discussion.connection_id or conversation.get('connection_id') or current.active_connection_id
            routing.connection.model = current.discussion.model if current.discussion.connection_id else conversation.get('model') or routing.connection.model
            route_key = keys.get(routing.active_connection_id, '')
            if not route_key or not routing.connection.model:
                raise ValueError('调度模型的连接、模型或密钥未配置')
            signature=(routing.active_connection_id,routing.connection.base_url,routing.connection.model,hashlib.sha256(route_key.encode()).hexdigest())
            pair=(signature,tuple(profile.id for profile in profiles))
            if pair!=round_signature:
                round_signature,round_turns=pair,0
            must_reply=parent.requires_reply and succeeded==0
            automatic=(incompatible_route==signature or len(profiles)==1 and must_reply or len(profiles)==2 and round_turns%2==1)
            if automatic:
                decision={'speaker_id':candidates[0].id,'reply_to_id':'','stop':False,'reason':'','fallback':False}
            else:
                with usage_scope(manager.storage.directory,parent_id,'routing'):
                    decision = await route_speaker(Provider(routing.connection, route_key), [{'id': profile.id, 'name': profile.name, 'role': profile.role} for profile in candidates], transcript, budget - index,
                        lambda item: record_diagnostic(manager.storage.directory,parent_id,routing.active_connection_id,routing.connection.model,item),requires_reply=must_reply)
                if decision['fallback']:
                    incompatible_route=signature
            if decision['fallback'] and not routing_notice:
                notice = manager.storage.conversation_event(parent.conversation_id,'调度返回格式未识别，已按成员顺序继续讨论','discussion_routing',parent_id)
                parent.queue.put_nowait({'type':'member_event','item':notice})
                routing_notice = True
            if decision['stop']:
                if must_reply:
                    record_diagnostic(manager.storage.directory,parent_id,routing.active_connection_id,routing.connection.model,{'attempt':0,'code':'fresh_message_requires_reply','resolution':'selected_member','content_chars':0})
                    decision.update(speaker_id=candidates[0].id,reply_to_id=parent.source_id,stop=False)
                else:
                    reason = str(decision.get('reason') or '讨论已收束')[:200]; return {'index': index, 'done': True}
            identity = decision['speaker_id']
            reply_to = decision.get('reply_to_id') or next((item['id'] for item in reversed(transcript) if item['role'] in {'user', 'assistant'}), parent.source_id)
            latest_members = manager.storage.conversation(parent.conversation_id)
            active_ids = latest_members.get('persona_ids') or [latest_members.get('persona_id') or current.default_persona_id]
            if identity not in active_ids:
                reason = '成员已变化，等待下一次调度'
                return {'index': index + 1, 'done': index + 1 >= budget}
            try:
                settings = persona_settings(current, conversation, identity)
                key = keys.get(settings.active_connection_id, '')
                if not key:
                    raise ValueError(f'{settings.persona.assistant_name}的模型密钥不可用')
            except ValueError as error:
                profile = next(profile for profile in profiles if profile.id == identity)
                snapshot = {'source_user_id': parent.source_id, 'attachment_ids': value.attachment_ids}
                view = parent.view if first else manager.storage.append_discussion_reply(parent.conversation_id, snapshot)
                with manager.storage.db:
                    manager.storage.db.execute("UPDATE messages SET role='assistant',assistant_name=?,persona_id=?,discussion_id=?,reply_to_id=?,event_kind='' WHERE id=?", (persona_label(profile), identity, parent_id, reply_to, view['message_id']))
                    manager.storage.db.execute('UPDATE runs SET snapshot=? WHERE id=?', (json.dumps(snapshot), view['id']))
                manager.storage.update_run(view['id'], 'failed', '', '', str(error), duration_ms=0)
                item = manager.storage.message_record(manager.storage.db.execute('SELECT * FROM messages WHERE id=?', (view['message_id'],)).fetchone())
                parent.queue.put_nowait({'type': 'speaker', 'item': item, 'message_id': item['id']})
                parent.queue.put_nowait({'type': 'reply_done', 'status': 'failed', 'message_id': item['id']})
                first = False; completed += 1; round_turns += 1; last_speaker = identity; failed.add(identity)
                return {'index': index + 1, 'done': index + 1 >= budget}
            leader = leader or identity
            view = manager.create(value, settings, key, continuation_user_id=parent.source_id, discussion_child=True, reserved_view=parent.view if first else None, group_id=parent_id, reply_to_id=reply_to, persona_only=True, read_only=identity != leader, moderated=parent.moderated)
            child = manager.runs[view['id']]
            manager.runs[parent_id] = parent
            item = manager.storage.message_record(manager.storage.db.execute('SELECT * FROM messages WHERE id=?', (view['message_id'],)).fetchone())
            parent.queue.put_nowait({'type': 'speaker', 'item': item, 'message_id': view['message_id']})
            first = False
            while True:
                event = await child.queue.get()
                if event['type'] == 'done':
                    parent.queue.put_nowait({**event, 'type': 'reply_done', 'message_id': view['message_id']})
                    break
                parent.queue.put_nowait({**event, 'message_id': view['message_id']})
            await child.task
            completed += 1
            round_turns += 1
            last_speaker = identity
            if child.view['status'] != 'completed':
                failed.add(identity)
                return {'index': index + 1, 'done': index + 1 >= budget}
            signature = re.sub(r'\W+', '', child.content).casefold()
            if len(signature) > 20 and any(SequenceMatcher(None, signature[:3000], old[:3000]).ratio() > .92 for old in signatures[-3:]):
                reason = '讨论出现重复观点，已提前结束'; return {'index': index, 'done': True}
            signatures.append(signature)
            succeeded += 1
            last_success = (child, settings, key)
            return {'index': index + 1, 'done': index + 1 >= budget}

        builder = StateGraph(DiscussionState)
        builder.add_node('utterance', next_utterance)
        builder.add_edge(START, 'utterance')
        builder.add_conditional_edges('utterance', lambda state: 'finished' if state['done'] else 'again', {'finished': END, 'again': 'utterance'})
        graph = builder.compile(name='raven_discussion', interrupt_after=['utterance'])
        state: DiscussionState = {'index': 0, 'done': False}
        while not state['done']:
            state = await graph.ainvoke(state, config={'callbacks': []})
            await asyncio.sleep(0)
    except asyncio.CancelledError:
        status, reason = 'cancelled', '讨论已停止'
    except Exception as error:
        status, reason = 'failed', str(error)[:600] if isinstance(error, ValueError) else '讨论调度失败，请检查模型连接后重试'
    finally:
        if child and child.task and not child.task.done():
            child.task.cancel()
            await asyncio.gather(child.task, return_exceptions=True)
            parent.queue.put_nowait({'type': 'reply_done', 'message_id': child.view['message_id'], 'status': child.view['status']})
        if status == 'completed' and completed and not succeeded:
            status = 'failed'
            reason = '本轮成员未能完成回复，请在失败消息中重试'
        if first:
            with manager.storage.db:
                manager.storage.db.execute("UPDATE messages SET role='event',content=?,status=?,event_kind='discussion_start',discussion_id=? WHERE id=?", ('讨论未开始发言：' + reason, 'completed', parent_id, parent.view['message_id']))
            item = manager.storage.message_record(manager.storage.db.execute('SELECT * FROM messages WHERE id=?', (parent.view['message_id'],)).fetchone())
            parent.queue.put_nowait({'type': 'speaker', 'item': item, 'message_id': item['id']})
        end = manager.storage.conversation_event(parent.conversation_id, '本轮讨论结束：' + reason, 'discussion_end', parent_id)
        parent.queue.put_nowait({'type': 'member_event', 'item': end})
        parent.terminal = True
        parent.view['status'] = status
        with manager.storage.db:
            manager.storage.db.execute('UPDATE runs SET status=? WHERE id=?', (status, parent_id))
            manager.storage.db.execute('UPDATE discussion_groups SET status=? WHERE id=?', (status, parent_id))
            if status == 'completed' and succeeded:
                manager.storage.db.execute('INSERT OR IGNORE INTO task_notifications(run_id,created_at) VALUES (?,?)', (parent_id, end['created_at']))
        manager.discussion_cache.pop(parent_id, None)
        if status == 'completed' and last_success:
            successful, configuration, credential = last_success
            if manager.cognition:
                manager.cognition.start_for_message(successful.view['message_id'], parent.source_id, parent.conversation_id, Provider(configuration.connection, credential))
            if manager.storage.conversation(parent.conversation_id)['title_mode'] == 'pending':
                parent.content = successful.content
                manager.followups[parent.view['message_id']] = asyncio.create_task(manager._summarize(parent, Provider(configuration.connection, credential)))
        parent.queue.put_nowait({'type': 'done', 'discussion': True, 'status': status})
        if (status == 'completed' and succeeded) or status == 'failed':
            manager._notify_desktop(parent, status)
