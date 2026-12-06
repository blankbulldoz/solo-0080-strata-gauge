from ..model.geometry import interval


def trace(view, lba):
    addr = interval(lba, 1, view.blocks)
    steps = []
    for source, marks in view.mark_sets(addr.start, addr.stop):
        mark = marks.get(lba)
        steps.append({'source': source, 'kind': mark.kind if mark is not None else 'inherit'})
        if mark is not None:
            return {'lba': lba, 'steps': steps, 'winner': source, 'kind': mark.kind}
    return {'lba': lba, 'steps': steps, 'winner': None, 'kind': 'hole'}
