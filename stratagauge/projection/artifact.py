"""段投影产物格式：自包含、可离线核验的目标块卷。

产物是一个 JSON 信封（格式名 ``stratagauge-segment``，版本 1）：

- ``image`` 是按目标块长拼接的完整镜像十六进制，输出块从所选起点重新编号；
- ``map`` 是覆盖 ``image`` 的相邻子区间（运行），逐段标注来源种类：
  ``data``（原数据块，含存放全零字节的数据）、``zero``（显式清零）、
  ``hole``（沿层链无条目、未分配）、``pad``（投影在末尾补的零）；
- ``digest`` 是除摘要外整个规范 JSON 的 SHA-256，接收方离线即可核验。

所有坐标均以输出镜像字节为基准；选择起点对应输出偏移 0。源卷固定 512
字节块，因此每个有效子区间与 512 字节源块网格对齐，目标块长是 512 的
整数倍，切块不会把一个源块的覆盖信息劈开。
"""
import json
import re
from pathlib import Path

from ..model.errors import GaugeError
from ..model.layers import canonical, digest, layer_id

FORMAT = 'stratagauge-segment'
VERSION = 1
SOURCE_BLOCK_BYTES = 512
TARGET_BLOCK_SIZES = (1024, 4096)
KINDS = ('data', 'zero', 'hole', 'pad')
#: 这些种类的区间在镜像中按构造必须是全零字节；data 例外（可能恰好全零，
#: 但它是实际存放的数据，必须凭 kind=data 与显式清零/空洞/补零区分）。
ZERO_KINDS = ('zero', 'hole', 'pad')

_DIGEST = re.compile(r'[0-9a-f]{64}')
_HEX = re.compile(r'[0-9a-f]*')

_TOP_KEYS = {'format', 'version', 'digest', 'source', 'selection', 'target',
             'valid_length', 'image_bytes', 'padding_bytes', 'image', 'map'}
_SOURCE_KEYS = {'block_bytes', 'blocks', 'tip', 'chain'}
_SELECTION_KEYS = {'start_lba', 'length_blocks', 'start_byte', 'valid_bytes'}
_TARGET_KEYS = {'block_bytes', 'blocks'}
_RUN_KEYS = {'offset', 'length', 'kind', 'source'}
_RUN_SOURCE_KEYS = _RUN_KEYS | {'source_start_lba', 'source_count'}


def digest_of(envelope):
    """计算不含 ``digest`` 字段的信封规范摘要。"""
    body = {key: value for key, value in envelope.items() if key != 'digest'}
    return digest(body)


def seal(envelope):
    envelope = dict(envelope)
    envelope['digest'] = digest_of(envelope)
    return envelope


def _expect_int(value, label, low=None, high=None):
    if type(value) is not int:
        raise GaugeError(f'{label}须为整数。')
    if low is not None and value < low:
        raise GaugeError(f'{label}不能小于 {low}。')
    if high is not None and value > high:
        raise GaugeError(f'{label}不能大于 {high}。')
    return value


def parse_artifact(body):
    """严格解析并核验投影产物；失败抛 :class:`GaugeError`。

    返回带可信字段的信封字典。核验包括信封摘要、几何自洽、区间无重叠无缺口
    地覆盖镜像、来源标识属于源层链，以及零类区间的字节确实为零。
    """
    if not isinstance(body, dict) or set(body) != _TOP_KEYS:
        raise GaugeError('无法识别的段投影产物：字段不完整或含未知字段。')
    if body['format'] != FORMAT:
        raise GaugeError('段投影格式标识不匹配。')
    _expect_int(body['version'], '产物版本', VERSION, VERSION)
    key = body['digest']
    if not isinstance(key, str) or not _DIGEST.fullmatch(key):
        raise GaugeError('投影摘要须为 64 位小写十六进制。', 'digest_mismatch')
    if digest_of(body) != key:
        raise GaugeError('段投影摘要不匹配，产物可能已损坏或被改动。', 'digest_mismatch')

    source = body['source']
    selection = body['selection']
    target = body['target']
    if not isinstance(source, dict) or set(source) != _SOURCE_KEYS:
        raise GaugeError('投影来源描述字段不完整。')
    if not isinstance(selection, dict) or set(selection) != _SELECTION_KEYS:
        raise GaugeError('投影选择区间字段不完整。')
    if not isinstance(target, dict) or set(target) != _TARGET_KEYS:
        raise GaugeError('投影目标几何字段不完整。')

    if source['block_bytes'] != SOURCE_BLOCK_BYTES:
        raise GaugeError('投影源块长必须为 512 字节。')
    source_blocks = _expect_int(source['blocks'], '源卷块数', 1, 4096)
    tip = layer_id(source['tip'])
    chain = source['chain']
    if not isinstance(chain, list) or not chain or any(
            not isinstance(item, str) or not _DIGEST.fullmatch(item) for item in chain):
        raise GaugeError('投影来源层链标识不完整。')
    if chain[0] != tip or len(set(chain)) != len(chain):
        raise GaugeError('投影来源层链顺序或标识不一致。')
    chain_set = set(chain)

    start_lba = _expect_int(selection['start_lba'], '起始逻辑块', 0, source_blocks - 1)
    length_blocks = _expect_int(selection['length_blocks'], '保留长度（源块数）', 1,
                               source_blocks - start_lba)
    start_byte = _expect_int(selection['start_byte'], '起始字节')
    valid_bytes = _expect_int(selection['valid_bytes'], '原有效长度')
    if start_byte != start_lba * SOURCE_BLOCK_BYTES:
        raise GaugeError('起始字节与起始逻辑块不一致。')
    if valid_bytes != length_blocks * SOURCE_BLOCK_BYTES:
        raise GaugeError('原有效长度与保留源块数不一致。')

    block_bytes = _expect_int(target['block_bytes'], '目标块长')
    if block_bytes not in TARGET_BLOCK_SIZES:
        raise GaugeError('目标块长仅支持 1024 或 4096 字节。')
    out_blocks = _expect_int(target['blocks'], '输出块数', 1,
                             (valid_bytes + block_bytes - 1) // block_bytes)
    expected_blocks = (valid_bytes + block_bytes - 1) // block_bytes
    if out_blocks != expected_blocks:
        raise GaugeError('输出块数与有效长度、目标块长不一致。')

    valid_length = _expect_int(body['valid_length'], '记录的原有效长度', 1)
    image_bytes = _expect_int(body['image_bytes'], '镜像字节数')
    padding_bytes = _expect_int(body['padding_bytes'], '补零字节数', 0, block_bytes - 1)
    if valid_length != valid_bytes:
        raise GaugeError('记录的原有效长度与选择区间不一致。')
    if image_bytes != out_blocks * block_bytes:
        raise GaugeError('镜像字节数与输出几何不一致。')
    if padding_bytes != image_bytes - valid_bytes:
        raise GaugeError('补零字节数与有效长度、镜像长度不一致。')

    image_hex = body['image']
    if not isinstance(image_hex, str) or not _HEX.fullmatch(image_hex) or len(image_hex) % 2:
        raise GaugeError('镜像须为小写十六进制字节串。')
    if len(image_hex) != image_bytes * 2:
        raise GaugeError('镜像十六进制长度与镜像字节数不一致。')
    image = bytes.fromhex(image_hex)

    runs = body['map']
    if not isinstance(runs, list) or not runs:
        raise GaugeError('投影子区间地图不能为空。')
    cursor = 0
    for run in runs:
        if not isinstance(run, dict):
            raise GaugeError('子区间须为对象。')
        has_source_span = {'source_start_lba', 'source_count'} <= set(run)
        if set(run) != (_RUN_SOURCE_KEYS if has_source_span else _RUN_KEYS):
            raise GaugeError('子区间字段不完整或含未知字段。')
        offset = _expect_int(run['offset'], '子区间偏移', 0, image_bytes - 1)
        length = _expect_int(run['length'], '子区间长度', 1, image_bytes - offset)
        kind = run['kind']
        if kind not in KINDS:
            raise GaugeError(f'子区间种类无法识别：{kind!r}。')
        if offset != cursor:
            raise GaugeError('子区间地图须从偏移 0 起首尾相接、不得重叠或留洞。')
        source = run['source']
        if kind == 'pad':
            if source is not None or has_source_span:
                raise GaugeError('补零区间不得携带原层来源或源块坐标。')
            if offset != valid_length or length != padding_bytes:
                raise GaugeError('补零区间必须恰好位于有效长度之后。')
        else:
            # data/zero 必有命中层；hole 没有仓内来源，但仍记录它对应的
            # 原卷逻辑块范围，便于把空洞对回北线地址。
            if kind in ('data', 'zero'):
                if not isinstance(source, str) or not _DIGEST.fullmatch(source):
                    raise GaugeError(f'{kind} 子区间须携带 64 位来源层标识。')
                if source not in chain_set:
                    raise GaugeError('子区间来源层不在投影携带的层链中。')
            elif source is not None:
                raise GaugeError('空洞区间没有仓内来源。')
            if not has_source_span:
                raise GaugeError(f'{kind} 子区间须记录原卷逻辑块范围。')
            start_lba_run = _expect_int(run['source_start_lba'], '来源起始块', 0, source_blocks - 1)
            count = _expect_int(run['source_count'], '来源块数', 1, source_blocks - start_lba_run)
            if length != count * SOURCE_BLOCK_BYTES:
                raise GaugeError('子区间长度与来源块数不一致。')
            expected_offset = (start_lba_run - start_lba) * SOURCE_BLOCK_BYTES
            if expected_offset != offset:
                raise GaugeError('子区间输出偏移与来源逻辑块坐标不一致。')
        if kind in ZERO_KINDS and any(image[offset + i] != 0 for i in range(length)):
            raise GaugeError(f'{kind} 子区间的镜像字节必须全部为零。')
        cursor += length
    if cursor != image_bytes:
        raise GaugeError('子区间地图未覆盖整个镜像。')
    return body


def load_file(path):
    """从文件读取并核验产物；文件内容即唯一输入，不接触卷仓。"""
    try:
        raw = json.loads(Path(path).read_text(encoding='utf-8'))
    except OSError as exc:
        raise GaugeError(f'无法读取投影产物文件：{exc}') from exc
    except json.JSONDecodeError as exc:
        raise GaugeError(f'投影产物不是合法 JSON：{exc}') from exc
    return parse_artifact(raw)


def canonical_text(body):
    """产物的规范 JSON 文本（与摘要口径一致）。"""
    return canonical(body).decode('utf-8')
