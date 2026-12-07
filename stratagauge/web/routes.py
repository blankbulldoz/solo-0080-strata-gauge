import re
from urllib.parse import parse_qs

from ..model.errors import missing
from ..store.layer_table import Layers
from ..transfer.layout import build_bundle, bundle_summary, check_bundle, plan_layout, receive_bundle
from ..transfer.packet import export_chain, summary, verify
from ..transfer.receive import receive
from . import volumes

_LAYER = r'[0-9a-f]{64}'
_DRAFT = r'[0-9a-f]{32}'


def route_request(database, method, path, query, body):
    if method == 'POST' and path in ('/api/packets/verify', '/api/packets/receive'):
        if path.endswith('/verify'):
            return 200, summary(*verify(body)), {}
        return 200, receive(database, body), {}
    if method == 'POST' and path in ('/api/layout/verify', '/api/layout/receive'):
        if path.endswith('/verify'):
            return 200, bundle_summary(*check_bundle(body)), {}
        return 200, receive_bundle(database, body), {}
    if method == 'POST' and path in ('/api/layout/plan', '/api/layout/bundle'):
        with database.transaction() as conn:
            if path.endswith('/plan'):
                return 200, plan_layout(Layers(conn), body), {}
            return 200, build_bundle(Layers(conn), body), {}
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
        match = re.fullmatch(fr'/api/layers/({_LAYER})/packet', path)
        if match and method == 'GET':
            packet = export_chain(Layers(conn), match[1])
            return 200, packet, {'Content-Disposition': f'attachment; filename="layer-{match[1][:12]}.json"'}
        match = re.fullmatch(fr'/api/(drafts|layers)/({_LAYER}|{_DRAFT})/(map|read|trace)', path)
        if match and method == 'GET' and len(match[2]) == (32 if match[1] == 'drafts' else 64):
            collection, key, action = match.groups()
            return 200, volumes.observation(conn, collection[:-1], key, action,
                                            volumes.query_fields(parse_qs(query, keep_blank_values=True))), {}
    raise missing('接口')
