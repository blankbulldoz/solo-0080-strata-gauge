from ..model.errors import missing
from ..model.layers import Layer
from .mark_table import Marks


class Layers:
    def __init__(self, conn):
        self.conn = conn
        self.marks = Marks(conn, 'layer_mark')

    def header(self, key):
        row = self.conn.execute('SELECT id,blocks,parent FROM layer WHERE id=?', (key,)).fetchone()
        if row is None:
            raise missing('封存层')
        return dict(row)

    def load(self, key):
        header = self.header(key)
        return Layer(header['blocks'], header['parent'], self.marks.select(key))

    def install(self, layer, key=None):
        if key is None:
            key = layer.key
        added = self.conn.execute('INSERT OR IGNORE INTO layer (id,blocks,parent) VALUES (?,?,?)',
                                  (key, layer.blocks, layer.parent)).rowcount == 1
        if added:
            for lba, mark in layer.marks.items():
                self.marks.upsert(key, lba, mark)
        return key, added

    def inventory(self):
        return [dict(row) for row in self.conn.execute('SELECT id,blocks,parent FROM layer ORDER BY rowid DESC')]
