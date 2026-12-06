from dataclasses import dataclass
import re

from .errors import GaugeError
from .geometry import BLOCK_BYTES

ZERO_DATA = bytes(BLOCK_BYTES)
_BLOCK_HEX = re.compile(r'[0-9a-fA-F]{%s}' % (2 * BLOCK_BYTES))


@dataclass(frozen=True)
class Mark:
    kind: str
    data: bytes | None = None

    @property
    def read(self):
        return self.data if self.kind == 'data' else ZERO_DATA

    def body(self, lba):
        item = {'lba': lba, 'kind': self.kind}
        if self.data is not None:
            item['hex'] = self.data.hex()
        return item


def parse_mark(item):
    kind = item.get('kind')
    value = item.get('hex')
    if kind == 'zero' and set(item) == {'kind', 'lba'}:
        return Mark('zero')
    if kind == 'data' and set(item) == {'kind', 'lba', 'hex'} and isinstance(value, str) and _BLOCK_HEX.fullmatch(value):
        return Mark('data', bytes.fromhex(value))
    raise GaugeError('覆盖项须为显式清零，或携带完整 512 字节十六进制内容的数据块。')
