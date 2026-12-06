from .errors import GaugeError

BLOCK_BYTES = 512
MAX_BLOCKS = 4096
MAX_READ = 64
MAX_LAYERS = 24


def integer(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise GaugeError(f'{label}须为 {low} 至 {high} 的整数。')
    return value


def interval(start, count, size, limit=None):
    integer(start, '起始块', 0, size)
    integer(count, '块数', 0, min(size - start, limit) if limit is not None else size - start)
    return range(start, start + count)


def volume_size(value):
    return integer(value, '卷块数', 1, MAX_BLOCKS)
