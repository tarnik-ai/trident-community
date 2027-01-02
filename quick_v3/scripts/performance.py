import json, math, re, secrets, sys, time, urllib.error, urllib.request
from .workloads import TASKS, SIZES, plan, messages, digest
from .cli_i18n import completion, tr
from trident.messages import loads as strict_json


def scenario(task):
    return tr(TASKS[task].split(' · ')[0] if task != 'all' else '全场景顺序测试')


def input_size(size):
    if size in ('short', 'code'):
        return tr('短输入' if size == 'short' else '固定编程题')
    return tr('{} 输入').format(SIZES[size])


def timing_metadata(t, generated):
    fields = {}
    for key in ("phases", "timed_tokens", "untimed_tokens", "injected_tokens"):
        if t.get(key) is not None:
            if type(t[key]) is not int or t[key] < (1 if key == "phases" else 0):
                raise ValueError(f"invalid {key}")
            fields[key] = t[key]
    ms = t.get("reprefill_ms")
    if ms is not None:
        if type(ms) not in (int, float) or not math.isfinite(ms) or ms < 0:
            raise ValueError("invalid reprefill_ms")
        fields["reprefill_ms"] = ms
    if t.get("timing_complete") is not None:
        if type(t["timing_complete"]) is not bool:
            raise ValueError("invalid timing_complete")
        fields["timing_complete"] = t["timing_complete"]
    if (fields.get('untimed_tokens') or ('timed_tokens' in fields and
            fields['timed_tokens'] + fields.get('injected_tokens', 0) != generated)):
        fields['timing_complete'] = False
    return fields


def _measurement(value, scale=1):
    if type(value) in (int, float) and 0 <= value <= sys.float_info.max:
        scaled = value * scale
        if math.isfinite(scaled):
            return scaled
    return None


def _rate(t, phase, alias):
    direct = _measurement(t.get(phase + "_per_second")) or _measurement(t.get(alias))
    if direct:
        return direct
    token_ms = _measurement(t.get(phase + "_per_token_ms"))
    return _measurement(1000 / token_ms) if token_ms else None


REQUEST_FIELDS = ('draft_n', 'draft_n_accepted', 'draft_ms', 'rounds', 'wrapup_ms', 'kv_in_vram',
                  'copies_declined', 'hit_rate', 'cpu_experts', 'drafter', 'list',
                  'read_ms', 'read_per_second', 'decode_windows', 'decode_window_tokens',
                  'expert_n', 'expert_n_vram', 'cached_device', 'cached_host', 'cached_storage')


def valid_request_field(name, value):
    if name == 'drafter':
        return value in ('dflash2', 'mtp', 'lookup', 'none', 'suffix', 'dspark')
    if name == 'list':
        return isinstance(value, str) and bool(re.fullmatch(r'none|[0-9]{1,4}(?:,[0-9]{1,4}){0,15}', value))
    if name in ('draft_ms', 'wrapup_ms', 'hit_rate', 'read_ms', 'read_per_second'):
        return type(value) in (int, float) and 0 <= value <= (100 if name == 'hit_rate' else 10**10)
    return type(value) is int and 0 <= value <= (1 if name == 'kv_in_vram' else 10**10)


def _sglang(ext):
    """One completion only. Never persist token IDs, expert routing or storage names."""
    if not isinstance(ext, dict):
        return {}
    fields = {}
    spec = ext.get('spec_tokens_details')
    if isinstance(spec, list) and len(spec) == 1:
        spec = spec[0]
    if isinstance(spec, dict):
        proposed, accepted = spec.get('spec_num_proposed_drafts'), spec.get('spec_num_correct_drafts')
        if (valid_request_field('draft_n', proposed) and proposed > 0
                and valid_request_field('draft_n_accepted', accepted) and accepted <= proposed):
            fields.update(draft_n=proposed, draft_n_accepted=accepted)
            if valid_request_field('rounds', spec.get('spec_verify_ct')):
                fields['rounds'] = spec['spec_verify_ct']
    cache = ext.get('cached_tokens_details')
    if isinstance(cache, dict):
        for key in ('device', 'host', 'storage'):
            if valid_request_field('cached_' + key, cache.get(key)):
                fields['cached_' + key] = cache[key]
    return fields


def _request_metrics(data, engine):
    if not isinstance(data, dict):
        return
    timing = data.get('timings')
    if extra := _sglang(data.pop('sglext', None)):
        timing = data['timings'] = extra | (timing if isinstance(timing, dict) else {})
    usage = data.get('usage')
    extra = usage.pop('extra', None) if isinstance(usage, dict) else None
    if engine == 'mlc-llm' and isinstance(extra, dict):
        # RequestMetrics only. EngineMetrics has a different scope even when the keys overlap.
        n, m = usage.get('prompt_tokens'), usage.get('completion_tokens')
        if any(type(extra.get(k)) is not int or type(v) is not int or extra[k] != v or v < 0
               for k, v in (('prompt_tokens', n), ('completion_tokens', m))):
            return
        if (ttft := _measurement(extra.get('ttft_s'))) is not None:
            data['ttft_s'] = ttft
        if timing is None:
            timing = data['timings'] = {}
        if isinstance(timing, dict):
            for phase, limit in (('prefill', n), ('decode', m - 1)):
                count = extra.get(phase + '_tokens')
                rate = _measurement(extra.get(phase + '_tokens_per_s'))
                if (rate and type(count) is int and 0 < count <= limit
                        and (phase == 'prefill' or count == limit)):
                    timing.setdefault(phase + '_tokens_per_second', rate)
        return
    if engine != 'ollama' or not isinstance(usage, dict) or not isinstance(timing, dict):
        return
    # Ollama ToTimings counts the cached prefix in PromptN and in both prompt rates.
    details = usage.get('prompt_tokens_details')
    cached = details.get('cached_tokens') if isinstance(details, dict) else None
    n = usage.get('prompt_tokens')
    if (type(cached) is int and type(n) is int and 0 < cached <= n and timing.get('prompt_n') == n
            and 'cache_n' not in timing and _measurement(timing.get('prompt_ms')) is not None):
        timing['prompt_n'] = n - cached
        timing.pop('prompt_per_second', None)
        timing.pop('prompt_per_token_ms', None)


def valid_expert_counts(timing):
    return (('expert_n' in timing) == ('expert_n_vram' in timing)
            and timing.get('expert_n_vram', 0) <= timing.get('expert_n', 0))


def request_telemetry(timing, usage, generated):
    counts = {k: timing[k] for k in REQUEST_FIELDS if k in timing and valid_request_field(k, timing[k])}
    if counts.get('draft_n_accepted', 0) > counts.get('draft_n', 10**10):
        del counts['draft_n'], counts['draft_n_accepted']
    if not valid_expert_counts(counts):
        counts.pop('expert_n_vram', None)
        counts.pop('expert_n', None)
    details = usage.get('completion_tokens_details')
    value = details.get('reasoning_tokens') if isinstance(details, dict) else None
    if value is None:
        value = usage.get('reasoning_tokens', usage.get('thinking_tokens'))
    if value is None:
        value = timing.get('thought_n')
    if type(value) is int and 0 <= value <= generated:
        counts['reasoning_tokens'] = value
    return counts


def normalize(row):
    raw = row["raw"]
    t = raw["timings"] if isinstance(raw.get("timings"), dict) else {}
    u = raw["usage"]
    if not isinstance(u, dict):
        raise ValueError("invalid usage")
    n, m = u.get("prompt_tokens"), u.get("completion_tokens")
    if type(n) is not int or type(m) is not int or n <= 0 or m <= 0:
        raise ValueError("invalid token count")
    details = u.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    if cached is None:
        cached = t.get("cache_n", u.get("prompt_eval_cached_count"))
    prompt_n = t.get("prompt_n")
    obs = row.get("cache_observation")
    if obs:
        cached = obs["reused"]
        if cached + obs["prefilled"] != n:
            raise ValueError("cache counts do not match usage")
    meta = timing_metadata(t, m)
    meta.update(request_telemetry(t, u, m))
    if cached is not None and (type(cached) is not int or cached < 0):
        raise ValueError("invalid cache count")
    if prompt_n is not None and (type(prompt_n) is not int or prompt_n < 0):
        raise ValueError("invalid prompt count")
    # Older engines sum cache counters across phases. Keep their bounded
    # diagnostic value, but exclude it from cache estimates and comparisons.
    mismatch = not obs and cached is not None and (
        cached > n or (prompt_n is not None and cached + prompt_n != n)
        or any(v is not None and v != cached for v in (t.get("cache_n"), u.get("prompt_eval_cached_count")))
    )
    if mismatch:
        cached = min(cached, n)
    multi_phase = bool(mismatch or meta.get("phases", 1) > 1 or meta.get("reprefill_ms"))
    estimate = not multi_phase and not meta.get('injected_tokens') and meta.get("timing_complete", True)
    if raw.get("_cache_unreliable"):
        cached = None
        meta["cache_unreliable"] = True
    elif not estimate:
        # A verified first-phase count or a matching log entry is still usable.
        meta["cache_unreliable"] = bool(cached is None or mismatch or (
            multi_phase and not obs and prompt_n is None
        ))
    pp = _rate(t, "prompt", "prefill_tokens_per_second")
    tg = _rate(t, "predicted", "decode_tokens_per_second") if meta.get('timing_complete', True) else None
    ms = _measurement(t.get("prompt_ms"))
    gen = _measurement(t.get("predicted_ms"))
    # llama.cpp predicted_n includes the first token, generated during prefill.
    steps = m - 1 if t.get("predicted_n", m) == m else None
    seconds = u["timings"] if isinstance(u.get("timings"), dict) else {}
    if ms is None:
        ms = _measurement(seconds.get("prefill_s"), 1000)
    if gen is None:
        gen = _measurement(seconds.get("decode_s"), 1000)
        steps = m - 1
    if ms is None:
        ms = _measurement(u.get("prompt_eval_duration"), 1e-6)
    if gen is None:
        gen = _measurement(u.get("eval_duration"), 1e-6)
        steps = m if u.get("eval_count", m) == m else None
    # Derive rates only from measured work, before any cold-cache or wall-time estimates.
    prefilled = n - cached if cached is not None else prompt_n
    if estimate and not pp and ms and prefilled and prefilled <= n and not meta.get("cache_unreliable"):
        pp = _measurement(prefilled * 1000 / ms)
    if estimate and not tg and gen and steps:
        tg = _measurement(steps * 1000 / gen)
    if gen is not None and steps is not None and meta.get('timing_complete', True):
        meta['decode_measured'] = True
    if estimate and gen is None and tg:
        gen = 1000 * (m - 1) / tg
    # Only an uncontaminated first request can be assumed cold.
    cache_estimated = False
    prompt_estimated = False
    is_first = row["case"].endswith("-first")
    if estimate and ms is None and gen is not None:
        candidate = row["elapsed_s"] * 1000 - gen
        if candidate > 0:
            ms = candidate
            prompt_estimated = True
    if estimate and cached is None and not meta.get("cache_unreliable"):
        if prompt_n is not None and prompt_n <= n:
            cached, cache_estimated = n - prompt_n, True
        elif is_first:
            cached, cache_estimated = 0, True
        elif ms is not None and pp:
            prefilled = ms / 1000 * pp
            cached = max(0, min(n, round(n - prefilled)))
            cache_estimated = True
    if estimate and ms is None and pp and cached is not None:
        ms = 1000 * (n - cached) / pp
        prompt_estimated = True
    ttft = next((value for name, scale in (("ttft_s", 1000), ("ttft_ms", 1))
                 for source in (raw, u, t)
                 if (value := _measurement(source.get(name), scale)) is not None), None)
    if ttft is None:
        ttft = _measurement(raw.get("_first_s"), 1000)
    decode = _measurement(raw.get("decode_sample_s"), 1000)
    if not tg and meta.get('timing_complete') is not False and decode and m > 1:
        tg = (m - 1) * 1000 / decode
        meta['decode_estimated'] = True
    return dict(
        task=row["task"],
        case=row["case"],
        hash=row["prompt_sha256"],
        wall=row["elapsed_s"],
        tokens=n,
        generated=m,
        cache=cached,
        cache_estimated=cache_estimated,
        prompt_estimated=prompt_estimated,
        multi_phase=multi_phase,
        **meta,
        pp=pp,
        tg=tg,
        prompt_ms=ms,
        decode_ms=gen,
        source="engine"
        if ms is not None and not prompt_estimated
        else "derived"
        if ms is not None
        else "unknown",
        accept=_measurement(t.get("spec_avg_accept")),
        end_rate=m / row["elapsed_s"],
        ttft_ms=ttft,
        decode_sample_ms=decode,
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_SGLANG_FIELDS = ('return_spec_tokens_details', 'return_cached_tokens_details')


def unsupported_option(body):
    """Classify only allowlisted diagnostics. Never pass endpoint text to a caller."""
    message = body.decode('utf-8', 'replace').lower()
    if not re.search(r'unsupported|not supported|unknown|unexpected|unrecognized|extra inputs|not permitted|not allowed|forbidden|invalid', message):
        return None
    for name in ('reasoning_effort', 'chat_template_kwargs', 'temperature', 'max_tokens', 'seed', *_SGLANG_FIELDS,
                 'cache_salt', 'cache_namespace', 'stream_options', 'stream'):
        if re.search(r'\b' + name + r'\b', message):
            return name
    return None


def request(a, msgs, limit, code=False, *, salt=None, first=False):
    body = dict(
        model=a.model,
        messages=msgs,
        temperature=0,
        seed=42,
        reasoning_effort="high",
        max_tokens=limit,
    )
    engine = str(getattr(a, 'engine', '')).casefold()
    if engine == 'sglang' and not getattr(a, '_no_extensions', False):
        body.update(dict.fromkeys(_SGLANG_FIELDS, True))
    if code:
        del body["reasoning_effort"]
        body["chat_template_kwargs"] = {"enable_thinking": False}
    if salt and a.cache_field:
        body[a.cache_field] = salt
    headers = {"Content-Type": "application/json",
               "Accept": "text/event-stream, application/json"}
    # The CLI validates the chosen endpoint once, before discovery and measurement.
    if a.api_key:
        headers["Authorization"] = "Bearer " + a.api_key
    url = a.url + "/chat/completions"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    # Remember the negotiated mode on this evaluation's arguments only.
    payloads = {
        "stream": dict(body, stream=True, stream_options={"include_usage": True}),
        "stream_no_usage": dict(body, stream=True),
        "plain_fallback": body,
    }
    mode = getattr(a, "_speed_mode", "stream")
    while True:
        req = urllib.request.Request(url, json.dumps(payloads[mode]).encode(), headers)
        start = time.perf_counter()
        try:
            response = opener.open(req, timeout=1800)
        except urllib.error.HTTPError as exc:
            if exc.code not in (400, 422):
                raise
            with exc:
                field = unsupported_option(exc.read(65536))
            if first and salt and field and field == a.cache_field:
                for payload in payloads.values():
                    payload.pop(field, None)
                a.cache_field = None
            elif field in _SGLANG_FIELDS and field in body:
                a._no_extensions = True
                for payload in payloads.values():
                    for name in _SGLANG_FIELDS:
                        payload.pop(name, None)
            elif mode == "stream" and field == "stream_options":
                mode = "stream_no_usage"
            elif mode != "plain_fallback" and field == "stream":
                mode = "plain_fallback"
            else:
                raise
            continue
        with response:
            path = mode
            if mode == "plain_fallback" or "text/event-stream" not in response.headers.get("Content-Type", ""):
                raw = response.read(4_000_001)
                if len(raw) > 4_000_000:
                    raise ValueError('模型响应无效')
                data = strict_json(raw)
                if mode != "plain_fallback":
                    path = "json_not_sse"
            else:
                data = _read_stream(response, start, getattr(a, '_panel', None))
        elapsed = time.perf_counter() - start
        choices = data.get('choices') if isinstance(data, dict) else None
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict) or data.get('error'):
            raise ValueError('模型响应无效')
        choice = choices[0]
        finish = choice.get('finish_reason')
        msg = choice.get('message')
        if (not isinstance(msg, dict) or msg.get('role', 'assistant') != 'assistant'
                or choice.get('index', 0) != 0):
            raise ValueError('模型响应无效')
        text = msg.get('content')
        if (finish not in ('stop', 'length') or msg.get('refusal') or msg.get('tool_calls') or msg.get('function_call')
                or text is not None and not isinstance(text, str)
                or finish == 'stop' and not (text or '').strip()):
            raise ValueError('模型响应无效')
        # A completed generation may have warmed this prompt. Never resend it to obtain usage.
        if limit > 1:
            usage = data.get('usage')
            if not isinstance(usage, dict) or any(type(usage.get(k)) is not int or usage[k] <= 0
                                                  for k in ('prompt_tokens', 'completion_tokens')):
                raise ValueError('测速缺少有效的 token 计数，未重复发送请求')
            if usage['completion_tokens'] > limit:
                raise ValueError('输出超过测速上限')
        _request_metrics(data, engine)
        a._speed_mode = mode
        return dict(data, _request_path=path, _elapsed_s=elapsed)


def _events(response):
    # Stamp network reads, not JSON parsing. Buffered deltas share an arrival time.
    buffer, event, length = b'', [], 0
    while block := response.read1(65536):
        at = time.perf_counter()
        *lines, buffer = (buffer + block).split(b'\n')
        if len(buffer) > 4_000_000:
            raise ValueError('无效的 SSE 事件')
        for raw in lines:
            line = raw.rstrip(b'\r')
            if line.startswith(b'data:'):
                length += len(line)
                if length > 4_000_000:
                    raise ValueError('无效的 SSE 事件')
                event.append(line[5:].lstrip(b' '))
            elif not line and event:
                yield b'\n'.join(event).decode().strip(), at
                event.clear()
                length = 0
            elif line.startswith(b'event:') and line[6:].strip() == b'error':
                raise ValueError('流式响应出错')
    if buffer.startswith(b'data:'):
        event.append(buffer[5:])
    if event:
        yield b'\n'.join(event).decode().strip(), at


def _read_stream(response, start, panel=None):
    content, thinking, usage, timings = [], [], {}, {}
    finish = first = last = None
    for data, at in _events(response):
        if data == "[DONE]":
            break
        chunk = strict_json(data)
        if not isinstance(chunk, dict) or "error" in chunk:
            raise ValueError("流式响应出错")
        for name, value in _sglang(chunk.get('sglext')).items():
            timings.setdefault(name, value)
        for key, target in (("usage", usage), ("timings", timings)):
            if chunk.get(key) is not None:
                if not isinstance(chunk[key], dict):
                    raise ValueError(f"无效的 SSE {key}")
                target.update(chunk[key])
        for name in ('ttft_s', 'ttft_ms'):
            if name in chunk:
                timings[name] = chunk[name]
        choices = chunk.get("choices", [])
        if (not isinstance(choices, list) or len(choices) > 1 or finish and choices
                or not choices and not (chunk.get('usage') or chunk.get('timings') or chunk.get('prompt_progress') or chunk.get('sglext'))):
            raise ValueError("无效的 SSE choices")
        if not choices:
            continue
        choice = choices[0]
        if not isinstance(choice, dict) or choice.get('index', 0) != 0:
            raise ValueError("无效的 SSE choice")
        if choice.get("finish_reason") is not None:
            finish = choice["finish_reason"]
            if finish not in ('stop', 'length'):
                raise ValueError("无效的 SSE finish_reason")
        delta = choice.get("delta")
        if delta is None and finish:
            continue
        if (not isinstance(delta, dict) or delta.get('role', 'assistant') != 'assistant'
                or delta.get('tool_calls') or delta.get('function_call') or delta.get('refusal')):
            raise ValueError("无效的 SSE delta")
        piece = delta.get("content")
        reason = delta.get("reasoning_content") or delta.get("reasoning")
        piece = '' if piece is None else piece
        reason = '' if reason is None else reason
        if not isinstance(piece, str) or not isinstance(reason, str):
            raise ValueError("无效的 SSE 文本")
        if piece or reason:
            last = at
            if first is None:
                first = last
                if panel and panel.size:
                    panel.log(f"{tr('模型正在回答')} · {tr('首字延迟')} {(first-start)*1000:.0f} {tr('毫秒')}")
            content.append(piece)
            thinking.append(reason)
    else:
        raise ValueError("流式响应缺少 [DONE]，可能已截断")
    if not finish:
        raise ValueError("流式响应缺少结束原因")
    if usage and any(type(usage.get(k)) is not int or usage[k] < 0 for k in ("prompt_tokens", "completion_tokens")):
        raise ValueError("无效的 SSE usage")
    return dict(choices=[dict(message=dict(content="".join(content), reasoning_content="".join(thinking)),
                              finish_reason=finish)],
                usage=usage, timings=timings,
                _first_s=first - start if first is not None else None,
                decode_sample_s=last - first if first is not None and last > first else None)


def run(a, n, *, panel, completed=(), checkpoint=None, session=None):
    a._panel = panel
    if n > 1 and not completed and a.chunk and a.chunk < a.context - 512:
        panel.log(tr('预热'))
        for j in range(a.slots + 1):
            request(
                a,
                [
                    dict(
                        role="user",
                        content=f"Warmup {n} {j}." + " test" * (a.chunk + 300),
                    )
                ],
                1,
            )
    if n > 1 and not completed:
        if a.cooldown:
            panel.log(f"{tr('轮间冷却')} · {a.cooldown} {tr('秒')}", '33')
        time.sleep(a.cooldown)
    rows = []
    for task, size in plan(a.context, a.task, a.mode == "smoke"):
        msgs = messages(task, size, n)
        prompt_hash = digest(msgs)
        if len(rows) < len(completed):
            pair = completed[len(rows):len(rows) + 2]
            if [(s.get('task'), s.get('case'), s.get('hash')) for s in pair] != [
                    (task, size + '-' + state, prompt_hash) for state in ('first', 'cached')]:
                raise ValueError('断点与当前测试配置不一致')
            rows.extend(pair)
            continue
        if session:
            session.pair(n, task, size, msgs)
        salt = secrets.token_hex(16) if getattr(a, "cache_field", None) else None
        for state in ("first", "cached"):
            pos = a.server_log.stat().st_size if a.server_log else 0
            step = tr('第 {}/{} 轮').format(n, a.rounds) + ' · ' + scenario(task)
            if size != 'code':
                step += ' · ' + input_size(size)
            step += ' · ' + tr('首次测试' if state == 'first' else '缓存重测')
            panel.start_sample()
            panel.log(step)
            limit = 512 if size == 'code' else 384
            response = request(a, msgs, limit, size == "code",
                               salt=salt, first=state == "first")
            row = dict(
                task=task,
                case=size + "-" + state,
                elapsed_s=response.pop("_elapsed_s"),
                prompt_sha256=prompt_hash,
                raw=response,
            )
            if a.server_log:
                with a.server_log.open("rb") as f:
                    f.seek(pos)
                    matches = re.findall(
                        rb"\[prefix-cache\] reused=(\d+) prefilled=(\d+)", f.read()
                    )
                counts = [
                    (int(x), int(y))
                    for x, y in matches
                    if int(x) + int(y) == response["usage"]["prompt_tokens"]
                ]
                if len(counts) != 1:
                    raise ValueError("未取得唯一缓存计数，请检查引擎日志及并发请求")
                row["cache_observation"] = dict(zip(["reused", "prefilled"], counts[0]))
            # An interrupted pair may have warmed the prefix before the restart.
            if getattr(a, '_resuming', False) and state == 'first':
                a._resuming = False
                usage = response['usage']
                if (not a.server_log and 'cache_n' not in (response.get('timings') or {})
                        and 'prompt_eval_cached_count' not in usage
                        and 'cached_tokens' not in (usage.get('prompt_tokens_details') or {})):
                    response['_cache_unreliable'] = True
            sample = normalize(row)
            if sample["tokens"] + sample["generated"] > a.context:
                raise ValueError(
                    tr('{} 实际请求超出配置窗口，请检查分词器和服务上下文').format(input_size(size))
                )
            if state == "cached" and sample["tokens"] != rows[-1]["tokens"]:
                raise ValueError(tr('{} 重测输入 token 数不一致').format(input_size(size)))
            if size == "code":
                msg = response["choices"][0]["message"]
                content = msg.get("content") or ""
                thinking = msg.get("reasoning_content") or msg.get("reasoning") or ""
                markers = re.findall(
                    r"^\s*(?:def |class |import |from \w+ import |@dataclass|```python)",
                    content,
                    re.M,
                )
                if len(markers) < 3 or len(thinking) > max(200, len(content) * 0.2):
                    sample["code_invalid"] = True
                    # Keep the strict failure. Only a well-formed response may use the fallback.
                    if len(markers) >= 3:
                        sample["code_thinking"] = True
            if session:
                session.sample(n, size, sample, response)
            # Keep peak exclusions across a resume without extending the quick-v3 wire format.
            if response['choices'][0]['finish_reason'] == 'length' and sample['generated'] != limit:
                sample['_early_cutoff'] = True
            if (response.get('timings') or {}).get('prompt_n') == 0:
                sample['_no_prefill'] = True
            rows.append(sample)
            ttft = '—' if sample['ttft_ms'] is None else f"{sample['ttft_ms']:.0f} {tr('毫秒')}"
            pp = '—' if sample['pp'] is None else f"{sample['pp']:.1f}"
            tg = '—' if sample['tg'] is None or sample.get('timing_complete') is False else f"{sample['tg']:.1f}"
            if sample.get('decode_estimated'):
                tg = '≈' + tg
            unit = tr('tokens/秒')
            panel.sample(sample['tg'] if sample.get('timing_complete') is not False else None)
            panel.log(f"  {tr('首字延迟')} {ttft} · {tr('预填充')} {pp} {unit}", '2')
            panel.log(f"  {tr('解码速度')} {tg} {unit} · {tr('端到端')} {sample['end_rate']:.1f} {unit}", '1')
            reason = response['choices'][0]['finish_reason']
            panel.log('  ' + completion(reason, sample['tokens'], sample['generated'], sample['wall']),
                      '33' if reason == 'length' else '32')
            if state == 'cached' or panel.size:
                panel.refresh()
        if checkpoint:
            checkpoint(rows)
    return dict(speed=rows)
