from collections import Counter

from ..model.geometry import interval, MAX_READ, BLOCK_BYTES
from .resolver import Cell, resolve
from .runs import runs


def read(view, start, count):
    addresses = interval(start, count, view.blocks, MAX_READ)
    values = resolve(view, addresses)
    rows = []
    for lba in addresses:
        cell = values.get(lba, Cell(None))
        rows.append({'lba': lba, **cell.descriptor(), 'hex': cell.data.hex()})
    return {'start': start, 'count': count, 'rows': rows}


def volume_map(view):
    addresses = range(view.blocks)
    values = resolve(view, addresses)
    top_id = view.sources[0][0]['id']
    counts = Counter(cell.kind for cell in values.values())
    counts['hole'] = len(addresses) - len(values)
    own = Counter(cell.kind for cell in values.values() if cell.source == top_id)
    return {'volume': view.header, 'chain': [header['id'] for header, _ in view.sources],
            'runs': list(runs((lba, values.get(lba, Cell(None)).descriptor()) for lba in addresses)),
            'counts': {k: counts[k] for k in ('data', 'zero', 'hole')},
            'own': {k: own[k] for k in ('data', 'zero')},
            'visible_data_bytes': counts['data'] * BLOCK_BYTES,
            'top_data_bytes': own['data'] * BLOCK_BYTES}
