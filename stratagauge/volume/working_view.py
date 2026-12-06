from dataclasses import dataclass

from ..model.errors import conflict
from .ancestry import ancestry


@dataclass(frozen=True)
class WorkingView:
    header: dict
    sources: list

    @property
    def blocks(self):
        return self.header['blocks']

    def mark_sets(self, start, stop):
        for header, marks in self.sources:
            yield header['id'], marks.select(header['id'], start, stop)


def open_view(drafts, layers, kind, key):
    if kind == 'layer':
        chain = ancestry(layers, key)
        return WorkingView(chain[0], [(header, layers.marks) for header in chain])
    row = drafts.get(key)
    if row['state'] == 'abandoned':
        raise conflict('已放弃的工作层没有可读视图。')
    if row['state'] == 'sealed':
        chain = ancestry(layers, row['sealed'])
        return WorkingView(row, [(header, layers.marks) for header in chain])
    chain = ancestry(layers, row['parent'])
    return WorkingView(row, [(row, drafts.marks), *[(header, layers.marks) for header in chain]])
