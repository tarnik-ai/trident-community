"""Keep model credentials out of station answers and user-supplied labels."""
import json
import re
from . import messages, probe


def check_key(key):
    if not isinstance(key, str) or not re.fullmatch(r'[!-~]{0,4096}', key):
        raise ValueError('请只填写 API Key，不要加 Bearer 前缀或空格')


def redact_text(value, key):
    # Short credentials must not rewrite every word in a generated answer.
    if len(key) < 8:
        return re.sub(r'(?<!\w)' + re.escape(key) + r'(?!\w)', '[redacted]', value)
    return value.replace(key, '[redacted]')


def _redact(chunk, key):
    if not key or (key.encode() not in chunk and b'\\' not in chunk):
        return chunk
    # Redact decoded values, preserving JSON syntax, protocol fields and counters.
    def clean(value):
        if isinstance(value, str):
            return redact_text(value, key)
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, dict):
            return {name: clean(item) for name, item in value.items()}
        return value

    if chunk.strip() in (b'data: [DONE]', b'data:[DONE]'):
        return chunk
    payload = chunk.removeprefix(b'data:').strip()
    try:
        value = messages.loads(payload)
    except (ValueError, UnicodeError):
        prefix = b'data:' if chunk.startswith(b'data:') else b''
        return prefix + chunk[len(prefix):].replace(key.encode(), b'[redacted]')
    return chunk.replace(payload, json.dumps(clean(value), separators=(',', ':')).encode(), 1)


_PRIVATE_VALUE = re.compile(
    r"[\w+.-]+://|(?:^|[\s=\"'])(?:~/|/|[a-z]:[\\/])(?=\S)|"
    r"\blocalhost:\d+|\bbearer\s+[\w.+/=~-]{8,}|\bsecret\s*[:=]", re.I,
)


def _text(value, limit=256, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        return False
    return not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]", value)


def _public_text(value, limit=256, empty=False):
    return _text(value, limit, empty) and not (probe._PRIVATE.search(value) or _PRIVATE_VALUE.search(value))
