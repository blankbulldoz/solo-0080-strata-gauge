"""轻量包省略边界的接收侧证明。

轻量包只携带后缀，接收仓必须自行证明：
1. 声明的边界层在本仓存在，且仓内内容的规范摘要与边界身份一致；
2. 从边界沿父边到根的整段祖先逐层存在、摘要可读、几何一致。

任一环缺失或失真都抛出 ancestry_gap，并在 details.gap 中指出首个缺口。
"""
from dataclasses import dataclass

from ..model.errors import GaugeError
from ..model.geometry import MAX_LAYERS
from ..model.layers import layer_id
from .packet import layer_payload


@dataclass(frozen=True)
class BoundaryProof:
    base: str
    prefix: list          # 基底 → 边界的 Layer 列表（含边界本身）

    @property
    def chain(self):
        return [layer.key for layer in self.prefix]

    def report(self):
        payload = {'marks': 0, 'data_blocks': 0, 'block_bytes': 0}
        for layer in self.prefix:
            part = layer_payload(layer)
            payload['marks'] += part['marks']
            payload['data_blocks'] += part['data_blocks']
            payload['block_bytes'] += part['block_bytes']
        return {'id': self.base, 'prefix_layers': len(self.prefix),
                'chain': self.chain, 'prefix_marks': payload['marks'],
                'prefix_data_blocks': payload['data_blocks'],
                'prefix_block_bytes': payload['block_bytes']}


def _gap_error(boundary, missing, readable_newest):
    readable = len(readable_newest)
    details = {'gap': {
        'boundary': boundary,
        'missing': [missing],
        'readable_layers': readable,
        'recovery': 'format-1-full-packet',
    }}
    if missing == boundary:
        message = (f'轻量包声明的省略边界 {boundary[:12]}… 不在本仓，'
                   f'缺少整段祖先前缀（首个缺口为边界本身）。'
                   f'请改用格式 1 完整层链包接收以恢复。')
    else:
        message = (f'轻量包的省略边界 {boundary[:12]}… 只有部分祖先可读：'
                   f'已沿父边读到 {readable} 层，缺口层 {missing[:12]}… 不在本仓。'
                   f'请改用格式 1 完整层链包接收以补齐祖先。')
    return GaugeError(message, 'ancestry_gap', 400, details=details)


def prove_boundary(layers, base, blocks=None):
    """核验边界身份与整段祖先可读性，返回 BoundaryProof；失败抛 ancestry_gap。"""
    base = layer_id(base)
    newest_first = []
    prefix_layers_newest = []
    current = base
    seen = set()
    while current is not None:
        if current in seen or len(newest_first) >= MAX_LAYERS:
            raise GaugeError('省略边界的祖先链循环或超过支持的深度。', 'invalid_chain')
        seen.add(current)
        try:
            layer = layers.load(current)
        except GaugeError as exc:
            if exc.code == 'not_found':
                raise _gap_error(base, current, newest_first) from exc
            raise
        if layer.key != current:
            raise GaugeError(
                f'仓内边界层 {current[:12]} 的内容摘要与其身份不符，祖先段不可信。',
                'digest_mismatch')
        if blocks is not None and layer.blocks != blocks:
            raise GaugeError('省略边界几何与轻量包后缀的卷几何不一致。', 'geometry_mismatch')
        newest_first.append({'id': current, 'blocks': layer.blocks, 'parent': layer.parent})
        prefix_layers_newest.append(layer)
        current = layer.parent
    return BoundaryProof(base=base, prefix=list(reversed(prefix_layers_newest)))
