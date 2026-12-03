"""Content-free per-request usage measurements; compatible providers need no extra request flags."""
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
import asyncio
import json
from pathlib import Path
from typing import Callable
from app.infrastructure.storage import now

_recorder: ContextVar[Callable[[dict],None] | None] = ContextVar('model_usage_recorder',default=None)
request_stream_usage: ContextVar[bool] = ContextVar('request_stream_usage', default=False)


def reported_count(*values: object) -> int | None:
    """Prefer the first explicitly reported count, including zero."""
    return next((value for value in values if type(value) is int and value >= 0), None)


def summarize_usage(calls: list[dict[str, int]]) -> dict[str, int | bool]:
    """Sum reported values per call and derive a total only from a complete input/output pair."""
    totals: dict[str, int] = {}
    incomplete = False
    for call in calls:
        values = dict(call)
        if 'total_tokens' not in values:
            if 'prompt_tokens' in values and 'completion_tokens' in values:
                values['total_tokens'] = values['prompt_tokens'] + values['completion_tokens']
            else:
                incomplete = True
        for key, count in values.items():
            totals[key] = totals.get(key, 0) + count
    return {**totals, 'partial': True} if totals and incomplete else totals


@contextmanager
def usage_scope(directory: Path, run_id: str, stage: str, capture: Callable[[dict[str, int]], None] | None = None) -> Iterator[None]:
    """Bind task metadata locally; background jobs override the inherited stage without retaining content."""
    def record(measurement: dict) -> None:
        """Keep one bounded previous log and tolerate unavailable disks without breaking model calls."""
        if capture:
            capture(measurement['reported_usage'])
        try:
            folder=directory/'logs';folder.mkdir(parents=True,exist_ok=True)
            path=folder/'model-usage.jsonl'
            if path.exists() and path.stat().st_size>=1024*1024:
                path.replace(folder/'model-usage.1.jsonl')
            with path.open('a',encoding='utf-8') as stream:
                stream.write(json.dumps({'created_at':now(),'run_id':run_id,'stage':stage,**measurement},ensure_ascii=False)+'\n')
        except OSError:
            pass
    token=_recorder.set(record)
    request_token = request_stream_usage.set(capture is not None)
    try:
        yield
    finally:
        request_stream_usage.reset(request_token)
        _recorder.reset(token)


class RequestMeasurement:
    """Count serialized input and streamed content while accepting only numeric provider usage fields."""

    def __init__(self, payload: dict) -> None:
        """Serialize only in memory; no text, tool arguments or credentials enter measurements."""
        messages=[];images=0
        for message in payload.get('messages',[]):
            content=message.get('content')
            if isinstance(content,list):
                blocks=[]
                for block in content:
                    if isinstance(block,dict) and block.get('type')=='image_url':
                        images+=1;blocks.append({'type':'image_url','image_url':{'url':'[image excluded]'}})
                    else:blocks.append(block)
                content=blocks
            messages.append({**message,'content':content})
        raw=json.dumps({**payload,'messages':messages},ensure_ascii=False,separators=(',',':'))
        self.values={'model':payload['model'],'input_chars':len(raw),'estimated_input_tokens':len(raw.encode()),'image_count':images,'output_chars':0,'estimated_output_tokens':0,'estimate_method':'utf8_text_bytes_upper_bound; image tokens excluded'}
        self.reported: dict[str,int]={}

    def event(self, event: dict) -> None:
        """Observe completion/reasoning/tool deltas and optional usage-only SSE frames."""
        if not isinstance(event,dict):return
        usage=event.get('usage')
        if isinstance(usage,dict):
            prompt = usage.get('prompt_tokens_details')
            prompt = prompt if isinstance(prompt, dict) else {}
            completion = usage.get('completion_tokens_details')
            completion = completion if isinstance(completion, dict) else {}
            counts = {
                'prompt_tokens': reported_count(usage.get('prompt_tokens')),
                'completion_tokens': reported_count(usage.get('completion_tokens')),
                'total_tokens': reported_count(usage.get('total_tokens')),
                'cached_tokens': reported_count(prompt.get('cached_tokens'), usage.get('prompt_cache_hit_tokens'), usage.get('cached_tokens')),
                'prompt_cache_miss_tokens': reported_count(usage.get('prompt_cache_miss_tokens'), prompt.get('uncached_tokens')),
                'reasoning_tokens': reported_count(completion.get('reasoning_tokens'), usage.get('reasoning_tokens')),
            }
            self.reported.update({key: value for key, value in counts.items() if value is not None})
        choices=event.get('choices',[])
        for choice in choices if isinstance(choices,list) else []:
            delta=choice.get('delta') if isinstance(choice,dict) else None
            if not isinstance(delta,dict):continue
            parts=[delta[key] for key in ('content','reasoning_content') if isinstance(delta.get(key),str)]
            if isinstance(delta.get('tool_calls'),list):parts.append(json.dumps(delta['tool_calls'],ensure_ascii=False))
            self.values['output_chars']+=sum(len(part) for part in parts)
            self.values['estimated_output_tokens']+=sum(len(part.encode()) for part in parts)


@contextmanager
def observe_request(payload: dict) -> Iterator[Callable[[dict],None]]:
    """Record final usage on success, failure, cancellation or early closure without altering the stream."""
    recorder=_recorder.get()
    tracker=RequestMeasurement(payload) if recorder else None
    status='completed'
    try:
        yield tracker.event if tracker else lambda event:None
    except asyncio.CancelledError:
        status='cancelled';raise
    except GeneratorExit:
        status='closed';raise
    except BaseException:
        status='failed';raise
    finally:
        if recorder and tracker:
            recorder({**tracker.values,'status':status,'token_source':'reported' if tracker.reported else 'estimated','reported_usage':tracker.reported})
