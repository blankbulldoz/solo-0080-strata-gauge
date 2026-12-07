"""Two-branch sealed-layer merge sessions.

Touched addresses are collected from marks that actually survive in sealed
layers between the common ancestor (exclusive) and each branch tip
(inclusive). A same-value rewrite therefore still counts as touched, while an
edit removed in a draft (恢复继承) never reaches any sealed layer and is
invisible here.
"""
from ..model.errors import GaugeError, conflict
from ..model.geometry import MAX_LAYERS, interval
from ..model.layers import Layer, layer_id
from ..view.resolver import Cell, resolve
from ..view.runs import runs
from .ancestry import ancestry
from .lifecycle import check_label
from .working_view import WorkingView


def _tip_view(layers, tip):
    chain = ancestry(layers, tip)
    return WorkingView(chain[0], [(header, layers.marks) for header in chain])


def _split_branches(layers, left_id, right_id):
    left_chain = ancestry(layers, left_id)
    right_chain = ancestry(layers, right_id)
    if left_chain[0]['blocks'] != right_chain[0]['blocks']:
        raise GaugeError('合并只接受等几何封存层。')
    right_index = {header['id']: depth for depth, header in enumerate(right_chain)}
    base = None
    for depth, header in enumerate(left_chain):
        if header['id'] in right_index:
            base = header
            left_depth, right_depth = depth, right_index[header['id']]
            break
    if base is None:
        raise GaugeError('两条封存分支没有共同祖先，无法合并。')
    # Branch paths are ordered newest-first, excluding the shared base.
    left_branch = [header['id'] for header in left_chain[:left_depth]]
    right_branch = [header['id'] for header in right_chain[:right_depth]]
    if not left_branch and not right_branch:
        raise GaugeError('两个封存层身份相同，没有可合并的分叉。')
    return base, left_branch, right_branch


def _touched(layers, branch, blocks):
    touched = set()
    for key in branch:
        touched.update(layers.marks.select(key, 0, blocks).keys())
    return touched


def _cell(view, cells, lba):
    cell = cells.get(lba)
    if cell is None:
        cell = Cell(None)
    return cell


def _preview(cell):
    return {'kind': cell.kind, 'source': cell.source, 'hex': cell.data.hex()}


def _decision(touched_left, touched_right, left_cell, right_cell):
    if touched_left and not touched_right:
        return {'touched_left': True, 'touched_right': False, 'conflict': False,
                'decided_side': 'left', 'kind': left_cell.kind, 'source': left_cell.source}
    if touched_right and not touched_left:
        return {'touched_left': False, 'touched_right': True, 'conflict': False,
                'decided_side': 'right', 'kind': right_cell.kind, 'source': right_cell.source}
    same = (left_cell.kind == right_cell.kind and left_cell.data == right_cell.data)
    if same:
        # Equal results merge directly; left is the canonical record but the
        # right branch is retained in the per-address audit trail.
        return {'touched_left': True, 'touched_right': True, 'conflict': False,
                'decided_side': 'left', 'kind': left_cell.kind, 'source': left_cell.source}
    return {'touched_left': True, 'touched_right': True, 'conflict': True,
            'decided_side': None, 'kind': None, 'source': None}


def start_merge(merges, layers, body):
    label = check_label(body.get('label'))
    left_id = layer_id(body.get('left'))
    right_id = layer_id(body.get('right'))
    base, left_branch, right_branch = _split_branches(layers, left_id, right_id)
    blocks = base['blocks']
    # The merge layer sits directly on the common ancestor, so its chain depth
    # is the base chain plus one.
    if len(ancestry(layers, base['id'])) >= MAX_LAYERS:
        raise GaugeError('合并层会超过支持的链深。')

    touched_left = _touched(layers, left_branch, blocks)
    touched_right = _touched(layers, right_branch, blocks)
    left_view, right_view = _tip_view(layers, left_id), _tip_view(layers, right_id)
    left_cells = resolve(left_view, range(blocks))
    right_cells = resolve(right_view, range(blocks))

    decisions = {}
    for lba in sorted(touched_left | touched_right):
        left_cell = _cell(left_view, left_cells, lba)
        right_cell = _cell(right_view, right_cells, lba)
        decisions[lba] = _decision(lba in touched_left, lba in touched_right,
                                   left_cell, right_cell)
    session_id = merges.create(label, blocks, base['id'], left_id, right_id,
                               left_branch, right_branch, decisions)
    return merge_detail(merges, layers, session_id)


def merge_detail(merges, layers, session_id):
    session = merges.get(session_id)
    blocks = session['blocks']
    decisions = merges.decisions(session_id)
    left_view = _tip_view(layers, session['left_tip'])
    right_view = _tip_view(layers, session['right_tip'])
    left_cells = resolve(left_view, range(blocks))
    right_cells = resolve(right_view, range(blocks))

    rows, entries, pending = [], [], 0
    for lba in range(blocks):
        item = decisions.get(lba)
        if item is None:
            continue
        left_cell = _cell(left_view, left_cells, lba)
        right_cell = _cell(right_view, right_cells, lba)
        if item['conflict']:
            if item['decided_side'] is None:
                state = 'pending'
                pending += 1
            else:
                state = 'resolved'
        else:
            state = 'auto'
        rows.append((lba, {'lba': lba, 'state': state,
                           'left': {'touched': bool(item['touched_left']), **_preview(left_cell)},
                           'right': {'touched': bool(item['touched_right']), **_preview(right_cell)},
                           'decided_side': item['decided_side']}))
        entries.append({'lba': lba, 'state': state, 'decided_side': item['decided_side'],
                        'touched_left': bool(item['touched_left']),
                        'touched_right': bool(item['touched_right'])})
    segments = list(runs((lba, {'state': descriptor['state'],
                                'decided_side': descriptor['decided_side']})
                         for lba, descriptor in rows))
    total_conflicts = sum(1 for item in decisions.values() if item['conflict'])
    return {'id': session_id, 'label': session['label'], 'state': session['state'],
            'revision': session['revision'], 'blocks': blocks,
            'base': session['base'], 'left_tip': session['left_tip'],
            'right_tip': session['right_tip'], 'left_branch': session['left_branch'],
            'right_branch': session['right_branch'],
            'counts': {'touched': len(decisions), 'pending': pending,
                       'resolved': len(decisions) - pending, 'conflicts': total_conflicts},
            'segments': segments, 'decisions': entries,
            'addresses': [descriptor for _, descriptor in rows],
            'sealed': session['sealed']}


def _open_session(merges, body):
    if not isinstance(body, dict):
        raise GaugeError('合并会话标识缺失。')
    session = merges.get(body.get('merge'))
    if session['state'] != 'open':
        raise conflict('该合并会话已发布。')
    revision = body.get('revision')
    if type(revision) is not int or revision != session['revision']:
        raise conflict('修订已经变化，请重新拉取合并会话后再操作。')
    return session


def decide(merges, layers, body):
    session = _open_session(merges, body)
    side = body.get('side')
    if side not in ('left', 'right'):
        raise GaugeError("择侧须为 'left' 或 'right'。")
    addresses = interval(body.get('start'), body.get('count'), session['blocks'])
    decisions = merges.decisions(session['id'])
    for lba in addresses:
        item = decisions.get(lba)
        if item is None or not item['conflict']:
            raise GaugeError(f'块 {lba} 不是待处理冲突区段。')
        if item['decided_side'] is not None:
            raise conflict(f'块 {lba} 已经择侧。')
        if (side == 'left' and not item['touched_left']) or (side == 'right' and not item['touched_right']):
            raise GaugeError(f'块 {lba} 所选一侧并未碰过该地址。')
        merges.resolve(session['id'], lba, side)
    return merge_detail(merges, layers, session['id'])


def publish(merges, layers, body):
    session = _open_session(merges, body)
    pending = merges.pending(session['id'])
    if pending:
        raise conflict(f'仍有 {len(pending)} 个待处理冲突块，全部择侧后才能发布。')
    blocks = session['blocks']
    decisions = merges.decisions(session['id'])
    left_view = _tip_view(layers, session['left_tip'])
    right_view = _tip_view(layers, session['right_tip'])
    left_cells = resolve(left_view, range(blocks))
    right_cells = resolve(right_view, range(blocks))
    merged_marks = {}
    for lba, item in decisions.items():
        view, cells = (left_view, left_cells) if item['decided_side'] == 'left' else (right_view, right_cells)
        cell = _cell(view, cells, lba)
        if cell.mark is None:
            raise GaugeError(f'块 {lba} 缺少可用封存覆盖。')
        merged_marks[lba] = cell.mark
    # Read parent is the common ancestor: untouched addresses keep inheriting
    # through the base chain, and neither branch gains structural privilege.
    merged = Layer(blocks, session['base'], merged_marks)
    sealed, added = layers.install(merged)
    merges.mark_published(session['id'], sealed)
    detail = merge_detail(merges, layers, session['id'])
    detail['published'] = {'id': sealed, 'added': added, 'marks': len(merged_marks),
                           'parent': session['base']}
    return detail
