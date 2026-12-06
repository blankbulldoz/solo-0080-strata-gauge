from itertools import groupby


def runs(items):
    """Compress a consecutive stream of (address, descriptor) pairs."""
    for descriptor, group in groupby(items, key=lambda pair: pair[1]):
        start, _ = next(group)
        count = 1 + sum(1 for _ in group)
        yield {'start': start, 'count': count, **descriptor}
