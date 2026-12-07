from contextlib import contextmanager
import functools
from pathlib import Path
import sqlite3

from .querylog import QueryLog
from .schema import DDL


class ObservedConnection(sqlite3.Connection):
    """携带卷仓查询记录器的连接；记录器只被覆盖表读取处使用。"""

    def __init__(self, *args, query_log=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.query_log = query_log


class Database:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.query_log = QueryLog()
        with self.connect() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.executescript(DDL)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(
            self.path,
            isolation_level=None,
            factory=functools.partial(ObservedConnection, query_log=self.query_log),
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('PRAGMA foreign_keys=ON')
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self, write=False):
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
