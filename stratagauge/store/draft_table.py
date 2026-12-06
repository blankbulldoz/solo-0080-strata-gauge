from uuid import uuid4

from ..model.errors import missing
from .mark_table import Marks


class Drafts:
    def __init__(self, conn):
        self.conn = conn
        self.marks = Marks(conn, 'draft_mark')

    def get(self, key):
        row = self.conn.execute('SELECT * FROM draft WHERE id=?', (key,)).fetchone()
        if row is None:
            raise missing('工作层')
        return dict(row)

    def create(self, label, blocks, parent):
        key = uuid4().hex
        self.conn.execute('INSERT INTO draft (id,label,blocks,parent) VALUES (?,?,?,?)',
                          (key, label, blocks, parent))
        return self.get(key)

    def bump(self, key):
        self.conn.execute('UPDATE draft SET revision=revision+1 WHERE id=?', (key,))
        return self.get(key)

    def finish(self, key, state, sealed=None):
        self.conn.execute('UPDATE draft SET state=?,sealed=?,revision=revision+1 WHERE id=?',
                          (state, sealed, key))
        self.marks.clear(key)
        return self.get(key)

    def inventory(self):
        return [dict(row) for row in self.conn.execute('SELECT * FROM draft ORDER BY rowid DESC')]
