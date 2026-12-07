from collections import Counter

from ..model.errors import GaugeError
from ..model.geometry import interval
from . import history
from .resolver import Cell, resolve
from .runs import runs


def compare(layers, left, right, start, count):
    if left.blocks != right.blocks:
        raise GaugeError('对照需要相同卷几何。')
    addresses = interval(start, count, left.blocks)
    a, b = resolve(left, addresses), resolve(right, addresses)
    totals = Counter()

    def comparisons():
        for lba in addresses:
            x, y = a.get(lba, Cell(None)), b.get(lba, Cell(None))
            relation = 'bytes' if x.data != y.data else 'source' if x.descriptor() != y.descriptor() else 'same'
            totals[relation] += 1
            yield lba, {'relation': relation, 'left': x.descriptor(), 'right': y.descriptor()}

    segments = list(runs(comparisons()))
    evidence = history.history(layers, left, right, addresses)
    return {'start': start, 'count': count, 'runs': segments,
            'counts': {k: totals[k] for k in ('bytes', 'source', 'same')},
            'history': evidence}
