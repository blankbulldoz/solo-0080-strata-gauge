from ..model.marks import Mark


class Marks:
    def __init__(self, conn, table):
        self.conn = conn
        self.table = table

    def select(self, key, start=0, stop=2**31):
        sql = f'SELECT lba, kind, data FROM {self.table} WHERE owner=? AND lba>=? AND lba<?'
        return {r['lba']: Mark(r['kind'], r['data']) for r in self.conn.execute(sql, (key, start, stop))}

    def upsert(self, key, lba, mark):
        sql = f'INSERT OR REPLACE INTO {self.table} (owner,lba,kind,data) VALUES (?,?,?,?)'
        self.conn.execute(sql, (key, lba, mark.kind, mark.data))

    def delete(self, key, lba):
        self.conn.execute(f'DELETE FROM {self.table} WHERE owner=? AND lba=?', (key, lba))

    def clear(self, key):
        self.conn.execute(f'DELETE FROM {self.table} WHERE owner=?', (key,))
