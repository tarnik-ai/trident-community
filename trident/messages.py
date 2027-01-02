"""Station wire format. No grading or tool execution."""
import json
import re


def _check(ok):
    if not ok:
        raise ValueError('Invalid or ambiguous message')


def _object(pairs):
    out = dict(pairs)
    _check(len(out) == len(pairs))
    return out


def loads(text):
    try:
        return json.loads(text, object_pairs_hook=_object, parse_constant=lambda _: _check(False))
    except RecursionError:
        raise ValueError('Nested JSON exceeds limit') from None


def _content(parts, kind):
    if not isinstance(parts, list):
        return parts
    _check(all(isinstance(p, dict) and p.get('type') == kind and
               isinstance(p.get('text'), str) for p in parts))
    return ''.join(p['text'] for p in parts)


def _blocks(body):
    """Anthropic Messages has an explicit block type even for hidden thinking."""
    _check(body['role'] == 'assistant' and isinstance(body['content'], list))
    finish = {'end_turn': 'stop', 'stop_sequence': 'stop', 'max_tokens': 'length',
              'tool_use': 'tool_calls'}[body['stop_reason']]
    text, calls = [], []
    for block in body['content']:
        kind = block['type']
        if kind == 'text':
            text.append(block['text'])
        elif kind == 'tool_use':
            calls.append(dict(id=block['id'], type='function',
                              function=dict(name=block['name'], arguments=block['input'])))
        else:
            _check(kind in ('thinking', 'redacted_thinking'))
    _check(finish == 'length' or bool(calls) == (finish == 'tool_calls'))
    msg = dict(content=''.join(text), role='assistant')
    if calls:
        msg['tool_calls'] = calls
    usage = body.get('usage') or {}
    return dict(model=body.get('model'), choices=[dict(message=msg, finish_reason=finish)],
                usage=dict(usage, prompt_tokens=usage.get('input_tokens'), completion_tokens=usage.get('output_tokens')),
                timings=body.get('timings') or {},
                **{k: body[k] for k in ('ttft_s', 'ttft_ms', 'energy_j', 'peak_vram_mib') if k in body})


def chat(body):
    """One completed Chat or Responses reply. Never flatten reasoning into the visible message."""
    _check(isinstance(body, dict) and not body.get('error'))
    if body.get('type') == 'message':
        _check('choices' not in body and 'output' not in body)
        return _blocks(body)
    if 'choices' in body:
        _check(not {'output', 'output_text'} & body.keys() and isinstance(body['choices'], list)
               and not body.get('incomplete_details'))
        _check(body.get('status') in (None, 'completed'))
        choice, = body['choices']
        msg = choice['message']
        _check(isinstance(msg, dict) and not msg.get('refusal') and msg.get('role', 'assistant') == 'assistant')
        _check(msg.get('phase') in (None, 'final_answer'))
        _check(choice.get('index', 0) == 0)
        if isinstance(msg.get('content'), list):
            msg = msg | {'content': _content(msg['content'], 'text')}
            return body | {'choices': [choice | {'message': msg}]}
        return body

    status = body['status']
    _check(status in ('completed', 'incomplete') and isinstance(body['output'], list))
    _check(status != 'completed' or not body.get('incomplete_details'))
    visible, tools, combined = [], [], []
    for part in body['output']:
        _check(status == 'incomplete' or part.get('status', 'completed') == 'completed')
        kind = part['type']
        if kind == 'reasoning':
            continue
        if kind == 'message':
            _check(part.get('role') == 'assistant')
            _check(isinstance(part['content'], list) and part['content'])
            text = _content(part['content'], 'output_text')
            combined.append(text)
            if part.get('phase') == 'commentary':
                continue
            _check(part.get('phase') in (None, 'final_answer'))
            visible.append(text)
        else:
            _check(kind == 'function_call')
            tools.append(dict(type='function', id=part['call_id'],
                              function=dict(name=part['name'], arguments=part['arguments'])))
    _check(len(visible) <= 1)
    text = visible[0] if visible else None
    # Glimmer may concatenate commentary and final text in output_text.
    _check(not body.get('output_text') or body['output_text'] in (text, ''.join(combined)))
    if text is None and not tools:
        _check(status == 'incomplete' and (body.get('incomplete_details') or {}).get('reason') == 'max_output_tokens')
        text = ''
    msg = dict(role='assistant', content=text)
    if tools:
        msg['tool_calls'] = tools
    finish = 'length' if status == 'incomplete' else ('tool_calls' if tools else 'stop')
    usage = body.get('usage') or {}
    usage = usage | {target: usage[source] for source, target in (
        ('input_tokens', 'prompt_tokens'), ('output_tokens', 'completion_tokens'),
        ('input_tokens_details', 'prompt_tokens_details'),
        ('output_tokens_details', 'completion_tokens_details')) if source in usage}
    return dict(model=body.get('model'), choices=[dict(message=msg, finish_reason=finish)],
                usage=usage, timings=body.get('timings') or {},
                **{k: body[k] for k in ('ttft_s', 'ttft_ms', 'energy_j', 'peak_vram_mib') if k in body})


def _block_stream(first, events):
    reply = first['message']
    _check(reply.get('content') == [] and not reply.get('stop_reason'))
    blocks, partial = [], []
    current = None
    stopped = False
    for event in events:
        _check(not stopped)
        kind = event['type']
        if kind == 'ping':
            continue
        if kind == 'message_stop':
            _check(current is None and reply.get('stop_reason'))
            stopped = True
            continue
        _check(not reply.get('stop_reason'))
        if kind == 'message_delta':
            _check(current is None)
            reply = reply | dict(stop_reason=event['delta']['stop_reason'],
                                 usage=(reply.get('usage') or {}) | (event.get('usage') or {}))
            continue
        _check(event['index'] == len(blocks))
        if kind == 'content_block_start':
            _check(current is None)
            current = dict(event['content_block'])
        elif kind == 'content_block_stop':
            _check(current is not None)
            if partial:
                _check(current.get('input') == {})
                current['input'] = loads(''.join(partial))
                partial.clear()
            blocks.append(current)
            current = None
        else:
            _check(kind == 'content_block_delta' and current is not None)
            delta = event['delta']
            if current['type'] == 'text':
                _check(delta['type'] == 'text_delta')
                current['text'] += delta['text']
            elif current['type'] == 'tool_use':
                _check(delta['type'] == 'input_json_delta')
                partial.append(delta['partial_json'])
            else:
                _check(current['type'] == 'thinking' and delta['type'] in ('thinking_delta', 'signature_delta'))
    _check(stopped)
    return reply | dict(content=blocks)


def stream(events):
    """Assemble one SSE response. A partial tool call can never become a completed action."""
    msg, calls_by_index, usage, timings = {}, {}, {}, {}
    model = final = finish = response_id = None
    sequence = -1
    seen_chat = seen_responses = ended = False
    fragments, items, complete, ids, added = {}, {}, {}, {}, {}
    parts = {}
    events = iter(events)
    for event in events:
        _check(not ended)
        if event == '[DONE]':
            ended = True
            continue
        _check(final is None and isinstance(event, dict) and not event.get('error'))
        kind = event.get('type', '')
        if kind == 'message_start':
            _check(not seen_chat and not seen_responses)
            return _block_stream(event, events)
        identity = (event.get('response') or {}).get('id') if kind else event.get('id')
        if identity is not None:
            _check(isinstance(identity, str) and identity and response_id in (None, identity))
            response_id = identity
        if kind.startswith('response.'):
            _check(not seen_chat and kind not in ('response.failed', 'response.error'))
            if 'sequence_number' in event:
                number = event['sequence_number']
                _check(type(number) is int and number > sequence)
                sequence = number
            seen_responses = True
            idx = event.get('output_index')
            pos = event.get('content_index', 0)
            _check(type(pos) is int and pos >= 0)
            if idx is not None:
                _check(type(idx) is int and idx >= 0 and idx not in items)
                item_id = event.get('item_id') or (event.get('item') or {}).get('id')
                if item_id:
                    _check(ids.setdefault(idx, item_id) == item_id)
            if kind in ('response.completed', 'response.incomplete'):
                final = event['response']
                _check(final.get('status') == kind.split('.')[1])
            elif kind.startswith(('response.output_text.', 'response.function_call_arguments.')):
                _, field, stage = kind.split('.')
                key = (event['output_index'], field, pos)
                _check(key not in complete)
                if stage == 'delta':
                    fragments.setdefault(key, []).append(event['delta'])
                else:
                    _check(stage == 'done')
                    complete[key] = event['arguments' if field == 'function_call_arguments' else 'text']
            elif kind in ('response.content_part.added', 'response.content_part.done'):
                key = event['output_index'], pos, kind
                _check(key not in parts)
                parts[key] = event['part']
            elif kind == 'response.output_item.done':
                items[event['output_index']] = event['item']
            elif kind == 'response.output_item.added':
                part = event['item']
                _check(part['type'] in ('message', 'function_call', 'reasoning') and idx not in added)
                added[event['output_index']] = part
            else:
                _check(kind in ('response.created', 'response.in_progress', 'response.queued') or
                       kind.startswith('response.reasoning'))
            continue
        _check(not seen_responses and not kind)
        seen_chat = True
        if event.get('model'):
            _check(model is None or model == event['model'])
            model = event['model']
        usage.update(event.get('usage') or {})
        timings.update(event.get('timings') or {})
        if not event.get('choices'):
            _check(event.get('usage') or event.get('timings'))
            continue
        choice, = event['choices']
        _check(finish is None and choice.get('index', 0) == 0)
        finish = choice.get('finish_reason')
        delta = choice.get('delta') or {}
        _check(delta.get('phase') in (None, 'final_answer'))
        if delta.get('function_call') is not None:
            legacy = msg.setdefault('function_call', {})
            for key, value in delta['function_call'].items():
                _check(key in ('name', 'arguments') and isinstance(value, str))
                legacy[key] = legacy.get(key, '') + value
        _check(not delta.get('refusal') and delta.get('role', 'assistant') == 'assistant')
        for field in ('content', 'reasoning', 'reasoning_content'):
            if delta.get(field) is not None:
                msg[field] = msg.get(field, '') + delta[field]
        for call in delta.get('tool_calls') or ():
            idx = call['index']
            _check(type(idx) is int and 0 <= idx < 32 and call.get('type', 'function') == 'function')
            dest = calls_by_index.setdefault(idx, dict(type='function', function={}))
            if call.get('id'):
                _check('id' not in dest)
                dest['id'] = call['id']
            for field, value in call.get('function', {}).items():
                _check(field in ('name', 'arguments') and isinstance(value, str))
                fn = dest['function']
                fn[field] = fn.get(field, '') + value
    if final is not None:
        output = final['output']
        for idx, part in added.items():
            _check(type(idx) is int and 0 <= idx < len(output))
            for key in ('type', 'id', 'call_id', 'name', 'role', 'phase', 'arguments', 'content'):
                if part.get(key):
                    _check(output[idx].get(key) == part[key])
        for idx, item_id in ids.items():
            _check(idx < len(output) and item_id == output[idx]['id'])
        for idx, item in items.items():
            _check(type(idx) is int and 0 <= idx < len(output) and item == output[idx])
        for (idx, pos, kind), block in parts.items():
            _check(idx < len(output) and pos < len(output[idx]['content']))
            expected = output[idx]['content'][pos]
            _check(block['type'] == expected['type'])
            if kind.endswith('.done') or block.get('text'):
                _check(block.get('text') == expected.get('text'))
        for key in fragments.keys() | complete.keys():
            idx, field, pos = key
            _check(type(idx) is int and 0 <= idx < len(output))
            part = output[idx]
            if field == 'function_call_arguments':
                _check(part['type'] == 'function_call' and pos == 0)
                expected = part['arguments']
            else:
                _check(part['type'] == 'message' and pos < len(part['content']))
                expected = _content([part['content'][pos]], 'output_text')
            _check(complete.get(key, expected) == expected)
            if key in fragments:
                _check(''.join(fragments[key]) == expected)
        return final
    _check(ended and finish and seen_chat and set(calls_by_index) == set(range(len(calls_by_index))))
    if calls_by_index:
        msg['tool_calls'] = [calls_by_index[i] for i in range(len(calls_by_index))]
    return dict(model=model, choices=[dict(message=msg, finish_reason=finish)], usage=usage, timings=timings)


class StreamError(ValueError):
    """Keep only explicit numeric status codes, never upstream error text."""
    def __init__(self, event):
        super().__init__('Upstream stream error')
        error = event.get('error') if isinstance(event, dict) else None
        self.status = None
        for obj in (error, event):
            if isinstance(obj, dict):
                status = obj.get('status_code', obj.get('status', obj.get('code')))
                if type(status) is int and 400 <= status <= 599:
                    self.status = status
                    break


def sse_event(frame):
    """Decode one complete frame, keeping heartbeats outside the model stream."""
    lines = frame.split('\n')
    names = {line[6:].strip() for line in lines if line.startswith('event:')}
    data = '\n'.join(line[5:].lstrip(' ').rstrip('\r') for line in lines if line.startswith('data:'))
    if names.intersection(('error', 'response.failed', 'response.error')):
        try:
            failure = loads(data)
        except ValueError:
            failure = None
        raise StreamError(failure)
    if not data or names == {'ping'} and data in ('ping', '{}'):
        return None
    event = data if data == '[DONE]' else loads(data)
    _check(event == '[DONE]' or isinstance(event, dict))
    if isinstance(event, dict) and (event.get('error') or event.get('type') in ('error', 'response.error', 'response.failed')):
        raise StreamError(event)
    for name in names:
        if name.startswith(('response.', 'message_', 'content_block_')):
            _check(isinstance(event, dict) and event.get('type') == name)
    if event == {'type': 'ping'}:
        return None
    return event


def read(raw):
    """Accept JSON or a complete SSE byte sequence, including split UTF-8 reads."""
    if raw.lstrip().startswith(b'{'):
        return loads(raw)
    frames = re.split(r'\r?\n\r?\n', raw.decode('utf-8'))
    try:
        return stream(ev for frame in frames if (ev := sse_event(frame)) is not None)
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError('Malformed message stream') from exc
