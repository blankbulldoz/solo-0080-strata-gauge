from ..model.errors import GaugeError
from ..model.geometry import integer, volume_size
from ..model.layers import Layer, layer_id
from ..model.marks import parse_mark


def parse_layer(item):
    if not isinstance(item, dict) or set(item) != {'id', 'blocks', 'parent', 'marks'}:
        raise GaugeError('交接层字段不完整或无法识别。')
    key = layer_id(item['id'])
    blocks = volume_size(item['blocks'])
    parent = item['parent']
    if parent is not None:
        layer_id(parent)
    items = item['marks']
    if not isinstance(items, list) or len(items) > blocks:
        raise GaugeError('覆盖项数量超出卷几何。')
    marks = {}
    previous = -1
    for mark in items:
        if not isinstance(mark, dict):
            raise GaugeError('覆盖项须为对象。')
        lba = integer(mark.get('lba'), '覆盖地址', 0, blocks - 1)
        if lba <= previous:
            raise GaugeError('交接层覆盖地址须严格递增。')
        value = parse_mark(mark)
        if value.body(lba) != mark:
            raise GaugeError('交接层内容必须使用规范的小写十六进制。')
        marks[lba] = value
        previous = lba
    layer = Layer(blocks, parent, marks)
    if layer.key != key:
        raise GaugeError(f'层 {key[:12]} 的内容摘要不匹配。', 'digest_mismatch')
    return key, layer
