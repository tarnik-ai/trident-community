"""Anonymous exam session using the same endpoints and receipts as the web client."""
import hashlib
import http.client
from http.cookies import SimpleCookie
import json
import re
import secrets
import struct
import urllib.error
import urllib.request

from quick_v3.scripts.cli_i18n import tr
from quick_v3.scripts.performance import REQUEST_FIELDS, timing_metadata
from . import CLIENT_REVISION, client, probe, quick
from .privacy import _public_text, _redact

DEFAULT = 'https://ai.tarnik.au'
FIELDS = ('model', 'engine', 'engine_version', 'gpu', 'gpu_driver', 'gpu_count', 'quant', 'kv', 'backend',
          'context', 'prefill', 'prefix_cache_slots', 'vram_gb', 'vram_per_gpu_gb', 'gpu_power_limit_w',
          *probe.BUILD_FIELDS, *probe.WEIGHT_FIELDS, *probe.RUNTIME_FIELDS)


def result_links(origin, ranking, uid, reply):
    token = reply.get('claim_token')
    suffix = ''
    if (not reply.get('skipped') and isinstance(token, str)
            and re.fullmatch(r'[0-9]{10}\.[A-Za-z0-9_-]{32}', token)):
        suffix = '#claim=' + token
        print(tr('7 天内打开任一链接即可认领本次测试。认领前请勿分享链接。'))
    print(origin + '/?ranking=' + ranking + suffix, origin + '/?detail=' + uid + suffix, sep='\n')


def _digest(data):
    # Match the web preview's binary64 encoding, including integer-valued floats.
    def encode(value):
        if isinstance(value, dict):
            return {'k' + k: encode(value[k]) for k in sorted(value, key=lambda k: k.encode('utf-16-be'))}
        if isinstance(value, list):
            return [encode(v) for v in value]
        if type(value) in (int, float):
            return 'n' + struct.pack('>d', value).hex()
        return 's' + value if isinstance(value, str) else value
    fields = ('protocol', 'rounds', 'speed', 'ability', 'report', 'ticket', 'ranking')
    core = [data.get(k) for k in fields] + [data.get('config', {}).get('context'), data.get('metadata', {}).get('model')]
    raw = json.dumps(encode(core), ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def metadata(detected, model):
    values = {k: detected[k] for k in FIELDS if detected.get(k) not in (None, '')}
    if detected.get('gpu_source') not in ('process', 'api'):
        for k in ('gpu', 'gpu_count', 'gpu_driver', 'gpu_power_limit_w', 'vram_gb', 'vram_per_gpu_gb',
                  'pcie', 'pcie_gb_s', 'gpu_compute_capability', 'gpu_temp_c', 'gpu_util_pct', 'gpu_power_w',
                  'gpu_vram_used_mb', 'gpu_vram_free_mb', 'gpu_clock_mhz'):
            values.pop(k, None)
    # Local GPU inventories may contain one capacity per device. The site accepts a scalar.
    capacity = values.get('vram_per_gpu_gb')
    if isinstance(capacity, str):
        sizes = set(capacity.split(' | '))
        if len(sizes) == 1 and re.fullmatch('[0-9]+([.][0-9]+)?', next(iter(sizes))):
            values['vram_per_gpu_gb'] = float(sizes.pop())
    for name, limit in (('gpu_count', 1024), ('gpu_power_limit_w', 100000),
                        ('vram_gb', 1000000), ('vram_per_gpu_gb', 1000000)):
        if type(values.get(name)) not in (int, float) or not 0 < values[name] <= limit:
            values.pop(name, None)
    for name in ('engine', 'engine_version', 'gpu', 'gpu_driver', 'quant', 'kv', 'backend'):
        if not isinstance(values.get(name), str) or not _public_text(values[name], 96):
            values.pop(name, None)
    if isinstance(values.get('pcie'), str):
        values['pcie'] = re.sub(r' \([0-9.]+ GB/s\)', '', values['pcie'])
    for name in probe.RUNTIME_FIELDS:
        if isinstance(values.get(name), str) and not _public_text(values[name], 256):
            values.pop(name)
    return dict(values, model=model)


class Session:
    def __init__(self, origin):
        self.origin = origin
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), probe._NoRedirect())
        self.opener.addheaders = [('User-Agent', 'Trident-Community/' + CLIENT_REVISION)]
        self.cookie = self.run = None
        self.speed, self.proofs = [], []
        self.web = self.paused = None
        self.panel = None

    def request(self, route, data=None):
        headers = {'Accept': 'application/json'}
        raw = None
        if data is not None:
            raw = json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
            headers.update({'Origin': self.origin, 'Content-Type': 'application/json', 'Cookie': self.cookie})
        if route == 'browser-start':
            headers['X-Trident-View'] = 'progress'
        if route == 'browser-submit':
            headers['X-Trident-Claim'] = '1'
        request = urllib.request.Request(self.origin + '/api/v3/' + route, raw, headers)
        try:
            with self.opener.open(request, timeout=5 if data is None else 60) as response:
                raw = response.read(client.MAX_BODY + 1)
                if len(raw) > client.MAX_BODY:
                    raise ValueError('Station response too large')
                body = probe.strict_json(raw)
                if not isinstance(body, dict):
                    raise ValueError('Invalid station response')
                return body
        except urllib.error.HTTPError as exc:
            with exc:
                if route == 'browser-submit':
                    if 'report' not in data:
                        raise ValueError(tr('平台拒绝接收成绩') + f' (HTTP {exc.code})') from None
                    raise ValueError(tr('评分站拒绝发布（HTTP {}），交卷回执已保存在本机。').format(exc.code)) from None
                if exc.code in (429, 502, 503, 504):
                    raise client.StationInterrupted(tr('评分站连接失败（HTTP {}），请检查站点地址和访问权限。').format(exc.code)) from None
                if exc.code == 409:
                    raise ValueError(tr('已有测试正在运行')) from None
                raise ValueError(tr('评分站连接失败（HTTP {}），请检查站点地址和访问权限。').format(exc.code)) from None
        except (OSError, http.client.HTTPException):
            if route == 'browser-submit':
                raise ValueError(tr('评分站未确认发布，请在网站核对成绩。')) from None
            raise client.StationInterrupted(f'{self.origin} · ' + tr('连接失败')) from None

    def papers(self):
        values = self.request('status').get('exam_papers')
        if not isinstance(values, list):
            return []
        return [x for x in values if isinstance(x, str) and re.fullmatch('(quick|standard|extended|ultimate)-[AB]', x)]

    def exchange(self, step):
        if self.run:
            step = dict(step, run=self.run)
        return self.request('browser-start', {'exam': step})

    def start(self, data, before, resume, *, review):
        if data['mode'] != 'smoke':
            speed_only = data['mode'] == 'speed'
            self.plan = {k: data[k] for k in ('mode', 'context', 'rounds', 'task', 'cooldown')}
            if speed_only:
                # Existing stations require these fields even without a paper.
                self.plan.update(paper='standard-A', area='all', ability_rounds=1, max_tokens=32768)
            else:
                self.plan.update({k: data[k] for k in ('paper', 'area', 'ability_rounds', 'max_tokens', 'thinking_budget')})
            self.review = False if speed_only else review
            self.meta = before
            if speed_only and resume:
                return  # quick.speed restores the run and checks its identity.
            if before and all(before.get(k) for k in ('model', 'engine', 'engine_version')):
                self.web = self.request('version').get('web')
                if not isinstance(self.web, str) or not re.fullmatch('[0-9a-f]{12}', self.web):
                    raise ValueError('Invalid station version')
            if self.web and not speed_only:
                fixed = {k:v for k,v in before.items() if k not in probe.OBSERVATIONS}
                identity = [CLIENT_REVISION, quick.CHECKPOINT_FINGERPRINT, self.web, self.origin, self.plan, review, fixed,
                            data['endpoint'], data['message_policy']]
                self.signature = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
            if resume:
                if not re.fullmatch('[0-9a-f]{32}', resume):
                    raise ValueError(tr('断点与当前测试配置不一致'))
                folder = probe.ROOT / 'ability-jobs' / resume
                if folder.exists():
                    saved = self.restore(folder, None)
                    if (not self.web or saved.get('signature') != self.signature
                            or not client.valid_exam_token(saved.get('token'))):
                        raise ValueError(tr('断点与当前测试配置不一致'))
                    self.paused = folder, saved['token']
                    for row in self.speed:
                        timing = row.get('timings') if isinstance(row, dict) else None
                        rate = None
                        if isinstance(timing, dict):
                            meta = timing_metadata(timing, row.get('completion_tokens'))
                            if meta.get('timing_complete') is not False:
                                rate = timing.get('predicted_per_second') or timing.get('decode_tokens_per_second')
                        self.panel.sample(rate)
                    self.panel.restore(saved.get('clock'))
                elif data['mode'] == 'ability':
                    raise ValueError(tr('断点与当前测试配置不一致'))
                return
        secure = self.origin.startswith('https://')
        name = '__Host-trident-export' if secure else 'trident_browser'
        try:
            with self.opener.open(self.origin + '/new', timeout=15) as page:
                cookies = [SimpleCookie(v) for v in page.headers.get_all('Set-Cookie', [])]
        except urllib.error.HTTPError as exc:
            with exc:
                raise ValueError(tr('评分站连接失败（HTTP {}），请检查站点地址和访问权限。').format(exc.code)) from None
        found = [c[name] for c in cookies if name in c]
        if len(found) != 1 or found[0]['domain'] or found[0]['path'] != '/' or secure and not found[0]['secure']:
            raise ValueError('Invalid session')
        self.cookie = found[0].OutputString(attrs=[])
        if data['mode'] == 'smoke':
            return
        key = self.exchange(dict(probe=before, persist=bool(self.web))).get('probe') if before else None
        if before and not key:
            raise ValueError('Invalid probe receipt')
        plan = dict(probe=key, plan=self.plan)
        if self.web:
            plan['web'] = self.web
        session = self.exchange(plan)
        self.run = session.get('run')
        if not isinstance(self.run, str) or not re.fullmatch('[0-9a-f]{48}', self.run):
            raise ValueError('Invalid session')

    def save(self, folder, **checkpoint):
        # Keep the anonymous session in the private job directory, never in exported results.
        probe.save(folder / 'session.json', dict(origin=self.origin, session=self.cookie, run=self.run,
                                                speed=self.speed, proofs=self.proofs, **checkpoint))

    def restore(self, folder, count):
        saved = probe.strict_json((folder / 'session.json').read_bytes())
        if (not isinstance(saved, dict) or not isinstance(saved.get('speed'), list)
                or not isinstance(saved.get('proofs'), list) or not isinstance(saved.get('session'), str)
                or not isinstance(saved.get('run'), str)):
            raise ValueError(tr('断点与当前测试配置不一致'))
        if count is None:
            count = len(saved['speed'])
            if count != 2 * len(saved['proofs']) or (self.plan['mode'] == 'full') != bool(count):
                raise ValueError(tr('断点与当前测试配置不一致'))
        if (saved.get('origin') != self.origin or not re.fullmatch('[0-9a-f]{48}', saved.get('run', ''))
                or not re.fullmatch(r'(__Host-trident-export|trident_browser)=[a-zA-Z0-9_.-]+', saved.get('session', ''))
                or len(saved['speed']) < count or len(saved['proofs']) * 2 < count):
            raise ValueError('断点与当前测试配置不一致')
        self.cookie, self.run = saved['session'], saved['run']
        self.speed, self.proofs = saved['speed'][:count], saved['proofs'][:count//2]
        return saved

    def pause(self, token):
        # Save the nonce first so a lost acknowledgement can be retried idempotently.
        folder = probe.ROOT / 'ability-jobs' / secrets.token_hex(16)
        folder.mkdir(parents=True, mode=0o700)
        self.save(folder, token=token, signature=self.signature, clock=self.panel.checkpoint())
        print(tr('用原命令加 {} 继续答题').format('--resume ' + folder.name), flush=True)
        self.confirm_pause(folder, token)

    def confirm_pause(self, folder, token):
        while True:
            reply = self.exchange(dict(token=token, pause=folder.name))
            if reply.get('paused') is True:
                return
            if reply.get('waiting') is not True:
                raise ValueError(tr('断点与当前测试配置不一致'))

    def pair(self, n, task, size, messages):
        if not self.run:
            return
        try:
            event = self.exchange(dict(round=n, task=task, size=size))
            if event.get('messages') != messages or not isinstance(event.get('proof'), list):
                raise ValueError('Incompatible speed workload')
        except (OSError, http.client.HTTPException, ValueError):
            if self.plan['mode'] != 'speed':
                raise
            self.run = None
            self.panel.log(tr('评分站不可用，继续本地测速，不投稿。'), '33')
            return
        self.proofs.append(event['proof'])

    def sample(self, n, size, sample, raw):
        if not self.run:
            return
        elapsed = sample['wall'] * 1000
        ttft, interval = sample['ttft_ms'], sample['decode_sample_ms']
        if ttft is None or ttft > elapsed:
            ttft = None
        if not interval or ttft is None or interval > elapsed - ttft + 1e-6 or sample['generated'] < 2:
            interval = None
        row = dict(round=n, task=sample['task'], size=size, elapsed_ms=elapsed, ttft_ms=ttft,
                   status='truncated' if raw['choices'][0]['finish_reason'] == 'length' else 'ok',
                   prompt_tokens=sample['tokens'], completion_tokens=sample['generated'],
                   generation_ms=interval, prompt_tps=sample['pp'])
        for k in ('code_invalid', 'code_thinking', 'cache_unreliable'):
            if sample.get(k):
                row[k] = True
        timing = raw.get('timings') or {}
        fields = ('prompt_per_second', 'prefill_tokens_per_second', 'prompt_per_token_ms', 'prompt_ms', 'prompt_n',
                  'cache_n', 'predicted_per_second', 'decode_tokens_per_second', 'predicted_per_token_ms', 'predicted_ms',
                  'predicted_n', 'phases', 'timed_tokens', 'untimed_tokens', 'injected_tokens', 'reprefill_ms', 'spec_avg_accept')
        row['timings'] = {k: timing[k] for k in fields if type(timing.get(k)) in (int, float) and 0 <= timing[k] <= 1e10}
        if type(timing.get('timing_complete')) is bool:
            row['timings']['timing_complete'] = timing['timing_complete']
        if sample['cache'] is not None and not sample['cache_estimated']:
            row['usage'] = dict(cached_tokens=sample['cache'])
        for key in REQUEST_FIELDS:
            if key in sample:
                row['timings'][key] = sample[key]
        if 'reasoning_tokens' in sample:
            row.setdefault('usage', {})['reasoning_tokens'] = sample['reasoning_tokens']
        usage = raw.get('usage') or {}
        for source, names in ((usage, ('eval_duration', 'eval_count', 'prompt_eval_duration', 'prompt_eval_cached_count')),
                              (usage.get('timings') or {}, ('prefill_s', 'decode_s'))):
            for key in names:
                value = source.get(key) if isinstance(source, dict) else None
                if type(value) in (int, float) and 0 <= value <= (1e14 if key.endswith('duration') else 1e10):
                    row.setdefault('usage', {})[key] = value
        self.speed.append(row)

    def exam(self, data):
        if data['mode'] == 'smoke':
            settings = dict(paper='smoke', rounds=1)
        else:
            settings = {k: data[k] for k in ('paper', 'area', 'max_tokens', 'thinking_budget', 'message_policy', 'cooldown')}
            settings['rounds'] = data['ability_rounds']
        request = settings if data['mode'] == 'smoke' else dict(settings, task_progress=True, auto_review=self.review)
        if self.paused:
            folder, token = self.paused
            self.confirm_pause(folder, token)
            detected = self.request('browser-start', dict(exam=dict(probe=self.meta, persist=True)))['probe']
            started = self.exchange(dict(restart=folder.name, token=token, detected=detected, plan=self.plan, web=self.web))
            if not client.valid_exam_token(started.get('token')):
                raise ValueError('Invalid station response')
            (folder / 'session.json').unlink()
        else:
            started = self.exchange(request)
        with self.panel.live():
            event = client.answer_exam(data, dict(started, resume=True), self.exchange, public=True,
                                       pause=self.pause if self.web else None, restarted=bool(self.paused), panel=self.panel)
            report = event['result']
            if self.web and report.get('paused') is True and report.get('infrastructure') is True:
                self.panel.question(report.get('progress'), starting=False)
                self.pause(started['token'])
                raise ValueError(tr('环境异常'))
            if report.get('error'):
                raise ValueError(tr('环境异常') + ' · ' + str(report['error']))
            if data['mode'] == 'smoke':
                if report.get('smoke') is not True:
                    raise ValueError(tr('环境异常'))
                return client.receipt(self.origin, settings | {'mode': 'smoke'}, report)
            ticket = event.get('receipt')
            if (not isinstance(ticket, str) or not re.fullmatch('[0-9a-f]{64}', ticket)
                    or not isinstance(report.get('sections'), dict) or not report['sections']
                    or any(report.get(k) != v for k, v in settings.items() if k != 'message_policy')):
                raise ValueError('Invalid exam receipt')
            if not report.get('missing'):
                self.panel.finish()
        client.receipt(self.origin, dict(self.plan, auto_review=self.review), report, ticket=ticket)
        return report, ticket

    def finish(self, data, result, after, confirm):
        body = dict(protocol='browser-station-v1', rounds=data['rounds'] if self.speed else data['ability_rounds'],
                    speed=self.speed, ability=[], ranking=dict(run=self.run, speed=self.proofs, cooldown=data['cooldown']))
        if result is not None:
            body['report'], body['ticket'] = result
        if self.meta:
            if not self.exchange(dict(after=after)).get('checked'):
                raise ValueError('Invalid configuration receipt')
            body.update(metadata=self.meta, config={'context': data['context']})
            if data['owner']:
                body['config']['owner'] = data['owner']
        if not self.exchange(dict(digest=_digest(body))).get('locked'):
            raise ValueError('Invalid preview receipt')
        if not confirm:
            return
        body['save'] = dict(visibility='public', label=data['label'])
        if result is not None and data['notes']:
            body['save']['note'] = data['notes']
        raw = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
        if (not _public_text(data['label'], 120) or not _public_text(body['save'].get('note', ''), 2000, empty=True)
                or data['owner'] and not _public_text(data['owner'], 120)
                or data['api_key'] and json.loads(_redact(raw, data['api_key'])) != body):
            raise ValueError(tr('配置字段不能包含路径或密钥。'))
        if confirm(raw):
            reply = self.request('browser-submit', body)
            if not reply.get('accepted') or not re.fullmatch(r'web-[0-9a-f]{32}', str(reply.get('id'))):
                raise ValueError(tr('评分站未确认发布，请在网站核对成绩。'))
            print(tr('已收到投稿回执'), reply['id'])
            if reply.get('verification') in ('changed', 'unknown'):
                print(tr('无法核验配置，仅自己可见，不入榜、不发分。'))
                return
            if result is None:
                return result_links(self.origin, 'speed', reply['id'], reply)
            paper, edition = data['paper'].split('-')
            ranking = f"capability&paper={paper}&edition={edition}&rounds={data['ability_rounds']}"
            result_links(self.origin, ranking, reply['id'], reply)
