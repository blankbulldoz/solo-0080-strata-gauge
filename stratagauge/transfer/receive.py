from ..model.errors import conflict
from ..store.layer_table import Layers
from .boundary import prove_boundary
from .packet import VERSION_FULL, packet_summary, summary, verify_packet


def receive(database, body):
    # 结构与身份核验在写事务之外完成；任何失败都不会触碰仓内数据。
    verified = verify_packet(body)
    with database.transaction(write=True) as conn:
        layers = Layers(conn)
        proof = None
        if verified.version != VERSION_FULL:
            # 先证明省略边界与整段祖先可读，再安装后缀；失败随事务整体回滚。
            proof = prove_boundary(layers, verified.base, verified.blocks)
        added = 0
        for key, layer in verified.checked.items():
            _, installed = layers.install(layer, key)
            if not installed and layers.load(key) != layer:
                raise conflict(f'仓内层 {key[:12]} 与交接包不一致。')
            added += installed
    reply = packet_summary(verified)
    reply['added'] = added
    if proof is not None:
        reply['boundary'] = proof.report()
    return reply


def preview(database, body):
    """仅核验不落盘。格式 1 保持原有摘要形状；格式 2 额外对本仓做边界祖先证明。"""
    verified = verify_packet(body)
    if verified.version == VERSION_FULL:
        return summary(verified.tip, verified.checked)
    with database.transaction(write=False) as conn:
        proof = prove_boundary(Layers(conn), verified.base, verified.blocks)
    reply = packet_summary(verified)
    reply['boundary'] = proof.report()
    return reply
