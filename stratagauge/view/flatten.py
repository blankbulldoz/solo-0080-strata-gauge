from ..model.layers import Layer
from .resolver import resolve


def flatten(view, layers):
    effective = resolve(view, range(view.blocks))
    independent = Layer(view.blocks, None, {lba: cell.mark for lba, cell in effective.items()})
    key, added = layers.install(independent)
    return {'id': key, 'added': added, 'blocks': view.blocks, 'marks': len(effective)}
