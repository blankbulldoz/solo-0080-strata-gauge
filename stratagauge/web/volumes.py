from ..model.errors import GaugeError
from ..model.layers import layer_id
from ..store.draft_table import Drafts
from ..store.layer_table import Layers
from ..view import compare, flatten, inspect, locate, trace
from ..volume import edit, lifecycle
from ..volume.working_view import open_view


def inventory(conn):
    return {'drafts': Drafts(conn).inventory(), 'layers': Layers(conn).inventory()}


def create(conn, body):
    return lifecycle.new_draft(Drafts(conn), Layers(conn), body)


def draft_action(conn, key, name, body):
    drafts = Drafts(conn)
    if name == 'edit':
        return edit.edit(drafts, key, body)
    if name == 'seal':
        return lifecycle.seal(drafts, Layers(conn), key, body)
    return lifecycle.abandon(drafts, key, body)


def observation(conn, kind, key, action, fields):
    view = open_view(Drafts(conn), Layers(conn), kind, key)
    if action == 'map':
        return inspect.volume_map(view)
    if action == 'read':
        return inspect.read(view, fields.get('start'), fields.get('count'))
    return trace.trace(view, fields.get('lba'))


def location(conn, key, parsed):
    view = open_view(Drafts(conn), Layers(conn), 'layer', key)
    return locate.locate(view, *_locate_fields(parsed))


def _locate_fields(parsed):
    try:
        if any(len(values) != 1 for values in parsed.values()):
            raise ValueError
        fields = {key: values[0] for key, values in parsed.items()}
        return int(fields['start']), int(fields['count']), fields['pattern']
    except (KeyError, ValueError) as exc:
        raise GaugeError('定位请求须各含一个起始字节、字节数与签名参数。') from exc


def comparison(conn, body):
    drafts, layers = Drafts(conn), Layers(conn)
    left = open_view(drafts, layers, 'layer', layer_id(body.get('left')))
    right = open_view(drafts, layers, 'layer', layer_id(body.get('right')))
    return compare.compare(left, right, body.get('start', 0), body.get('count', left.blocks))


def independent(conn, key):
    layers = Layers(conn)
    view = open_view(Drafts(conn), layers, 'layer', key)
    return flatten.flatten(view, layers)


def query_fields(parsed):
    try:
        if any(len(v) != 1 for v in parsed.values()):
            raise ValueError
        return {k: int(v[0]) for k, v in parsed.items()}
    except ValueError as exc:
        raise GaugeError('查询地址须为单个整数。') from exc
