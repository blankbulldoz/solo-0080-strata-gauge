from ..model.errors import GaugeError
from ..model.geometry import MAX_LAYERS


def ancestry(layers, start):
    """Return newest-first immutable headers."""
    result = []
    seen = set()
    while start is not None:
        if start in seen or len(result) == MAX_LAYERS:
            raise GaugeError('封存链循环或超过支持的深度。')
        seen.add(start)
        header = layers.header(start)
        if result and header['blocks'] != result[0]['blocks']:
            raise GaugeError('父子卷几何不一致。')
        result.append(header)
        start = header['parent']
    return result


def check_fork(layers, parent):
    items = ancestry(layers, parent)
    if len(items) >= MAX_LAYERS:
        raise GaugeError('该父层已达到最大链深。')
    return items[0]['blocks']
