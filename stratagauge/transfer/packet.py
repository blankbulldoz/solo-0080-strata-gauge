from dataclasses import dataclass

from ..model.errors import GaugeError
from ..model.geometry import BLOCK_BYTES, MAX_LAYERS, integer
from ..model.layers import canonical, layer_id
from ..volume.ancestry import ancestry
from .decode import parse_layer

FORMAT = 'stratagauge-chain'
# 格式 1：基底至顶层的完整同几何层链。
VERSION_FULL = 1
# 格式 2：相对接收仓已持有的省略边界 base，只携带其后的缺失后缀。
VERSION_SUFFIX = 2
# 向后兼容的默认版本常量。
VERSION = VERSION_FULL
# At most 24 layers x 4096 blocks x about 1070 UTF-8 bytes per mark in canonical JSON.
MAX_PACKET_BYTES = 112 * 1024 * 1024


def layer_payload(layer):
    """Block payload accounting for one layer.

    数据块负载按实际保存的完整 512 字节计（全零数据也算）；显式清零不携带负载。
    """
    data_blocks = sum(1 for mark in layer.marks.values() if mark.kind == 'data')
    return {'marks': len(layer.marks), 'data_blocks': data_blocks,
            'block_bytes': data_blocks * BLOCK_BYTES}


def _packet_item(layers, ref):
    layer = layers.load(ref)
    return {'id': ref, **layer.body()}, layer


def export_chain(layers, key):
    """格式 1：导出从基底到顶层的完整层链包。"""
    stack = ancestry(layers, key)
    items = []
    for header in reversed(stack):
        item, _ = _packet_item(layers, header['id'])
        items.append(item)
    return {'format': FORMAT, 'version': VERSION_FULL, 'tip': key, 'layers': items}


def export_suffix(layers, key, base):
    """格式 2：以接收仓声明持有的边界层 base 为省略点，导出其后的后缀。

    返回 (packet, savings)。base 必须位于 key 的完整祖先链上；base 即顶层时
    后缀为空，表示没有需要补发的层。
    """
    key = layer_id(key)
    base = layer_id(base)
    stack = list(reversed(ancestry(layers, key)))  # 基底 → 顶层的表头
    boundary_index = next((i for i, header in enumerate(stack) if header['id'] == base), None)
    if boundary_index is None:
        raise GaugeError('省略边界不在该顶层的完整祖先链上，不能构造轻量交接包。', 'bad_boundary')

    omitted_headers = stack[:boundary_index + 1]
    suffix_headers = stack[boundary_index + 1:]
    items, sent_layers = [], []
    for header in suffix_headers:
        item, layer = _packet_item(layers, header['id'])
        items.append(item)
        sent_layers.append(layer)
    omitted_layers = [layers.load(header['id']) for header in omitted_headers]

    packet = {'format': FORMAT, 'version': VERSION_SUFFIX, 'tip': key,
              'base': base, 'layers': items}

    omitted_payload = _sum_payload(omitted_layers)
    sent_payload = _sum_payload(sent_layers)
    full_packet = export_chain(layers, key)
    full_bytes = len(canonical(full_packet))
    suffix_bytes = len(canonical(packet))
    savings = {
        'format': FORMAT,
        'version': VERSION_SUFFIX,
        'tip': key,
        'base': base,
        'full_layers': len(stack),
        'omitted_layers': len(omitted_headers),
        'sent_layers': len(suffix_headers),
        'omitted_marks': omitted_payload['marks'],
        'sent_marks': sent_payload['marks'],
        'saved_data_blocks': omitted_payload['data_blocks'],
        'saved_block_bytes': omitted_payload['block_bytes'],
        'sent_data_blocks': sent_payload['data_blocks'],
        'sent_block_bytes': sent_payload['block_bytes'],
        'full_packet_bytes': full_bytes,
        'suffix_packet_bytes': suffix_bytes,
        'saved_packet_bytes': max(0, full_bytes - suffix_bytes),
    }
    return packet, savings


def _sum_payload(layers):
    total = {'marks': 0, 'data_blocks': 0, 'block_bytes': 0}
    for layer in layers:
        payload = layer_payload(layer)
        total['marks'] += payload['marks']
        total['data_blocks'] += payload['data_blocks']
        total['block_bytes'] += payload['block_bytes']
    return total


@dataclass(frozen=True)
class VerifiedPacket:
    version: int
    tip: str
    checked: dict       # 包内携带层：key -> Layer，按基底至顶层顺序
    base: str | None = None
    blocks: int | None = None


def _parse_sequence(items, initial_parent):
    """逐层解析并核验摘要、地址顺序、重复身份、父边链接与同几何。"""
    checked = {}
    parent = initial_parent
    blocks = None
    for item in items:
        key, layer = parse_layer(item)
        if key in checked or layer.parent != parent or (blocks is not None and layer.blocks != blocks):
            raise GaugeError('交接包须按基底至顶层顺序包含完整且同几何的层链。', 'invalid_chain')
        checked[key] = layer
        parent = key
        blocks = layer.blocks
    return checked, parent, blocks


def verify_packet(body):
    """核验交接包结构与每层内容身份，返回 VerifiedPacket（不落盘）。"""
    if not isinstance(body, dict) or body.get('format') != FORMAT:
        raise GaugeError('无法识别交接包。')
    version = integer(body.get('version'), '交接格式版本', VERSION_FULL, VERSION_SUFFIX)

    if version == VERSION_FULL:
        if set(body) != {'format', 'version', 'tip', 'layers'}:
            raise GaugeError('交接包字段不完整或无法识别。')
        tip = layer_id(body['tip'])
        items = body['layers']
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_LAYERS:
            raise GaugeError('交接包须包含 1 至 24 层。')
        checked, last_parent, blocks = _parse_sequence(items, None)
        if tip != last_parent:
            raise GaugeError('交接包末层与顶层身份不符。', 'invalid_chain')
        return VerifiedPacket(VERSION_FULL, tip, checked, None, blocks)

    if set(body) != {'format', 'version', 'tip', 'base', 'layers'}:
        raise GaugeError('轻量交接包字段不完整或无法识别。')
    tip = layer_id(body['tip'])
    base = layer_id(body['base'])
    items = body['layers']
    if not isinstance(items, list) or len(items) > MAX_LAYERS:
        raise GaugeError('轻量交接包后缀须包含 0 至 24 层。')
    checked, last_parent, blocks = _parse_sequence(items, base)
    if not items:
        if tip != base:
            raise GaugeError('空后缀轻量包的顶层须与省略边界身份一致。', 'invalid_chain')
    elif tip != last_parent:
        raise GaugeError('轻量包末层与顶层身份不符。', 'invalid_chain')
    return VerifiedPacket(VERSION_SUFFIX, tip, checked, base, blocks)


def verify(body):
    """兼容入口：返回 (tip, 包内层字典)。格式 2 时字典只含后缀层。"""
    verified = verify_packet(body)
    return verified.tip, verified.checked


def summary(tip, checked):
    return {'tip': tip, 'layers': len(checked), 'blocks': checked[tip].blocks,
            'marks': sum(len(layer.marks) for layer in checked.values())}


def packet_summary(verified):
    """两种格式统一的核验/接收摘要；格式 2 额外携带版本与省略边界。"""
    if verified.checked:
        blocks = verified.blocks
        marks = sum(len(layer.marks) for layer in verified.checked.values())
    else:
        blocks, marks = None, 0
    reply = {'tip': verified.tip, 'layers': len(verified.checked),
             'blocks': blocks, 'marks': marks}
    if verified.version == VERSION_SUFFIX:
        reply['version'] = VERSION_SUFFIX
        reply['base'] = verified.base
    else:
        reply['version'] = VERSION_FULL
    return reply
