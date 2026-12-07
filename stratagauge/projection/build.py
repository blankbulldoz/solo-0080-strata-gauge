"""从稳定读视图构建段投影产物。

构建与区间读取共用 :func:`stratagauge.view.resolver.resolve`，因此投影里的
每一个有效源块都遵循同一套首次命中规则：数据块保存负载（含全零数据）、
显式清零直接为零并遮挡父层、无条目记为空洞。

选择参数以源卷 512 字节逻辑块计：``start`` 是起始逻辑块（包含），
``length`` 是保留的源块数；``block_size`` 是旧设备使用的目标块长
（1024 或 4096）。输出块从选择起点重新编号，末尾不足一个目标块时补零，
原有效字节数写入 ``valid_length``。
"""
from ..model.errors import GaugeError
from ..model.geometry import BLOCK_BYTES, integer
from ..view.resolver import Cell, resolve
from . import artifact


def parse_request(body, source_blocks):
    """校验投影请求，返回 ``(start_lba, length_blocks, block_size)``。"""
    if not isinstance(body, dict):
        raise GaugeError('段投影请求须为 JSON 对象。')
    if set(body) != {'start', 'length', 'block_size'}:
        raise GaugeError('段投影请求须且仅须包含 start、length、block_size 三个字段。')
    start = integer(body['start'], '起始逻辑块', 0, source_blocks - 1)
    length = integer(body['length'], '保留长度（源 512 字节块数）', 1, source_blocks - start)
    block_size = integer(body['block_size'], '目标块长', 1, 4096)
    if block_size not in artifact.TARGET_BLOCK_SIZES:
        raise GaugeError('目标块长仅支持 1024 或 4096 字节（源块长固定 512）。')
    return start, length, block_size


def _merge_run(runs, cursor, kind, source, lba):
    """把当前源块并入与上一运行同来源同种类的连续区间。"""
    previous = runs[-1] if runs else None
    if (previous is not None and previous['kind'] == kind
            and previous['source'] == source
            and previous['offset'] + previous['length'] == cursor):
        previous['length'] += BLOCK_BYTES
        previous['source_count'] += 1
        return
    run = {'offset': cursor, 'length': BLOCK_BYTES, 'kind': kind, 'source': source,
           'source_start_lba': lba, 'source_count': 1}
    runs.append(run)


def build(view, body):
    """为打开的读视图构建完整段投影信封（含摘要）。"""
    start, length_blocks, block_size = parse_request(body, view.blocks)
    stop = start + length_blocks
    cells = resolve(view, range(start, stop))

    image = bytearray()
    runs = []
    cursor = 0
    for lba in range(start, stop):
        cell = cells.get(lba, Cell(None))
        # Cell.data 对 data 返回保存负载，对 zero/hole 返回 512 个零字节。
        image.extend(cell.data)
        _merge_run(runs, cursor, cell.kind, cell.source, lba)
        cursor += BLOCK_BYTES

    valid_bytes = cursor
    output_blocks = (valid_bytes + block_size - 1) // block_size
    image_bytes = output_blocks * block_size
    padding_bytes = image_bytes - valid_bytes
    if padding_bytes:
        image.extend(b'\x00' * padding_bytes)
        runs.append({'offset': valid_bytes, 'length': padding_bytes, 'kind': 'pad',
                     'source': None})

    chain = [header['id'] for header, _marks in view.sources]
    envelope = {
        'format': artifact.FORMAT,
        'version': artifact.VERSION,
        'source': {'block_bytes': artifact.SOURCE_BLOCK_BYTES, 'blocks': view.blocks,
                   'tip': chain[0], 'chain': chain},
        'selection': {'start_lba': start, 'length_blocks': length_blocks,
                      'start_byte': start * BLOCK_BYTES, 'valid_bytes': valid_bytes},
        'target': {'block_bytes': block_size, 'blocks': output_blocks},
        'valid_length': valid_bytes,
        'image_bytes': image_bytes,
        'padding_bytes': padding_bytes,
        'image': bytes(image).hex(),
        'map': runs,
    }
    return artifact.seal(envelope)
