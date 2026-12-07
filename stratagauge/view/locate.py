from ..model.geometry import BLOCK_BYTES, integer
from ..model.marks import ZERO_DATA
from ..model.signature import compile_scan, parse_pattern
from .resolver import Cell

SCAN_BLOCKS = 16


def _gaps(pending, resolved):
    """Unresolved intervals left after dropping freshly resolved addresses."""
    out = []
    for lo, hi in pending:
        cursor = lo
        for lba in sorted(lba for lba in resolved if lo <= lba < hi):
            if lba > cursor:
                out.append((cursor, lba))
            cursor = lba + 1
        if cursor < hi:
            out.append((cursor, hi))
    return out


def _visible(view, start, stop):
    """Winning marks in [start, stop): every row is fetched once and shadowed rows never leave the database."""
    cells = {}
    pending = [(start, stop)]
    for header, marks in view.sources:
        if not pending:
            break
        found = {}
        for lo, hi in pending:
            found.update(marks.select(header['id'], lo, hi))
        for lba, mark in found.items():
            cells[lba] = Cell(header['id'], mark)
        pending = _gaps(pending, found)
    return cells


def _spans(cells, offset, length):
    spans = []
    cursor = offset
    while cursor < offset + length:
        lba = cursor // BLOCK_BYTES
        end = min((lba + 1) * BLOCK_BYTES, offset + length)
        cell = cells.get(lba, Cell(None))
        spans.append({'offset': cursor, 'count': end - cursor, 'lba': lba, 'source': cell.source,
                      'kind': cell.kind, 'zeros': cell.data == ZERO_DATA})
        cursor = end
    return spans


def locate(view, start, count, pattern):
    tokens = parse_pattern(pattern)
    size = view.blocks * BLOCK_BYTES
    start = integer(start, '起始字节', 0, size)
    count = integer(count, '字节数', 0, size - start)
    length = len(tokens)
    cells, hits, windows, payloads = {}, [], 0, 0
    if count >= length:
        scan = compile_scan(tokens)
        first = start // BLOCK_BYTES
        last = (start + count - 1) // BLOCK_BYTES
        carry = b''
        for wlo in range(first, last + 1, SCAN_BLOCKS):
            whi = min(wlo + SCAN_BLOCKS, last + 1)
            windows += 1
            found = _visible(view, wlo, whi)
            cells.update(found)
            payloads += sum(1 for cell in found.values() if cell.kind == 'data')
            lo = max(start, wlo * BLOCK_BYTES)
            hi = min(start + count, whi * BLOCK_BYTES)
            fresh = b''.join(cells.get(lba, Cell(None)).data for lba in range(wlo, whi))
            fresh = fresh[lo - wlo * BLOCK_BYTES:hi - wlo * BLOCK_BYTES]
            buf = carry + fresh
            base = lo - len(carry)
            hits.extend(base + match.start() for match in scan.finditer(buf))
            keep = min(length - 1, len(buf))
            carry = buf[len(buf) - keep:] if keep else b''
    return {'start': start, 'count': count, 'pattern': pattern.lower(), 'length': length,
            'hits': [{'offset': offset, 'spans': _spans(cells, offset, length)} for offset in hits],
            'scan': {'windows': windows, 'blocks': len(cells), 'payloads': payloads}}
