import re

from .errors import GaugeError

MAX_PATTERN = 4096
_PAIRS = re.compile(r'(?:\?\?|[0-9a-fA-F]{2})+')


def parse_pattern(text):
    """Signature bytes: each character pair is a literal hex byte or a ?? wildcard."""
    if not isinstance(text, str) or not _PAIRS.fullmatch(text):
        raise GaugeError('签名须由十六进制字节或 ?? 通配字节组成。')
    if len(text) > 2 * MAX_PATTERN:
        raise GaugeError(f'签名长度须为 1 至 {MAX_PATTERN} 字节。')
    return [None if text[i:i + 2] == '??' else int(text[i:i + 2], 16) for i in range(0, len(text), 2)]


def compile_scan(tokens):
    parts = [re.escape(bytes([token])) if token is not None else b'[\x00-\xff]' for token in tokens]
    return re.compile(b'(?=' + b''.join(parts) + b')')
