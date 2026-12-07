from ..model.errors import GaugeError, conflict
from ..model.geometry import integer, volume_size
from ..model.layers import Layer, layer_id
from .ancestry import check_fork


def check_label(label):
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 64 or any(
            ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in label):
        raise GaugeError('卷名须为 1 至 64 个非控制字符。')
    return label.strip()


def new_draft(drafts, layers, body):
    label = check_label(body.get('label'))
    parent = body.get('parent')
    if parent is None:
        blocks = volume_size(body.get('blocks'))
    else:
        blocks = check_fork(layers, layer_id(parent))
        if 'blocks' in body and volume_size(body['blocks']) != blocks:
            raise GaugeError('派生卷须沿用父层几何。')
    return drafts.create(label, blocks, parent)


def check_editable(row, body):
    revision = integer(body.get('revision'), '修订号', 0, 2**63 - 1)
    if row['state'] != 'open':
        raise conflict('该工作层已经结束。')
    if row['revision'] != revision:
        raise conflict('修订已经变化，请重新打开卷后再操作。')


def seal(drafts, layers, key, body):
    row = drafts.get(key)
    check_editable(row, body)
    layer = Layer(row['blocks'], row['parent'], drafts.marks.select(key))
    sealed, _ = layers.install(layer)
    return drafts.finish(key, 'sealed', sealed)


def abandon(drafts, key, body):
    row = drafts.get(key)
    check_editable(row, body)
    return drafts.finish(key, 'abandoned')
