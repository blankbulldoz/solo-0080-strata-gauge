from dataclasses import dataclass
import hashlib
import json
import re

from .errors import GaugeError

_LAYER_ID = re.compile(r'[0-9a-f]{64}')


def layer_id(value):
    if not isinstance(value, str) or not _LAYER_ID.fullmatch(value):
        raise GaugeError('层标识须为 64 位小写十六进制摘要。')
    return value


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


@dataclass(frozen=True)
class Layer:
    blocks: int
    parent: str | None
    marks: dict

    def body(self):
        return {'blocks': self.blocks, 'parent': self.parent,
                'marks': [mark.body(lba) for lba, mark in sorted(self.marks.items())]}

    @property
    def key(self):
        return digest(self.body())
