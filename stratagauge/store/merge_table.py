import json
from uuid import uuid4

from ..model.errors import missing


class Merges:
    def __init__(self, conn):
        self.conn = conn

    def create(self, label, blocks, base, left_tip, right_tip, left_branch, right_branch, decisions):
        key = uuid4().hex
        self.conn.execute(
            'INSERT INTO merge_session (id,label,blocks,base,left_tip,right_tip,left_branch,right_branch)'
            ' VALUES (?,?,?,?,?,?,?,?)',
            (key, label, blocks, base, left_tip, right_tip,
             json.dumps(left_branch), json.dumps(right_branch)))
        for lba, item in sorted(decisions.items()):
            self.conn.execute(
                'INSERT INTO merge_decision'
                ' (session,lba,touched_left,touched_right,conflict,decided_side,kind,source)'
                ' VALUES (?,?,?,?,?,?,?,?)',
                (key, lba, int(item['touched_left']), int(item['touched_right']),
                 int(item['conflict']), item.get('decided_side'), item.get('kind'), item.get('source')))
        return key

    def get(self, key):
        row = self.conn.execute('SELECT * FROM merge_session WHERE id=?', (key,)).fetchone()
        if row is None:
            raise missing('合并会话')
        session = dict(row)
        session['left_branch'] = json.loads(session['left_branch'])
        session['right_branch'] = json.loads(session['right_branch'])
        return session

    def decisions(self, key):
        rows = self.conn.execute(
            'SELECT * FROM merge_decision WHERE session=? ORDER BY lba', (key,))
        return {r['lba']: dict(r) for r in rows}

    def pending(self, key):
        return [r['lba'] for r in self.conn.execute(
            'SELECT lba FROM merge_decision WHERE session=? AND conflict=1 AND decided_side IS NULL ORDER BY lba',
            (key,))]

    def resolve(self, key, lba, side):
        self.conn.execute(
            'UPDATE merge_decision SET decided_side=? WHERE session=? AND lba=?',
            (side, key, lba))
        self.conn.execute('UPDATE merge_session SET revision=revision+1 WHERE id=?', (key,))

    def mark_published(self, key, sealed):
        self.conn.execute(
            "UPDATE merge_session SET state='published', sealed=?, revision=revision+1 WHERE id=?",
            (sealed, key))

    def inventory(self):
        rows = self.conn.execute(
            'SELECT id,label,blocks,base,left_tip,right_tip,revision,state,sealed'
            ' FROM merge_session ORDER BY rowid DESC')
        return [dict(row) for row in rows]
