"""可观察的覆盖窗口查询记录。

查询记录只用于演练与验收时说明取数形状，不参与任何覆盖或来源判断。
每条记录对应一次 ``Marks.select``：某个源（工作层覆盖表或封存层覆盖表）
在半开地址窗口 ``[start, stop)`` 内的一次批量读取，以及实际取回的覆盖条数。
"""
from collections import deque
from dataclasses import dataclass
import threading


@dataclass(frozen=True)
class WindowQuery:
    table: str
    owner: str
    start: int
    stop: int
    returned: int

    def shape(self):
        return (self.table, self.owner, self.start, self.stop, self.returned)


class QueryLog:
    def __init__(self, capacity=4096):
        self._lock = threading.Lock()
        self._records = deque(maxlen=capacity)

    def record(self, query):
        with self._lock:
            self._records.append(query)

    def reset(self):
        with self._lock:
            self._records.clear()

    def snapshot(self):
        with self._lock:
            return list(self._records)
