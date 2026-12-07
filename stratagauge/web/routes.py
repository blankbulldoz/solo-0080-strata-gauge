import re
from urllib.parse import parse_qs

from ..model.errors import GaugeError, missing
from ..store.layer_table import Layers
from ..transfer.packet import export_chain, export_suffix
from ..transfer.plan import plan_export
from ..transfer.receive import preview, receive
from . import volumes

_LAYER = r'[0-9a-f]{64}'
_DRAFT = r'[0-9a-f]{32}'


def _base_param(query):
    values = parse_qs(query, keep_blank_values=True).get('base')
    if values is None:
        return None
    if len(values) != 1 or not values[0]:
        raise GaugeError('轻量导出须指定单个接收仓已持有的省略边界 base。', 'bad_base')
    return values[0]


def route_request(database, method, path, query, body):
    if method == 'POST' and path in (
            '/api/packets/verify', '/api/packets/receive', '/api/packets/plan'):
        if path == '/api/packets/verify':
            return 200, preview(database, body), {}
        if path == '/api/packets/plan':
            return 200, plan_export(database, body), {}
        return 200, receive(database, body), {}
    with database.transaction(write=method == 'POST' and path != '/api/compare') as conn:
        if method == 'GET' and path == '/api/inventory':
            return 200, volumes.inventory(conn), {}
        if method == 'POST' and path == '/api/drafts':
            return 201, volumes.create(conn, body), {}
        if method == 'POST' and path == '/api/compare':
            return 200, volumes.comparison(conn, body), {}
        match = re.fullmatch(fr'/api/drafts/({_DRAFT})/(edit|seal|abandon)', path)
        if match and method == 'POST':
            return 200, volumes.draft_action(conn, *match.groups(), body), {}
        match = re.fullmatch(fr'/api/layers/({_LAYER})/flatten', path)
        if match and method == 'POST':
            return 200, volumes.independent(conn, match[1]), {}
        match = re.fullmatch(fr'/api/layers/({_LAYER})/suffix', path)
        if match and method == 'GET':
            base = _base_param(query)
            if base is None:
                raise GaugeError('轻量导出须指定接收仓已有的省略边界 base。', 'bad_base')
            packet, savings = export_suffix(Layers(conn), match[1], base)
            return 200, {'packet': packet, 'savings': savings}, {}
        match = re.fullmatch(fr'/api/layers/({_LAYER})/packet', path)
        if match and method == 'GET':
            key = match[1]
            base = _base_param(query)
            layers = Layers(conn)
            if base is None:
                packet = export_chain(layers, key)
                return 200, packet, {'Content-Disposition': f'attachment; filename="layer-{key[:12]}.json"'}
            # 同一导出入口携带 base 时直接返回格式 2 后缀包，节省计量放在响应头，
            # 便于下载后原样交接；JSON 规划接口 /api/packets/plan 另返回 savings 正文。
            packet, savings = export_suffix(layers, key, base)
            headers = {
                'Content-Disposition': f'attachment; filename="layer-{key[:12]}-suffix.json"',
                'X-Strata-Packet-Version': '2',
                'X-Strata-Base': savings['base'],
                'X-Strata-Omitted-Layers': str(savings['omitted_layers']),
                'X-Strata-Saved-Data-Blocks': str(savings['saved_data_blocks']),
                'X-Strata-Saved-Block-Bytes': str(savings['saved_block_bytes']),
                'X-Strata-Saved-Packet-Bytes': str(savings['saved_packet_bytes']),
            }
            return 200, packet, headers
        match = re.fullmatch(fr'/api/(drafts|layers)/({_LAYER}|{_DRAFT})/(map|read|trace)', path)
        if match and method == 'GET' and len(match[2]) == (32 if match[1] == 'drafts' else 64):
            collection, key, action = match.groups()
            return 200, volumes.observation(conn, collection[:-1], key, action,
                                            volumes.query_fields(parse_qs(query, keep_blank_values=True))), {}
    raise missing('接口')
