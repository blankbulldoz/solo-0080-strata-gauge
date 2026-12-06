from ..model.errors import GaugeError
from ..model.geometry import interval
from ..model.marks import parse_mark
from .lifecycle import check_editable


def edit(drafts, key, body):
    row = drafts.get(key)
    check_editable(row, body)
    ops = body.get('ops')
    if not isinstance(ops, list) or not 1 <= len(ops) <= 256:
        raise GaugeError('每笔编辑须包含 1 至 256 项操作。')
    for op in ops:
        if not isinstance(op, dict):
            raise GaugeError('操作须为对象。')
        kind = op.get('kind')
        if kind == 'data':
            addr = interval(op.get('lba'), 1, row['blocks']).start
            drafts.marks.upsert(key, addr, parse_mark(op))
        elif kind in ('zero', 'inherit') and set(op) == {'kind', 'start', 'count'}:
            addresses = interval(op['start'], op['count'], row['blocks'])
            if not addresses:
                raise GaugeError('编辑范围至少须含一块。')
            for addr in addresses:
                if kind == 'inherit':
                    drafts.marks.delete(key, addr)
                else:
                    drafts.marks.upsert(key, addr, parse_mark({'kind': 'zero', 'lba': addr}))
        else:
            raise GaugeError('未知编辑操作或字段。')
    return drafts.bump(key)
