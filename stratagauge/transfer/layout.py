"""冷库布局规划：为一组交接顶层在保留祖先链与单独扁平封存之间选择最省空间的组合。

计价（同摘要只计一次）：每个不同层摘要 64 字节，每个实际保存的覆盖条目 16 字节，
数据条目再加 512 字节。布局包格式 1 携带去重后的层与每卷的链归属，可在空卷仓恢复，
并记录原顶层标识到恢复卷的映射。
"""
from ..model.errors import GaugeError, conflict
from ..model.geometry import MAX_LAYERS, integer
from ..model.layers import Layer, layer_id
from ..store.layer_table import Layers
from ..volume.ancestry import ancestry
from .decode import parse_layer

FORMAT = 'stratagauge-layout'
VERSION = 1
MAX_TIPS = 12
SUMMARY_BYTES = 64
MARK_BYTES = 16
DATA_BYTES = 512
LAYOUTS = ('chain', 'flat')


def parse_tips(body):
    items = body.get('tips')
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_TIPS:
        raise GaugeError(f'交接顶层须为 1 至 {MAX_TIPS} 个封存层。')
    tips = [layer_id(item) for item in items]
    if len(set(tips)) != len(tips):
        raise GaugeError('交接顶层须互不相同。')
    return tips


def parse_budget(body, required=True):
    value = body.get('budget')
    if value is None and not required:
        return None
    return integer(value, '预算', 0, 2**63 - 1)


def counts(layer):
    return len(layer.marks), sum(1 for mark in layer.marks.values() if mark.kind == 'data')


def price(item):
    marks, data = item
    return SUMMARY_BYTES + MARK_BYTES * marks + DATA_BYTES * data


def options(layers, tip):
    """Return (base-first chain of (key, layer), flattened projection layer)."""
    headers = ancestry(layers, tip)
    chain = [(header['id'], layers.load(header['id'])) for header in reversed(headers)]
    visible = {}
    for key, layer in reversed(chain):
        for lba, mark in layer.marks.items():
            visible.setdefault(lba, mark)
    return chain, Layer(chain[0][1].blocks, None, visible)


def optimize(layers, tips):
    """Pick chain or flat per volume so that deduplicated cold-store bytes are minimal.

    Ties resolve toward preserving ancestry (the all-chain plan is examined first).
    """
    volumes = []
    for tip in tips:
        chain, flat = options(layers, tip)
        volumes.append({'tip': tip, 'chain': chain, 'flat': flat,
                        'costs': {'chain': {key: counts(layer) for key, layer in chain},
                                  'flat': {flat.key: counts(flat)}}})
    best = None
    for mask in range(1 << len(volumes)):
        merged = {}
        for index, volume in enumerate(volumes):
            for key, value in volume['costs']['flat' if mask >> index & 1 else 'chain'].items():
                merged.setdefault(key, value)
        total = sum(price(value) for value in merged.values())
        if best is None or total < best[2]:
            best = (mask, merged, total)
    mask, merged, total = best
    for index, volume in enumerate(volumes):
        volume['layout'] = LAYOUTS[mask >> index & 1]
    return volumes, merged, total


def composition(merged):
    marks = sum(marks for marks, _ in merged.values())
    data = sum(data for _, data in merged.values())
    return {'summaries': len(merged), 'marks': marks, 'data': data,
            'summary_bytes': SUMMARY_BYTES * len(merged), 'mark_bytes': MARK_BYTES * marks,
            'data_bytes': DATA_BYTES * data}


def volume_report(volume):
    layout = volume['layout']
    return {'tip': volume['tip'], 'layout': layout,
            'recovered': volume['chain'][-1][0] if layout == 'chain' else volume['flat'].key,
            'layers': len(volume['chain']) if layout == 'chain' else 1,
            'chain_bytes': sum(price(value) for value in volume['costs']['chain'].values()),
            'flat_bytes': sum(price(value) for value in volume['costs']['flat'].values())}


def plan_layout(layers, body):
    tips = parse_tips(body)
    budget = parse_budget(body)
    volumes, merged, total = optimize(layers, tips)
    return {'budget': budget, 'fits': total <= budget, 'total': total,
            'deficit': max(0, total - budget), 'composition': composition(merged),
            'volumes': [volume_report(volume) for volume in volumes]}


def build_bundle(layers, body):
    tips = parse_tips(body)
    budget = parse_budget(body, required=False)
    volumes, merged, total = optimize(layers, tips)
    if budget is not None and total > budget:
        raise GaugeError(f'最省方案需 {total} 字节，超出预算 {budget} 字节。', 'budget_exceeded', 409)
    emitted = {}
    order = []
    result = []
    for volume in volumes:
        if volume['layout'] == 'chain':
            chain = volume['chain']
        else:
            flat = volume['flat']
            chain = [(flat.key, flat)]
        for key, layer in chain:
            if key not in emitted:
                emitted[key] = layer
                order.append(key)
        result.append({'tip': volume['tip'], 'layout': volume['layout'],
                       'recovered': chain[-1][0], 'chain': [key for key, _ in chain]})
    return {'format': FORMAT, 'version': VERSION, 'volumes': result,
            'layers': [{'id': key, **emitted[key].body()} for key in order]}


def check_bundle(body):
    if not isinstance(body, dict) or set(body) != {'format', 'version', 'volumes', 'layers'} \
            or body['format'] != FORMAT:
        raise GaugeError('无法识别布局包。')
    integer(body.get('version'), '交接格式版本', VERSION, VERSION)
    volumes = body['volumes']
    items = body['layers']
    if not isinstance(volumes, list) or not 1 <= len(volumes) <= MAX_TIPS:
        raise GaugeError(f'布局包须包含 1 至 {MAX_TIPS} 卷。')
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_TIPS * MAX_LAYERS:
        raise GaugeError(f'布局包须包含 1 至 {MAX_TIPS * MAX_LAYERS} 层。')
    checked = {}
    for item in items:
        key, layer = parse_layer(item)
        if key in checked or (layer.parent is not None and layer.parent not in checked):
            raise GaugeError('布局包须按基底至顶层顺序排列且不重复。', 'invalid_layout')
        checked[key] = layer
    mapping = []
    tips = set()
    referenced = set()
    for volume in volumes:
        if not isinstance(volume, dict) or set(volume) != {'tip', 'layout', 'recovered', 'chain'}:
            raise GaugeError('布局包卷字段不完整或无法识别。')
        tip = layer_id(volume['tip'])
        recovered = layer_id(volume['recovered'])
        layout = volume['layout']
        if layout not in LAYOUTS:
            raise GaugeError('布局须为保留祖先链或扁平封存。')
        chain = volume['chain']
        if not isinstance(chain, list) or not 1 <= len(chain) <= MAX_LAYERS:
            raise GaugeError(f'卷链须包含 1 至 {MAX_LAYERS} 层。')
        keys = [layer_id(key) for key in chain]
        if len(set(keys)) != len(keys) or any(key not in checked for key in keys):
            raise GaugeError('卷链引用了缺失或重复的层。', 'invalid_layout')
        if tip in tips:
            raise GaugeError('交接顶层须互不相同。')
        tips.add(tip)
        if checked[keys[0]].parent is not None:
            raise GaugeError('卷链须追溯到无父基底。', 'invalid_layout')
        for previous, current in zip(keys, keys[1:]):
            if checked[current].parent != previous or checked[current].blocks != checked[previous].blocks:
                raise GaugeError('卷链父子链接或几何不符。', 'invalid_layout')
        if recovered != keys[-1]:
            raise GaugeError('恢复卷须为卷链末层。', 'invalid_layout')
        if layout == 'chain' and tip != recovered:
            raise GaugeError('保留祖先链的卷须以原顶层恢复。', 'invalid_layout')
        if layout == 'flat' and len(keys) != 1:
            raise GaugeError('扁平封存的卷链须为单个无父层。', 'invalid_layout')
        referenced.update(keys)
        mapping.append({'tip': tip, 'layout': layout, 'recovered': recovered})
    if referenced != set(checked):
        raise GaugeError('布局包含有未被任何卷引用的层。', 'invalid_layout')
    return mapping, checked


def bundle_summary(mapping, checked):
    return {'volumes': mapping, 'layers': len(checked),
            'marks': sum(len(layer.marks) for layer in checked.values())}


def receive_bundle(database, body):
    mapping, checked = check_bundle(body)
    added = 0
    with database.transaction(write=True) as conn:
        layers = Layers(conn)
        for key, layer in checked.items():
            _, installed = layers.install(layer, key)
            if not installed and layers.load(key) != layer:
                raise conflict(f'仓内层 {key[:12]} 与布局包不一致。')
            added += installed
    return {**bundle_summary(mapping, checked), 'added': added}
