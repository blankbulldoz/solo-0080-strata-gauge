"""共享的覆盖与来源判断。

区间读（``view.inspect.read``）、整卷来源图（``view.inspect.volume_map``）、
单块追查（``view.trace.trace``）以及对照、扁平化都经过本模块的同一套规则，
不再各自解释父层覆盖：

1. ``view.sources`` 已在打开视图时按从顶到底的顺序绑定（工作层在前，
   其后是封存父链），本模块不重新走链、不改变顺序。
2. 每个源只对本次读窗 ``[start, stop)`` 发起一次窗口覆盖读取
   （``Marks.select``）。整卷图给 ``[0, blocks)``，区间读给
   ``[start, start+count)``，单点追查给 ``[lba, lba+1)``。
3. 地址在某个源上首次出现条目即决胜：
   - ``data``：按保存的负载读取；全零字节的数据块仍是 ``data``，计入数据负载；
   - ``zero``：显式清零，读值为 512 个零字节并遮挡全部父层；
   - 该源没有条目：这一层对该地址是 ``inherit``，继续向父层查找。
4. 穿透所有源仍无条目：``hole``，读零、来源为 ``None``。
5. 连续区间压缩（``view.runs``）只合并来源与类型描述完全相同的相邻地址。

``resolve`` 面向区间读与对照、扁平化返回命中单元；``resolve_runs`` 在一次
扫描上同时给出计量单元和整卷/区间的连续来源段；``trace_block``（经
``view.trace`` 暴露）为单块追查收集按层继承步骤与首次命中。三者是同一
扫描的不同投影，清零与继承的判断只存在于 ``scan`` / ``Cell`` / ``Step``
这一处。
"""
from dataclasses import dataclass

from ..model.geometry import interval
from ..model.marks import ZERO_DATA
from .runs import runs


@dataclass(frozen=True)
class Cell:
    """一个地址的决胜单元；``mark is None`` 表示穿透层链后的未分配地址。"""

    source: str | None
    mark: object = None

    @property
    def kind(self):
        return self.mark.kind if self.mark is not None else 'hole'

    @property
    def data(self):
        return self.mark.read if self.mark is not None else ZERO_DATA

    def descriptor(self):
        return {'source': self.source, 'kind': self.kind}


@dataclass(frozen=True)
class Step:
    """单块追查中某一层对该地址的判断记录。"""

    source: str
    kind: str  # 'data' | 'zero' | 'inherit'

    def descriptor(self):
        return {'source': self.source, 'kind': self.kind}


def step_for(source, mark):
    """单层判断规则：有条目取覆盖类型（清零也是命中），无条目即继承。"""
    return Step(source, mark.kind if mark is not None else 'inherit')


def scan(view, start, stop, *, trail=False):
    """按绑定的源顺序解析半开窗口 ``[start, stop)``。

    返回 ``(cells, trails)``：

    - ``cells`` 为 ``{lba: Cell}``，只含在某层首次命中的地址；未命中地址
      缺席，调用方用 ``Cell(None)`` 补齐为 hole。
    - ``trail=True`` 时额外返回 ``{lba: [Step, ...]}``，按从顶到底顺序记录
      每个仍未决胜的地址穿过的每一层；末步就是首次命中层，全部继承则表示
      穿透到底。

    窗口内所有地址都已决胜时提前停止读取更深的源；存在未分配地址时必须
    穿透全部源，这与语义一致。空窗口（如卷末 count=0 的空读）不发起任何
    覆盖查询。
    """
    if start >= stop:
        return {}, {lba: [] for lba in range(start, stop)} if trail else None
    pending = set(range(start, stop))
    cells: dict[int, Cell] = {}
    trails: dict[int, list[Step]] = {lba: [] for lba in range(start, stop)} if trail else None

    for source, marks in view.mark_sets(start, stop):
        if trails is not None:
            for lba in pending:
                trails[lba].append(step_for(source, marks.get(lba)))
        for lba, mark in marks.items():
            if lba in pending:
                cells[lba] = Cell(source, mark)
                pending.remove(lba)
        if not pending:
            break

    return cells, trails


def resolve(view, addresses):
    """区间消费者入口：解析任意带 ``start``/``stop`` 的地址序列。

    保持既有契约：返回 ``{lba: Cell}``，未分配地址不在字典中。
    """
    cells, _ = scan(view, addresses.start, addresses.stop)
    return cells


def resolve_runs(view, start, stop):
    """范围消费者入口：一次扫描同时给出决胜单元与连续区间。

    返回 ``(cells, segments)``：``cells`` 为 ``{lba: Cell}``（未命中地址
    缺席），``segments`` 是 :func:`view.runs.runs` 形态的压缩区间，每个
    区间含 ``start``/``count``/``source``/``kind``。整卷来源图传
    ``start=0, stop=view.blocks`` 即可得到整卷连续区间；区间读仍可只取
    ``cells`` 来组装逐块字节行。
    """
    cells, _ = scan(view, start, stop)
    segments = list(runs(
        (lba, cells.get(lba, Cell(None)).descriptor()) for lba in range(start, stop)))
    return cells, segments


def trace_block(view, lba):
    """单块追查入口：用共享扫描产出按层步骤与首次命中结论。"""
    addr = interval(lba, 1, view.blocks)
    cells, trails = scan(view, addr.start, addr.stop, trail=True)
    steps = [step.descriptor() for step in trails[lba]]
    cell = cells.get(lba)
    if cell is not None:
        return {'lba': lba, 'steps': steps, 'winner': cell.source, 'kind': cell.kind}
    return {'lba': lba, 'steps': steps, 'winner': None, 'kind': 'hole'}
