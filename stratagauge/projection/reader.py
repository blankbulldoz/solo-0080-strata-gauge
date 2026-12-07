"""只凭投影产物文件复读目标块，不依赖卷仓、数据库或 HTTP 服务。

典型用法::

    from stratagauge.projection.reader import load_projection, block_report
    artifact = load_projection('north-segment-4096.json')
    last = block_report(artifact, -1)

命令行见 ``stratagauge.projection.cli``（``python3 -m stratagauge project …``）。
"""
from ..model.errors import GaugeError
from . import artifact


def load_projection(path):
    """读取并核验产物文件，返回已验签的信封字典。"""
    return artifact.load_file(path)


def _clip_runs(envelope, block_start, block_end):
    """把地图运行裁剪到单个输出块，给出块相对偏移的子区间。"""
    pieces = []
    for run in envelope['map']:
        lo = max(run['offset'], block_start)
        hi = min(run['offset'] + run['length'], block_end)
        if hi <= lo:
            continue
        piece = {'offset': lo - block_start, 'length': hi - lo, 'kind': run['kind']}
        if run['kind'] in ('data', 'zero', 'hole'):
            if run['kind'] != 'hole':
                piece['source'] = run['source']
            unit = artifact.SOURCE_BLOCK_BYTES
            first_lba = run['source_start_lba'] + (lo - run['offset']) // unit
            count = (hi - lo) // unit
            piece['source_start_lba'] = first_lba
            piece['source_count'] = count
        pieces.append(piece)
    return pieces


def zero_origin(image, pieces):
    """按来源种类统计零字节。

    返回四类零来源的字节数，外加实际数据区间中的全零负载字节数
    （存放的全零数据，不能与显式清零/空洞/补零混为一谈）。
    """
    audit = {'stored_zero_data': 0, 'explicit_zero': 0, 'hole': 0, 'padding': 0,
             'data_nonzero': 0}
    for piece in pieces:
        start = piece['offset']
        # pieces 的偏移是块相对的；调用方传入块切片时由 block_report 处理。
        chunk = image[start:start + piece['length']]
        kind = piece['kind']
        if kind == 'data':
            if all(byte == 0 for byte in chunk):
                audit['stored_zero_data'] += piece['length']
            else:
                audit['data_nonzero'] += piece['length']
        elif kind == 'zero':
            audit['explicit_zero'] += piece['length']
        elif kind == 'hole':
            audit['hole'] += piece['length']
        elif kind == 'pad':
            audit['padding'] += piece['length']
    return audit


def block_report(envelope, index=-1, include_hex=True):
    """复读一个输出目标块。

    ``index`` 为从所选起点重新编号的输出块号，支持负数（``-1`` 为最后一块）。
    报告给出块完整字节、块内有效/补零长度、裁剪后的子区间与零来源核对。
    """
    target = envelope['target']
    block_bytes = target['block_bytes']
    block_count = target['blocks']
    if type(index) is not int:
        raise GaugeError('块号须为整数。')
    if index < 0:
        index += block_count
    if not 0 <= index < block_count:
        raise GaugeError(f'输出块号须在 0 至 {block_count - 1} 之间。')

    image = bytes.fromhex(envelope['image'])
    block_start = index * block_bytes
    block_end = block_start + block_bytes
    block = image[block_start:block_end]
    pieces = _clip_runs(envelope, block_start, block_end)

    valid_length = envelope['valid_length']
    valid_in_block = max(0, min(valid_length, block_end) - block_start)
    padding_in_block = block_bytes - valid_in_block
    # zero_origin 需要块内绝对切片；把 pieces 偏移还原到镜像坐标后统计。
    absolute_pieces = [dict(piece, offset=block_start + piece['offset']) for piece in pieces]
    audit = zero_origin(image, absolute_pieces)
    # 上面的审计按镜像绝对偏移切片；再把 pieces 偏移恢复为块相对供展示。
    report = {
        'block': index,
        'block_bytes': block_bytes,
        'block_range': [block_start, block_end],
        'valid_length': valid_length,
        'valid_bytes_in_block': valid_in_block,
        'padding_bytes_in_block': padding_in_block,
        'all_zero': all(byte == 0 for byte in block),
        'zero_origin': {key: audit[key] for key in
                        ('stored_zero_data', 'explicit_zero', 'hole', 'padding')},
        'data_nonzero_bytes': audit['data_nonzero'],
        'intervals': pieces,
    }
    if include_hex:
        report['hex'] = block.hex()
    return report


def summary(envelope):
    """产物级核对摘要：几何、有效长度、补零与全部子区间来源计量。"""
    image = bytes.fromhex(envelope['image'])
    pieces = [{'offset': run['offset'], 'length': run['length'], 'kind': run['kind']}
              for run in envelope['map']]
    audit = zero_origin(image, pieces)
    return {
        'ok': True,
        'format': envelope['format'],
        'version': envelope['version'],
        'digest': envelope['digest'],
        'digest_ok': True,
        'source': envelope['source'],
        'selection': envelope['selection'],
        'target': envelope['target'],
        'valid_length': envelope['valid_length'],
        'image_bytes': envelope['image_bytes'],
        'padding_bytes': envelope['padding_bytes'],
        'runs': len(envelope['map']),
        'byte_origins': {
            'data': audit['stored_zero_data'] + audit['data_nonzero'],
            'data_all_zero': audit['stored_zero_data'],
            'explicit_zero': audit['explicit_zero'],
            'hole': audit['hole'],
            'padding': audit['padding'],
        },
    }
