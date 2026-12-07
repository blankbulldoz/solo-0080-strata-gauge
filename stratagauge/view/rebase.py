"""换底规划：把原封存卷的读面投影到一条同几何的新父层链上。

规划只读取两个已打开的视图，不写入任何状态。每个地址被归入一种处理：

- ``inherit``    新父层链已提供同读值、同覆盖类型的条目，新子层不另存；
- ``store-data`` 原卷为数据块（含全零数据），新父层给不出等价读面，子层原样存块；
- ``store-zero`` 原卷为显式清零，新父层给不出等价读面，子层写显式清零；
- ``keep-hole``  原卷与新父层在该地址都没有条目，继续作为空洞；
- ``conflict``   原卷是空洞而新父层已分配块，空洞无法保留，须由人决定接受
                 显式清零（子层写 zero）或取消换底。

冲突地址的预期落项始终按“接受显式清零”计入 ``mark_map``，这样预览给出的
覆写数与确认后安装的子层内容完全一致；取消时不会安装任何层。
"""
from collections import Counter

from ..model.errors import GaugeError
from ..model.layers import digest
from ..model.marks import Mark
from .resolver import Cell, resolve


def mark_view(mark):
    if mark is None:
        return None
    if mark.kind == 'data':
        return {'kind': 'data', 'hex': mark.data.hex()}
    return {'kind': 'zero'}


def _review_key(record):
    """连续区间压缩键：处理方式、两侧覆盖描述与子层落项一致才合并。"""
    return (record['action'], record['old']['kind'], record['old']['source'],
            record['new']['kind'], record['new']['source'], record['mark'])


def compress_intervals(records):
    intervals = []
    index = 0
    while index < len(records):
        first = records[index]
        key = _review_key(first)
        end = index + 1
        while end < len(records) and _review_key(records[end]) == key:
            end += 1
        group = records[index:end]
        intervals.append({
            'start': first['lba'],
            'count': end - index,
            'action': first['action'],
            'old': first['old'],
            'new': first['new'],
            'mark': first['mark'],
            'addresses': [item['lba'] for item in group],
        })
        index = end
    return intervals


def classify(source_view, parent_view):
    if source_view.blocks != parent_view.blocks:
        raise GaugeError('换底要求原封存层与新父层具有相同卷几何。', 'geometry_mismatch', 400)
    blocks = source_view.blocks
    old_cells = resolve(source_view, range(blocks))
    new_cells = resolve(parent_view, range(blocks))

    records = []
    mark_map = {}
    conflicts = []
    totals = Counter({'inherit': 0, 'store_data': 0, 'store_zero': 0,
                      'keep_hole': 0, 'conflict': 0})

    for lba in range(blocks):
        old_cell = old_cells.get(lba, Cell(None))
        new_cell = new_cells.get(lba, Cell(None))
        old = old_cell.descriptor()
        new = new_cell.descriptor()
        record = {'lba': lba, 'old': old, 'new': new, 'mark': None}

        if old['kind'] != 'hole':
            # 原卷在旧链上有真实覆盖（数据或显式清零）。
            if new['kind'] == old['kind'] and new_cell.data == old_cell.data:
                # 新父层链已经给出同类型、同字节的读面；来源身份允许改变。
                record['action'] = 'inherit'
                totals['inherit'] += 1
            elif old['kind'] == 'data':
                mark = old_cell.mark
                record['action'] = 'store-data'
                record['mark'] = mark_view(mark)
                mark_map[lba] = mark
                totals['store_data'] += 1
            else:
                mark = Mark('zero')
                record['action'] = 'store-zero'
                record['mark'] = mark_view(mark)
                mark_map[lba] = mark
                totals['store_zero'] += 1
        elif new['kind'] == 'hole':
            # 两侧都无条目：换底后仍是未分配空洞。
            record['action'] = 'keep-hole'
            totals['keep_hole'] += 1
        else:
            # 原空洞撞上了新父层的已分配块：不能继续当空洞。
            record['action'] = 'conflict'
            record['mark'] = mark_view(Mark('zero'))
            mark_map[lba] = Mark('zero')
            totals['conflict'] += 1
            conflicts.append({'lba': lba, 'old': old, 'new': new})

        records.append(record)

    totals['addresses'] = blocks
    totals['child_data'] = totals['store_data']
    totals['child_zero'] = totals['store_zero'] + totals['conflict']
    totals['child_marks'] = len(mark_map)
    return {
        'blocks': blocks,
        'records': records,
        'intervals': compress_intervals(records),
        'conflicts': conflicts,
        'mark_map': mark_map,
        'totals': dict(totals),
    }


def child_manifest(plan):
    return [
        {'lba': lba, **mark_view(mark)}
        for lba, mark in sorted(plan['mark_map'].items())
    ]


def preview_report(source_id, parent_id, plan):
    """组装可审签的预览单；preview_id 绑定原层、新父层与将安装的完整内容。"""
    manifest = child_manifest(plan)
    layer_body = {
        'blocks': plan['blocks'],
        'parent': parent_id,
        'marks': [mark.body(lba) for lba, mark in sorted(plan['mark_map'].items())],
    }
    preview_id = digest({
        'rebase-preview': 1,
        'source': source_id,
        'parent': parent_id,
        'layer': layer_body,
    })
    return {
        'source': source_id,
        'parent': parent_id,
        'blocks': plan['blocks'],
        'preview_id': preview_id,
        'intervals': plan['intervals'],
        'conflicts': {
            'count': len(plan['conflicts']),
            'addresses': [item['lba'] for item in plan['conflicts']],
            'items': plan['conflicts'],
        },
        'totals': plan['totals'],
        'child_marks': manifest,
    }
