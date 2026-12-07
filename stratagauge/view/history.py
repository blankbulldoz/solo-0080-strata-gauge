from ..model.marks import ZERO_DATA
from ..volume.ancestry import ancestry
from .resolver import Cell

DEPART = 'depart'
RETURN = 'return'


def _chain_values(layers, tip, start, stop):
    """Visible (cell, owning source) values at each layer, ancestor first up to the tip."""
    chain = list(reversed(ancestry(layers, tip)))
    views = []
    inherited = {}
    for header in chain:
        layer_id = header['id']
        values = dict(inherited)
        for lba, mark in layers.marks.select(layer_id, start, stop).items():
            values[lba] = (Cell(layer_id, mark), layer_id)
        views.append((layer_id, values))
        inherited = values
    return chain, views


def _record(layers, tip, path, addresses, ancestor_value):
    start, stop = addresses.start, addresses.stop
    views = _chain_values(layers, tip, start, stop)[1]
    path_layers = set(path)
    records = []
    for lba in addresses:
        events = []
        matches = True
        for layer_id, values in views:
            cell, source = values.get(lba, (Cell(None), None))
            now_matches = cell.data == ancestor_value[lba]
            if layer_id in path_layers and now_matches != matches:
                events.append({'lba': lba, 'layer': layer_id,
                               'event': RETURN if now_matches else DEPART,
                               'source': source, 'kind': cell.kind})
            matches = now_matches
        if events:
            records.append({'lba': lba, 'events': events})
    return records


def history(layers, left_view, right_view, addresses):
    """Build the historical evidence tier for a sealed-layer comparison."""
    left_chain, right_chain = ancestry(layers, left_view.header['id']), ancestry(layers, right_view.header['id'])
    right_layers = {header['id']: header for header in right_chain}
    common = next((header for header in left_chain if header['id'] in right_layers), None)
    if common is None:
        return {'common_ancestor': None, 'left_path': [], 'right_path': [], 'records': []}
    start, stop = addresses.start, addresses.stop
    ancestor_marks = layers.marks.select(common['id'], start, stop)
    ancestor_value = {lba: mark.read for lba, mark in ancestor_marks.items()}
    baseline = {lba: ancestor_value.get(lba, ZERO_DATA) for lba in addresses}

    def segment(chain):
        for index, header in enumerate(chain):
            if header['id'] == common['id']:
                return [item['id'] for item in chain[:index][::-1]]
        return []

    left_path, right_path = segment(left_chain), segment(right_chain)
    return {'common_ancestor': common['id'],
            'left_path': left_path,
            'right_path': right_path,
            'records': {
                'left': _record(layers, left_chain[0]['id'], left_path, addresses, baseline),
                'right': _record(layers, right_chain[0]['id'], right_path, addresses, baseline)}}
