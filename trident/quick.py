"""Validate the selected endpoint and produce a portable quick-v3 speed document."""
from argparse import Namespace
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from . import CLIENT_REVISION, __version__, probe
from .privacy import check_key as _check_key, redact_text, _public_text
from .probe import endpoint, local_gpu_index, probe as probe_settings
from quick_v3.scripts import performance
from quick_v3.scripts.cli_i18n import tr
from quick_v3.scripts.workloads import TASKS as WORKLOADS

TASKS = ('all', *WORKLOADS)
# Protocol identifier, not proof of an authentic run.
FINGERPRINT = 'f9ff047ef842d89d735b2a56e8d14c21326682122bbe3ac11ca3c2ad30e50961'
# The r10 timing filter changes reports only. Keep the same checkpoint identity for identical requests.
CHECKPOINT_FINGERPRINT = 'fa2cf978fa3bb88ffc2b87b2aeaa2e40d33c6a02f0bbc0a3cd9bda6f2701dd23'


def _address(value):
    if not isinstance(value, str) or len(value) > 1024 or not value.isascii() or any(ord(c) <= 32 for c in value):
        raise ValueError('请填写以 /v1 结尾的模型接口地址')
    url = urlsplit(endpoint(value))
    if (not re.fullmatch(r'(?:/[a-zA-Z0-9_-]+)*/v1', url.path) or url.port == 0 or '?' in value or '#' in value
            or not re.fullmatch(r'(?:[a-zA-Z0-9._-]+|\[[0-9a-fA-F:.]+\])(?::[0-9]+)?', url.netloc)):
        raise ValueError('请填写以 /v1 结尾的模型接口地址')
    return url


def _server_log():
    value = os.getenv('TRIDENT_SERVER_LOG')
    if value is None:
        return None
    try:
        path = Path(value).absolute()
        if path.is_file() and os.access(path, os.R_OK):
            return path
    except OSError:
        pass
    raise ValueError('评测服务日志必须是可读取的普通文件')


def _text(data, key, limit, required=False, multiline=False):
    value = data.get(key, '')
    if (not isinstance(value, str) or len(value) > limit or '\x00' in value
            or not all(c.isprintable() or multiline and c in '\t\r\n' for c in value)
            or required and not value.strip()):
        label = dict(model='模型', label='标签', owner='提交者', notes='备注', engine_args='引擎启动命令（选填）')
        raise ValueError(tr('请检查 {} 的填写内容。').format(tr(label.get(key, key))))
    return value.strip()


def remote(endpoint):
    if endpoint.hostname == 'localhost':
        return False
    try:
        return not ipaddress.ip_address(endpoint.hostname).is_loopback
    except ValueError:
        return True


def model_endpoint(data):
    endpoint = _address(data.get('endpoint'))
    if remote(endpoint) and endpoint.scheme != 'https':
        raise ValueError('在线模型必须使用 HTTPS，避免泄露密钥和请求内容')
    _check_key(data.get('api_key', ''))
    return endpoint


def _configure(data):
    endpoint = model_endpoint(data)
    online = remote(endpoint)
    if endpoint.hostname == 'localhost':
        port = f':{endpoint.port}' if endpoint.port is not None else ''
        endpoint = endpoint._replace(netloc=f'127.0.0.1{port}')
    context, slots = data['context'], data['slots']
    if not 2048 <= context <= 10_000_000 or not 0 <= slots <= 256:
        raise ValueError('请检查上下文、槽位、轮数和冷却设置')
    model = _text(data, 'model', 192, required=True)
    owner = _text(data, 'owner', 256)
    metadata = dict(data.get('metadata', {}))
    metadata.pop('model', None)
    metadata.pop('context', None)
    minimal = data.get('minimal_telemetry', False)
    if minimal:
        metadata = {k: v for k, v in metadata.items() if k in ('engine', 'gpu', 'quant', 'prefill')}
    metadata = probe_settings(dict(model=model, context=context, metadata=metadata,
                          engine_args='' if minimal else _text(data, 'engine_args', 16384, multiline=True)))
    if metadata.get('model') != model:
        raise ValueError('请填写不含本机路径或凭据的模型别名')
    context = metadata['context']
    if context < 2048:
        raise ValueError('可用上下文至少需要 2048 tokens')
    chunk = metadata.get('prefill', 0)
    if isinstance(chunk, str) and re.fullmatch(r'[0-9]{1,8}', chunk):
        chunk = int(chunk)
    chunk = chunk if type(chunk) is int and 0 <= chunk <= 10_000_000 else 0
    options = dict(mode='speed', task=data['task'], model=model, rounds=data['rounds'],
                   cooldown=data['cooldown'], context=context, slots=slots, chunk=chunk,
                   label=_text(data, 'label', 256, required=True), notes=_text(data, 'notes', 4096, multiline=True))
    for field in ('engine', 'gpu', 'quant'):
        options[field] = metadata.get(field) or '未知'
    if not minimal and not online and (server_log := _server_log()) is not None:
        options['server_log'] = server_log
    if not minimal and not online and not data.get('no_gpu') and shutil.which('nvidia-smi'):
        if 'TRIDENT_NVIDIA_INDEX' in os.environ:
            try:
                index = int(os.environ['TRIDENT_NVIDIA_INDEX'])
            except ValueError:
                index = -1
            if index < 0:
                raise ValueError('GPU 编号必须是非负整数')
        else:
            if metadata.get('engine') == 'Strata':
                index = probe.strata_gpu_index(endpoint, model, data.get('api_key', ''))
            else:
                index = local_gpu_index(endpoint.hostname, endpoint.port or (443 if endpoint.scheme == 'https' else 80))
        if index is not None:
            options['nvidia_index'] = index
    extra = dict(owner=owner, metadata=metadata)
    if not _public_text(owner, empty=True) or not _public_text(model):
        raise ValueError('作者名称无效或含隐私信息')
    if not _public_text(options['label']) or not _public_text(options['notes'], 4096, empty=True):
        raise ValueError('请从标签和备注中移除凭据、地址或本机路径')
    key = data.get('api_key')
    if key and any((key in v if len(key) >= 6 else redact_text(v, key) != v)
                   for v in (*options.values(), owner, *metadata.values()) if isinstance(v, str)):
        raise ValueError('请勿将 API Key 写入测试信息')
    return endpoint, options, extra


def monitor(a, path, stop):
    try:
        sample_gpu(a, path, stop)
    except (OSError, subprocess.SubprocessError):
        path.with_suffix(".incomplete").touch()


def sample_gpu(a, path, stop):
    with path.open("a") as f:
        while not stop.is_set():
            r = subprocess.run(
                [
                    "nvidia-smi",
                    "-i",
                    str(a.nvidia_index),
                    "--query-gpu=memory.used,utilization.gpu,temperature.gpu,power.draw,clocks.sm",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
            print(time.time(), r.stdout.strip(), sep=",", file=f, flush=True)
            stop.wait(2)


def measure(a, folder, fn):
    stop = threading.Event()
    if a.nvidia_index is not None:
        t = threading.Thread(
            target=monitor, args=(a, folder / "gpu.csv", stop), daemon=True
        )
        t.start()
    try:
        return fn()
    finally:
        stop.set()
        if a.nvidia_index is not None:
            t.join()


def _show_peaks(runs):
    decode = estimated = prefill = 0
    for run in runs:
        for row in run['speed']:
            early = row.pop('_early_cutoff', False)
            no_prefill = row.pop('_no_prefill', False)
            if early or row.get('code_invalid'):
                continue
            if row.get('timing_complete') is not False and row.get('tg'):
                if row.get('decode_estimated'):
                    estimated = max(estimated, row['tg'])
                else:
                    decode = max(decode, row['tg'])
            if not no_prefill and row.get('pp') and (row.get('cache') or 0) < row['tokens']:
                prefill = max(prefill, row['pp'])
    if decode or estimated:
        print(tr('峰值解码'), ('' if decode else '≈') + f'{decode or estimated:.1f}', tr('tokens/秒'))
    if prefill:
        print(tr('峰值预填充'), f'{prefill:.1f}', tr('tokens/秒'))


def speed(data, *, panel, cache_field=None, resume=None, session=None):
    endpoint, options, extra = _configure(data)
    if not data.get('minimal_telemetry'):
        probe.collect_weights(endpoint, data['api_key'], options['model'], extra['metadata'])
    uid = uuid4().hex
    folder = probe.ROOT / 'quick-jobs' / uid
    args = Namespace(url=endpoint.geturl(), api_key=data['api_key'], cache_field=cache_field,
                     _no_extensions=bool(data.get('minimal_telemetry')), **options)
    panel.configure(args.context, args.chunk)
    # Keep addresses, credentials and hardware paths out of the checkpoint.
    stable = {k: extra['metadata'][k] for k in ('engine_version', 'kv', 'spec', 'gpu_count', 'parallel',
              'draft_tokens', 'drafter', *probe.BUILD_FIELDS, *probe.WEIGHT_FIELDS) if k in extra['metadata']}
    identity = [CLIENT_REVISION, CHECKPOINT_FINGERPRINT, args.url, options, stable, cache_field,
                bool(data.get('minimal_telemetry'))]

    def fingerprint(values):
        return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()

    local_signature = signature = fingerprint(identity)
    if session:
        fixed = {k: v for k, v in session.meta.items() if k not in probe.OBSERVATIONS} if session.meta else session.meta
        web = session.web if data['mode'] == 'full' else None
        signature = fingerprint(identity + [session.origin, web, session.plan, session.review, fixed, data.get('message_policy')])
    saved = []
    if resume:
        if not re.fullmatch('[a-f0-9]{32}', resume):
            raise ValueError('断点与当前测试配置不一致')
        path = probe.ROOT / 'quick-jobs' / resume / 'checkpoint.json'
        state = probe.strict_json(path.read_bytes())
        saved = state.get('pairs') if isinstance(state, dict) else None
        count = len(list(performance.plan(args.context, args.task, False))) * 2
        if (not isinstance(saved, list) or state.get('signature') != signature or len(saved) > args.rounds
                or any(not isinstance(rows, list) or len(rows) % 2 or len(rows) > count
                       or (i + 1 < len(saved) and len(rows) != count) or not all(isinstance(s, dict) for s in rows)
                       for i, rows in enumerate(saved))):
            raise ValueError('断点与当前测试配置不一致')
        if session:
            session.restore(path.parent, sum(map(len, saved)))
        args._resuming = True
        for rows in saved:
            for sample in rows:
                if performance.timing_metadata(sample, sample.get('generated')).get('timing_complete') is False:
                    sample.update(timing_complete=False, tg=None)
                panel.sample(sample.get('tg'))
        panel.restore(state.get('clock'))
    folder.mkdir(parents=True, mode=0o700)
    log = folder / 'run.log'
    log.write_text(f'Tarnik AI {__version__} · quick-v3\n', encoding='utf-8')
    print(tr('中断后用原命令加 {} 继续测速').format('--resume ' + uid), flush=True)
    for name in ('server_log', 'nvidia_index'):
        setattr(args, name, options.pop(name, None))
    result = dict(options, id=uid, protocol='quick-v3', origin=datetime.now(timezone.utc).isoformat(),
                  platform_version=__version__, fingerprint=FINGERPRINT, trident=extra, runs=[])
    if session:
        session.save(folder)
    probe.save(folder / 'checkpoint.json', dict(signature=signature, pairs=saved, clock=panel.checkpoint()))

    def checkpoint(rows):
        nonlocal session, signature
        pairs = [r['speed'] for r in result['runs']] + [rows]
        if session and not session.run:
            # A lost ticket makes this and subsequent pairs local only.
            session, signature = None, local_signature
            (folder / 'session.json').unlink(missing_ok=True)
        if session:
            session.save(folder)
        probe.save(folder / 'checkpoint.json', dict(signature=signature, pairs=pairs, clock=panel.checkpoint()))

    with panel.live():
        for n in range(1, args.rounds + 1):
            run = folder / f'run{n}'
            run.mkdir()
            completed = saved[n - 1] if n <= len(saved) else []
            row = measure(args, run, lambda: performance.run(
                args, n, panel=panel, completed=completed, checkpoint=checkpoint, session=session))
            csv = run / 'gpu.csv'
            if csv.with_suffix('.incomplete').exists() or completed and args.nvidia_index is not None:
                result['notes'] += ' · ' + tr('第 {} 轮显卡采样不完整').format(n)
            elif csv.exists():
                row['gpu_samples'] = [line.split(',')[1:] for line in csv.read_text().splitlines()]
            result['runs'].append(row)
            with log.open('a', encoding='utf-8') as out:
                print(tr('第 {}/{} 轮').format(n, args.rounds), '·', tr('{} 个测速样本').format(len(row['speed'])), file=out)
        if data['mode'] == 'speed':
            panel.finish()
    _show_peaks(result['runs'])
    return result
