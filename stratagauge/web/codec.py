import json

from ..model.errors import GaugeError
from ..transfer.packet import MAX_PACKET_BYTES

MAX_COMMAND_BYTES = 1024 * 1024


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('repeated JSON field')
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError('non-finite JSON number')


def request_body(headers, stream, path):
    if headers.get_content_type() != 'application/json':
        raise GaugeError('请提交 JSON 请求。', 'content_type', 415)
    limit = MAX_PACKET_BYTES if path.startswith(('/api/packets/', '/api/layout/')) else MAX_COMMAND_BYTES
    try:
        length = int(headers.get('Content-Length', ''))
    except ValueError as exc:
        raise GaugeError('需要合法请求长度。', 'length', 411) from exc
    if not 0 < length <= limit:
        raise GaugeError('请求长度超出可接收范围。', 'body_size', 413)
    try:
        payload = stream.read(length)
        if len(payload) != length:
            raise ValueError('truncated HTTP body')
        value = json.loads(payload.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (ValueError, RecursionError) as exc:
        raise GaugeError('JSON 无法读取，或包含重复字段。') from exc
    if not isinstance(value, dict):
        raise GaugeError('请求须为 JSON 对象。')
    return value
