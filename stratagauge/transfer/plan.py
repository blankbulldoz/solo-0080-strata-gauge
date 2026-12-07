"""发送侧轻量交接规划：依据接收仓声明的省略边界生成格式 2 后缀包与节省计量。"""
from ..model.errors import GaugeError
from ..model.layers import layer_id
from ..store.layer_table import Layers
from .packet import export_suffix


def plan_export(database, body):
    if not isinstance(body, dict):
        raise GaugeError('请求须为 JSON 对象。')
    tip = layer_id(body.get('tip'))
    base = layer_id(body.get('base'))
    with database.transaction(write=False) as conn:
        packet, savings = export_suffix(Layers(conn), tip, base)
    return {'packet': packet, 'savings': savings}
