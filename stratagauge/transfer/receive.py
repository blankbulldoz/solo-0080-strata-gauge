from .packet import summary, verify
from ..model.errors import conflict
from ..store.layer_table import Layers


def receive(database, body):
    tip, checked = verify(body)
    added = 0
    with database.transaction(write=True) as conn:
        layers = Layers(conn)
        for key, layer in checked.items():
            _, installed = layers.install(layer, key)
            if not installed and layers.load(key) != layer:
                raise conflict(f'仓内层 {key[:12]} 与交接包不一致。')
            added += installed
    return {**summary(tip, checked), 'added': added}
