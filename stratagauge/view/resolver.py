from dataclasses import dataclass

from ..model.marks import ZERO_DATA


@dataclass(frozen=True)
class Cell:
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


def resolve(view, addresses):
    winners = {}
    if addresses:
        for source, marks in view.mark_sets(addresses.start, addresses.stop):
            for lba, mark in marks.items():
                winners.setdefault(lba, Cell(source, mark))
            if len(winners) == len(addresses):
                break
    return winners
