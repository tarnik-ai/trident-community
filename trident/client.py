"""Answer a station's exam using only the explicitly selected model."""
import http.client
import json
import math
import re
import time
import urllib.error
import urllib.request
import uuid

from . import messages as protocol, probe, quick
from .privacy import _redact
from .terminal import Panel, SUITES
from quick_v3.scripts.cli_i18n import completion, paper_name, tr


RUNNER_URL = ''


WIRE = 'station-v2'
MAX_BODY = 32 * 1024**2
CHAT = ('messages', 'max_tokens', 'seed', 'temperature', 'thinking_budget', 'reasoning_effort', 'tools', 'tool_choice')
RESPONSES = ('input', 'max_output_tokens', 'seed', 'temperature', 'thinking_budget')


class ModelInterrupted(ValueError):
    pass


class StationInterrupted(ValueError):
    pass


def station(data=None, *, estimate=None):
    request = urllib.request.Request(RUNNER_URL + '/api/v3/runner',
        None if data is None else json.dumps(data, allow_nan=False).encode(),
        {'Content-Type': 'application/json', 'X-Trident-Progress': '2'})
    if estimate:
        request.add_header('X-Trident-Estimate', estimate)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), probe._NoRedirect())
    try:
        with opener.open(request, timeout=5 if data is None else 60) as response:
            raw = response.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                raise ValueError('Station response too large')
            event = protocol.loads(raw)
            if not isinstance(event, dict):
                raise ValueError('Invalid station response')
            return event
    except urllib.error.HTTPError as exc:
        with exc:
            if exc.code in (429, 502, 503, 504):
                raise StationInterrupted(tr('评分站连接失败（HTTP {}），请检查站点地址和访问权限。').format(exc.code)) from None
            if exc.code == 409:
                raise ValueError('已有测试正在运行') from None
            raise ValueError(tr('评分站连接失败（HTTP {}），请检查站点地址和访问权限。').format(exc.code)) from None
    except (OSError, http.client.IncompleteRead):
        raise StationInterrupted(f'Tarnik AI {RUNNER_URL} · ' + tr('连接失败')) from None


def complete(data, question):
    # Only inert text and local function descriptions. Never accept a URL, command or headers.
    responses = data.get('message_policy') == 'responses'
    fields = RESPONSES if responses else CHAT
    if not isinstance(question, dict) or set(question) - set(fields):
        raise ValueError('Unexpected instruction')
    if responses:
        if not isinstance(question.get('input'), str):
            raise ValueError('Invalid text input')
        limit_field, route = 'max_output_tokens', '/responses'
    else:
        messages = question.get('messages')
        if not isinstance(messages, list) or any(
                not isinstance(m, dict) or m.get('role') not in ('system', 'user', 'assistant', 'tool', 'developer')
                or set(m) - {'role', 'content', 'name', 'tool_call_id', 'tool_calls', 'reasoning_content'}
                or not isinstance(m.get('content'), (str, type(None))) for m in messages):
            raise ValueError('Invalid text messages')
        tools = question.get('tools', [])
        if not isinstance(tools, list) or any(
                not isinstance(t, dict) or set(t) != {'type', 'function'} or t['type'] != 'function'
                or not isinstance(t['function'], dict) or not isinstance(t['function'].get('name'), str)
                for t in tools):
            raise ValueError('Unsupported tools')
        choice = question.get('tool_choice')
        if choice not in (None, 'none', 'auto', 'required') and not (
                isinstance(choice, dict) and set(choice) == {'type', 'function'} and choice['type'] == 'function'
                and isinstance(choice['function'], dict) and set(choice['function']) == {'name'}
                and any(t['function']['name'] == choice['function']['name'] for t in tools)):
            raise ValueError('Unsupported tool selection')
        limit_field, route = 'max_tokens', '/chat/completions'
    maximum = data.get('max_tokens', 32768)
    limit = question.get(limit_field, maximum)
    budget = question.get('thinking_budget')
    seed = question.get('seed', 42)
    temperature = question.get('temperature', 0)
    if (type(limit) is not int or not 1 <= limit <= maximum
            or 'thinking_budget' in question and (type(budget) is not int or not 1024 <= budget < limit
                                                or budget != data.get('thinking_budget'))
            or data.get('mode') in ('ability', 'full') and (
                question.get(limit_field) != maximum or budget is None
                or 'seed' not in question or 'temperature' not in question)
            or type(seed) is not int or seed != data.get('seed', 42)
            or type(temperature) not in (int, float) or temperature != 0
            or question.get('reasoning_effort') not in (None, 'none', 'minimal', 'low', 'medium', 'high', 'xhigh')):
        raise ValueError('Invalid generation settings')
    payload = dict(question, model=data['model'], stream=False)
    payload[limit_field] = limit
    key = data['api_key']
    headers = {'Content-Type': 'application/json'}
    if data.get('message_policy') == 'messages':
        if len(messages) != 1 or messages[0].get('role') != 'user' or not isinstance(messages[0].get('content'), str):
            raise ValueError('Invalid Messages input')
        route = '/messages'
        payload = dict(model=data['model'], messages=messages, stream=False, max_tokens=limit)
        if budget is not None:
            payload['thinking'] = dict(type='enabled', budget_tokens=budget)
        else:
            payload['temperature'] = 0
        headers.update({'anthropic-version': '2023-06-01'})
        if key:
            headers.update({'x-api-key': key})
    if key:
        headers['Authorization'] = 'Bearer ' + key
    url = data['endpoint'].rstrip('/') + route
    request = urllib.request.Request(url, json.dumps(payload).encode(), headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), probe._NoRedirect())
    try:
        with opener.open(request, timeout=1800) as response:
            raw = response.read(8 * 1024**2 + 1)
            if len(raw) > 8 * 1024**2:
                raise ValueError('Response too large')
            # Parse first so a credential split between SSE deltas is still redacted.
            reply = protocol.read(raw)
            if responses and 'output' not in reply or route == '/chat/completions' and 'choices' not in reply:
                raise ValueError('Unexpected response format')
            if route == '/messages':
                blocks = reply.get('content')
                if (reply.get('type') != 'message' or reply.get('stop_reason') not in ('end_turn', 'max_tokens')
                        or not isinstance(blocks, list) or sum(b.get('type') == 'text' for b in blocks) != 1):
                    raise ValueError('Invalid Messages response')
            body = protocol.chat(reply)
            if key:
                body = protocol.loads(_redact(json.dumps(body).encode(), key))
    except urllib.error.HTTPError as exc:
        with exc:
            raise ValueError(tr('模型请求失败（HTTP {}），请检查服务地址、密钥和模型状态。').format(exc.code)) from None
    except OSError:
        raise ModelInterrupted(tr('连接失败') + ' · ' + route) from None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise ValueError(tr('模型响应无效') + ' · ' + route) from None
    choice, = body['choices']
    message = choice['message']
    if data.get('mode') == 'smoke':
        visible = {k: message[k] for k in ('role', 'content', 'tool_calls', 'function_call') if k in message}
    else:
        finish = choice.get('finish_reason')
        content = message.get('content')
        if finish == 'length' and content is None:
            content = ''
        if (finish not in ('stop', 'length') or not isinstance(content, str) or message.get('tool_calls')
                or message.get('function_call') or message.get('refusal') or data['endpoint'] in content):
            raise ValueError(tr('模型响应无效') + ' · ' + route)
        visible = dict(role='assistant', content=content)
    result = {'choices': [dict(finish_reason=choice.get('finish_reason'), message=visible)]}
    for field, names in (
        ('usage', ('prompt_tokens', 'completion_tokens', 'total_tokens', 'reasoning_tokens', 'thinking_tokens',
                   'prompt_cache_hit_tokens', 'ttft_s', 'ttft_ms')),
        ('timings', ('cache_n', 'prompt_n', 'predicted_n', 'prompt_ms', 'predicted_ms',
                     'prompt_per_second', 'predicted_per_second', 'ttft_s', 'ttft_ms')),
    ):
        values = body.get(field)
        if isinstance(values, dict):
            result[field] = {k: v for k, v in values.items()
                             if k in names and type(v) in (int, float) and 0 <= v < 1e16}
            for name, alias in (('prompt_tokens_details', 'input_tokens_details'),
                                ('completion_tokens_details', 'output_tokens_details')):
                details = values.get(name, values.get(alias))
                if isinstance(details, dict):
                    result[field][name] = {k: v for k, v in details.items()
                                           if k in ('cached_tokens', 'reasoning_tokens', 'audio_tokens',
                                                    'accepted_prediction_tokens', 'rejected_prediction_tokens')
                                           and type(v) is int and 0 <= v < 1e16}
                    hit = details.get('thinking_budget_hit')
                    if name == 'completion_tokens_details' and type(hit) is bool:
                        result[field][name]['thinking_budget_hit'] = hit
    usage = body.get('usage') if isinstance(body.get('usage'), dict) else {}
    timing = body.get('timings') if isinstance(body.get('timings'), dict) else {}
    cached = usage.get('prompt_cache_hit_tokens', usage.get('cache_read_input_tokens', timing.get('cache_n')))
    if type(cached) is int and 0 <= cached < 1e16:
        result.setdefault('usage', {}).setdefault('prompt_tokens_details', {}).setdefault('cached_tokens', cached)
    for field in ('ttft_s', 'ttft_ms', 'energy_j', 'peak_vram_mib'):
        if data.get('minimal_telemetry') and field in ('energy_j', 'peak_vram_mib'):
            continue
        value = next((src[field] for src in (body, usage, timing) if src.get(field) is not None), None)
        if type(value) in (float, int) and 0 <= value <= 1e10 and math.isfinite(value):
            result.setdefault('timings', {})[field] = value
    return dict(model=data['model'], **result)


def run(data, review, speed=None, *, code='', confirm=None, panel=None):
    # Same metadata, address, key and label checks as a local run, before any submission.
    cfg = {k: v for k, v in data.items() if k not in ('endpoint', 'api_key', 'no_gpu', 'engine_args')}
    if data['mode'] != 'smoke':
        endpoint, options, extra = quick._configure(data)
        if not data.get('minimal_telemetry'):
            probe.collect_weights(endpoint, data['api_key'], options['model'], extra['metadata'])
        cfg.update(context=options['context'], metadata=extra['metadata'])
    if data['api_key'] and json.loads(_redact(json.dumps(cfg).encode(), data['api_key'])) != cfg:
        raise ValueError('请勿将 API Key 写入测试信息')
    if code == data['api_key'] or not re.fullmatch(r'[0-9a-f]{16}', code):
        raise ValueError('Invalid station code')
    request = dict(wire=WIRE, config=cfg, auto_review=review, speed=speed)
    if confirm and not confirm(json.dumps(request, allow_nan=False).encode()):
        raise ValueError(tr('测试取消'))
    started = station(dict(request, code=code))
    if started.get('wire') != WIRE:
        raise ValueError('Incompatible station')
    panel = panel or Panel(data)
    with panel.live():
        result = answer_exam(data, started, station, panel=panel)['result']
        if result['error']:
            raise ValueError(result['error'])
        if not result.get('missing'):
            panel.finish()
    receipt(RUNNER_URL, cfg, result)


# The station reports a cumulative question number across all rounds.
def _question_label(data, event, total=0):
    progress, number = event.pop('progress', None), event.pop('round', None)
    group, suite = event.pop('group', None), event.pop('suite', None)
    if type(progress) is not int or progress < 1 or data['mode'] == 'smoke':
        return ''
    title = f"{tr('题目')} {progress}"
    if type(number) is int and 1 <= number <= data['ability_rounds']:
        current = progress - (number - 1) * total
        if 1 <= current <= total:
            title = tr('第{}/{}轮第{}/{}题').format(number, data['ability_rounds'], current, total)
    names = []
    if group in ('综合推理', '数学', '编程', '工具调用', 'Agent 执行'):
        names.append(tr(group))
    if isinstance(suite, str) and suite in SUITES:
        names.append(SUITES[suite][1])
    return title + ' ' + ('/'.join(names) + ' ' if names else '')


def valid_exam_token(token):
    return isinstance(token, str) and re.fullmatch(r'[A-Za-z0-9_-]{32,64}', token) is not None


def answer_exam(data, started, exchange, *, public=False, pause=None, restarted=False, panel=None):
    token = started.get('token')
    if not valid_exam_token(token):
        raise ValueError('Incompatible station')
    step = {}
    previous = None if restarted else 0
    retries = 0
    ceiling = 64 if data['mode'] == 'smoke' else 4096 * data.get('ability_rounds', 1)
    try:
        while True:
            resumed = False
            try:
                event = exchange(dict(token=token, **step))
            except StationInterrupted:
                if started.get('resume') is not True:
                    raise
                if panel:
                    panel.log(tr('评分站连接中断，正在恢复'), '33')
                else:
                    print(tr('评分站连接中断，正在恢复'), flush=True)
                while True:
                    retries += 1
                    if retries > 3:
                        raise
                    time.sleep(retries)
                    try:
                        event = exchange(dict(token=token, resume=True))
                        resumed = True
                        break
                    except StationInterrupted:
                        continue
            position = event.get('progress')
            label, section = '', None
            if 'prompt' in event and (public or panel):
                section = event.pop('section', None)
                if not isinstance(section, list) or not section or section[0] != event.get('suite'):
                    section = None
                label = _question_label(data, event, panel.per_round if panel else 0)
            if (resumed and step and set(event) == {'number', 'step', 'prompt'} and type(event['number']) is int
                    and event['number'] == step['number'] and event['prompt'] == prompt and event['step'] != step['step']
                    and isinstance(event.get('step'), str) and re.fullmatch('[0-9a-f]{32}', event['step'])):
                # The previous answer never arrived. Reuse it, never run the model twice.
                step['step'] = event['step']
                continue
            step = {}
            retries = 0
            if 'result' in event and isinstance(event['result'], dict):
                return event
            if event == {'cancelled': True}:
                raise ValueError(tr('测试取消'))
            if event == {'waiting': True} or ((public or panel) and event == {'waiting': True, 'cooldown': True}):
                if panel and event.get('cooldown'):
                    panel.cooldown()
                continue
            n, ref = event.get('number'), event.get('step')
            if (set(event) != {'number', 'step', 'prompt'} or type(n) is not int
                    or not 1 <= n <= ceiling or (previous is not None and n != previous + 1) or not isinstance(ref, str)
                    or not re.fullmatch(r'[0-9a-f]{32}', ref)):
                raise ValueError('Invalid station step')
            previous = n
            request = label + tr('模型请求{}').format(n)
            if panel:
                panel.station(position, section)
            if panel and panel.size:
                panel.log(request)
            else:
                print(request, end=': ', flush=True)
            prompt = event['prompt']
            begin = time.monotonic()
            try:
                answer = complete(data, prompt)
                if public:
                    answer = public_answer(answer)
            except BaseException:
                if not panel or not panel.size:
                    print(flush=True)
                raise
            step = dict(number=n, step=ref, answer=answer)
            usage = answer.get('usage', {})
            elapsed = time.monotonic() - begin
            reason = answer['choices'][0].get('finish_reason')
            detail = completion(reason, usage.get('prompt_tokens', '—'), usage.get('completion_tokens', '—'), elapsed)
            if panel:
                panel.answer(usage.get('completion_tokens'), elapsed)
                panel.log(detail, '33' if reason == 'length' else '32')
            else:
                print(detail, flush=True)
    except BaseException as exc:
        if pause and isinstance(exc, (KeyboardInterrupt, StationInterrupted, ModelInterrupted, OSError, http.client.HTTPException)):
            pause(token)
            raise
        try:
            exchange(dict(token=token, cancel=True))
        except ValueError:
            pass
        raise


def public_answer(answer):
    # Public scoring accepts just the visible answer and its measured counters.
    raw = answer.get('usage', {})
    usage = {k: raw[k] for k in ('prompt_tokens', 'completion_tokens') if k in raw}
    for name, keys in (('prompt_tokens_details', ('cached_tokens',)),
                       ('completion_tokens_details', ('reasoning_tokens', 'thinking_budget_hit'))):
        info = raw.get(name, {})
        detail = {k: info[k] for k in keys if k in info}
        if name == 'completion_tokens_details':
            for k in ('reasoning_tokens', 'thinking_tokens'):
                if k in raw:
                    detail.setdefault('reasoning_tokens', raw[k])
        if detail:
            usage[name] = detail
    timings = {k: v for k, v in answer.get('timings', {}).items()
               if k in ('ttft_s', 'ttft_ms', 'energy_j', 'peak_vram_mib')}
    return dict(model='browser', choices=answer['choices'], usage=usage, timings=timings)


def receipt(origin, cfg, result, **extra):
    print('Tarnik AI ·', origin, result.get('id') or paper_name(result.get('paper', '')))
    if cfg['mode'] == 'smoke':
        print(tr('环境验收已完成'))
        return
    sections = {'bfcl_v4': '基础工具调用', 'bfcl_parallel': '并行工具调用', 'bfcl_multi': '多轮工具调用',
                'tools': '工具调用', 'terminal': '终端操作', 'go_agent': 'Go Agent'}
    suites = {'mmlu_pro': ('综合知识', 'MMLU-Pro'), 'gpqa_diamond': ('科学推理', 'GPQA Diamond'),
              'ifeval': ('指令遵循', 'IFEval'), 'ifbench': ('指令遵循', 'IFBench'),
              'beyond_aime': ('数学', 'Beyond AIME'), 'imo_answerbench': ('数学', 'IMO AnswerBench'),
              'mbpp': ('编程', 'MBPP'), 'livecodebench': ('编程', 'LiveCodeBench'),
              'codecontests': ('编程', 'CodeContests')}
    for name, (passed, total) in result['sections'].items():
        label = tr(sections.get(name, name))
        if name in suites:
            area, title = suites[name]
            label = tr(area) + ' · ' + title
        print(f'  {label} · {tr("通过")} {passed}/{total}')
    if 'mean' in result:
        print(f"  {result['mean']:.2f}/100")
    if result.get('missing'):
        print(tr('环境异常'), result['missing'])
    probe.ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = probe.ROOT / ('receipt-' + uuid.uuid4().hex + '.json')
    probe.save(path, dict(platform=origin, config=cfg, result=result, **extra))
    print(tr('交卷回执'), path)
