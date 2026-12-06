from ..model.errors import GaugeError
from ..model.geometry import MAX_LAYERS, integer
from ..model.layers import layer_id
from ..volume.ancestry import ancestry
from .decode import parse_layer

FORMAT = 'stratagauge-chain'
VERSION = 1
# At most 24 layers x 4096 blocks x about 1070 UTF-8 bytes per mark in canonical JSON.
MAX_PACKET_BYTES = 112 * 1024 * 1024


def export_chain(layers, key):
    stack = ancestry(layers, key)
    items = []
    for header in reversed(stack):
        ref = header['id']
        layer = layers.load(ref)
        items.append({'id': ref, **layer.body()})
    return {'format': FORMAT, 'version': VERSION, 'tip': key, 'layers': items}


def verify(body):
    if set(body) != {'format', 'version', 'tip', 'layers'} or body['format'] != FORMAT:
        raise GaugeError('无法识别交接包。')
    integer(body['version'], '交接格式版本', VERSION, VERSION)
    tip = layer_id(body['tip'])
    items = body['layers']
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_LAYERS:
        raise GaugeError('交接包须包含 1 至 24 层。')
    checked = {}
    parent = None
    blocks = None
    for item in items:
        key, layer = parse_layer(item)
        if key in checked or layer.parent != parent or (blocks is not None and layer.blocks != blocks):
            raise GaugeError('交接包须按基底至顶层顺序包含完整且同几何的层链。', 'invalid_chain')
        checked[key] = layer
        parent, blocks = key, layer.blocks
    if tip != parent:
        raise GaugeError('交接包末层与顶层身份不符。', 'invalid_chain')
    return tip, checked


def summary(tip, checked):
    return {'tip': tip, 'layers': len(checked), 'blocks': checked[tip].blocks,
            'marks': sum(len(layer.marks) for layer in checked.values())}
