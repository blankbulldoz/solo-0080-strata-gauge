"""存储语义回归校验：只读公开 HTTP 入口，期望由独立预言机从编辑/封存条目推导。

设计要点
--------
* 期望侧（``Journal`` 及各 expect 对照）是一份与应用代码完全隔离的标准库实现：
  从编辑日志（或交接包内的封存条目）重放覆盖表，再自行做顶到底解析、区间压缩、
  对照分类和规范 JSON 摘要；全程不 import stratagauge 的 view/model 语义模块。
* 观察侧只调用 README 记录的公开接口：packets/receive、map / read / trace /
  compare / flatten / packet。
* 每个断言带稳定编号（``NL-*`` 北线、``MSK-*`` 显式清零遮罩、``RVL-*`` 撤销覆写、
  ``MRG-*`` 相邻区间合并），其中带「语义岗哨」的断言专门负责抓住
  「字节仍然相等，但覆盖类型、来源身份或计量被改坏」的回归。

本地验收：  python3 -m examples.storage_regression
岗哨自检：  python3 -m examples.storage_regression --probe   （进程内注入缺陷，验证岗哨真会报警）
断言清单：  python3 -m examples.storage_regression explain
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BLOCK_BYTES = 512
ZERO_HEX = '00' * BLOCK_BYTES
DATA_HEX = '2e' * BLOCK_BYTES
OTHER_HEX = '7c' * BLOCK_BYTES
NORTH = Path(__file__).with_name('north-lane.json')


# --------------------------------------------------------------------------- 独立预言机

def _digest(body):
    """与封存身份相同的规范 JSON SHA-256：键有序、紧凑分隔、小写十六进制。"""
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


class Journal:
    """从编辑操作重放出来的层链；封存身份、解析、计量全部在此独立计算。"""

    def __init__(self, blocks):
        self.blocks = blocks
        self.layers = []          # 基底 -> 顶层：{'id','parent','marks': {lba: (kind, hex|None)}}
        self._marks = None
        self._parent = None

    def begin(self):
        self._marks = {}

    def apply(self, op):
        kind = op['kind']
        if kind == 'data':
            self._marks[op['lba']] = ('data', op['hex'])
        elif kind == 'zero':
            for lba in range(op['start'], op['start'] + op['count']):
                self._marks[lba] = ('zero', None)
        elif kind == 'inherit':
            for lba in range(op['start'], op['start'] + op['count']):
                self._marks.pop(lba, None)
        else:
            raise AssertionError(f'预言机不认识的操作 {kind!r}')

    def seal(self):
        body = self._body(self.blocks, self._parent, self._marks)
        key = _digest(body)
        self.layers.append({'id': key, 'parent': self._parent, 'marks': dict(self._marks)})
        self._parent = key
        self._marks = None
        return key

    @staticmethod
    def _body(blocks, parent, marks):
        items = []
        for lba, (kind, payload) in sorted(marks.items()):
            mark = {'lba': lba, 'kind': kind}
            if payload is not None:
                mark['hex'] = payload
            items.append(mark)
        return {'blocks': blocks, 'parent': parent, 'marks': items}

    def _chain(self, top_index):
        return self.layers if top_index is None else self.layers[:top_index + 1]

    def resolve(self, lba, top_index=None):
        for layer in reversed(self._chain(top_index)):
            if lba in layer['marks']:
                kind, payload = layer['marks'][lba]
                return {'kind': kind, 'source': layer['id'],
                        'hex': payload if payload is not None else ZERO_HEX}
        return {'kind': 'hole', 'source': None, 'hex': ZERO_HEX}

    def descriptor(self, lba, top_index=None):
        cell = self.resolve(lba, top_index)
        return {'kind': cell['kind'], 'source': cell['source']}

    def runs(self, top_index=None):
        result, previous, start = [], None, 0
        for lba in range(self.blocks):
            current = self.descriptor(lba, top_index)
            if previous is not None and current != previous:
                result.append({'start': start, 'count': lba - start, **previous})
                start = lba
            previous = current
        result.append({'start': start, 'count': self.blocks - start, **previous})
        return result

    def meter(self, top_index=None):
        cells = [self.resolve(lba, top_index) for lba in range(self.blocks)]
        top_id = self._chain(top_index)[-1]['id']
        counts = {name: sum(1 for cell in cells if cell['kind'] == name) for name in ('data', 'zero')}
        counts['hole'] = sum(1 for cell in cells if cell['kind'] == 'hole')
        own = {name: sum(1 for cell in cells if cell['source'] == top_id and cell['kind'] == name)
               for name in ('data', 'zero')}
        return counts, own, counts['data'] * BLOCK_BYTES, own['data'] * BLOCK_BYTES

    def trace_steps_full(self, lba, top_index=None):
        """完整逐层路径（含命中层之前的 inherit），对应 /trace 的 steps 语义。"""
        steps = []
        for layer in reversed(self._chain(top_index)):
            if lba in layer['marks']:
                kind, _ = layer['marks'][lba]
                steps.append({'source': layer['id'], 'kind': kind})
                return steps, layer['id'], kind
            steps.append({'source': layer['id'], 'kind': 'inherit'})
        return steps, None, 'hole'

    def compare(self, left_index, right_index):
        totals = {'bytes': 0, 'source': 0, 'same': 0}
        segments, previous, start = [], None, 0
        for lba in range(self.blocks):
            a, b = self.resolve(lba, left_index), self.resolve(lba, right_index)
            da, db = {'kind': a['kind'], 'source': a['source']}, {'kind': b['kind'], 'source': b['source']}
            relation = 'bytes' if a['hex'] != b['hex'] else 'source' if da != db else 'same'
            totals[relation] += 1
            if previous is not None and previous['relation'] != relation:
                segments.append({'start': start, 'count': lba - start, **previous})
                start = lba
            previous = {'relation': relation, 'left': da, 'right': db}
        segments.append({'start': start, 'count': self.blocks - start, **previous})
        return totals, segments

    def flat_body(self, top_index=None):
        marks = {}
        for lba in range(self.blocks):
            cell = self.resolve(lba, top_index)
            if cell['kind'] != 'hole':
                marks[lba] = (cell['kind'], None if cell['kind'] == 'zero' else cell['hex'])
        body = self._body(self.blocks, None, marks)
        return _digest(body), body, marks


def journal_from_packet(packet):
    """从交接包的封存条目独立重建预言机（不经过应用的 decode/verify）。"""
    journal = Journal(packet['layers'][0]['blocks'])
    parent = None
    for item in packet['layers']:
        assert item['parent'] == parent, '交接包父边顺序与独立推导不符'
        marks, last = {}, -1
        for mark in item['marks']:
            assert mark['lba'] > last, '交接包覆盖地址未严格递增'
            last = mark['lba']
            marks[mark['lba']] = (('zero', None) if mark['kind'] == 'zero'
                                  else ('data', mark['hex']))
        assert _digest(Journal._body(item['blocks'], item['parent'], marks)) == item['id'], \
            '交接包层摘要与独立重算不一致'
        journal.layers.append({'id': item['id'], 'parent': item['parent'], 'marks': marks})
        parent = item['id']
    assert packet['tip'] == journal.layers[-1]['id'], '交接包顶层身份与独立推导不符'
    return journal


# --------------------------------------------------------------------------- HTTP 客户端

class Client:
    def __init__(self, port):
        self.port = port

    def call(self, path, body=None, status=200):
        payload = json.dumps(body).encode() if body is not None else None
        request = Request(f'http://127.0.0.1:{self.port}/api{path}', payload,
                          {'Content-Type': 'application/json'})
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            answer = json.load(response)
            assert response.status == status, (path, response.status, answer)
            return answer

    def create(self, label, blocks=None, parent=None):
        body = {'label': label, **({} if parent is not None else {'blocks': blocks})}
        if parent is not None:
            body['parent'] = parent
        return self.call('/drafts', body, 201)

    @staticmethod
    def data(lba, hex_value):
        return {'kind': 'data', 'lba': lba, 'hex': hex_value}

    @staticmethod
    def zero(start, count):
        return {'kind': 'zero', 'start': start, 'count': count}

    @staticmethod
    def inherit(start, count):
        return {'kind': 'inherit', 'start': start, 'count': count}

    def edit(self, draft, *ops):
        return self.call(f"/drafts/{draft['id']}/edit",
                         {'revision': draft['revision'], 'ops': list(ops)})

    def seal(self, draft):
        return self.call(f"/drafts/{draft['id']}/seal",
                         {'revision': draft['revision']})['sealed']

    def map(self, kind, key):
        return self.call(f'/{kind}/{key}/map')

    def read(self, kind, key, start, count):
        return self.call(f'/{kind}/{key}/read?start={start}&count={count}')

    def trace(self, kind, key, lba):
        return self.call(f'/{kind}/{key}/trace?lba={lba}')

    def compare(self, left, right):
        return self.call('/compare', {'left': left, 'right': right})

    def flatten(self, key):
        return self.call(f'/layers/{key}/flatten', {})

    def packet(self, key):
        return self.call(f'/layers/{key}/packet')


# --------------------------------------------------------------------------- 断言登记

class CheckBook:
    def __init__(self):
        self.results = []

    def check(self, cid, title, condition, detail='', guard=False):
        self.results.append({'id': cid, 'title': title, 'guard': guard,
                             'ok': bool(condition), 'detail': detail})

    def expect(self, cid, title, actual, expected, guard=False):
        self.check(cid, title, actual == expected,
                   f'\n      实际={actual!r}\n      期望={expected!r}', guard=guard)


@contextmanager
def service(database):
    from stratagauge.web.server import make_server, Handler
    Handler.log_message = lambda *args: None
    server = make_server(0, Path(database))
    with server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield Client(server.server_port)
        finally:
            server.shutdown()
            thread.join()


# --------------------------------------------------------------------------- 场景：北线三连零

def scenario_north_lane(client, book):
    # 用公开交接入口把原卷装进全新卷仓；期望只从交接包内的封存条目独立重建。
    packet = json.loads(NORTH.read_text())
    book.expect('NL-RECV', '交接包整链入仓后新增 3 层',
                client.call('/packets/receive', packet)['added'], 3)
    journal = journal_from_packet(packet)
    base_id, mid_id, top_id = (layer['id'] for layer in journal.layers)

    # 连续三个块都读到零字节，但必须分别是显式清零、全零数据、未分配。
    rows = client.read('layers', top_id, 1, 3)['rows']
    for offset, lba in enumerate((1, 2, 3)):
        expected = journal.resolve(lba)
        actual = rows[offset]
        book.expect(f'NL-READ-{lba}', f'块 {lba} 读值（字节/类型/来源三元组）',
                    (actual['hex'], actual['kind'], actual['source']),
                    (expected['hex'], expected['kind'], expected['source']))
    book.check('NL-ZERO-TRIPLE', '块 1/2/3 字节全为零但语义三分',
               all(row['hex'] == ZERO_HEX for row in rows)
               and {row['kind'] for row in rows} == {'zero', 'data', 'hole'})
    book.check('NL-GUARD-KIND', '[语义岗哨] 全零字节不得把 zero/data/hole 混成同一类型',
               [row['kind'] for row in rows] == ['zero', 'data', 'hole'], guard=True)

    # 来源图：分类、自有/可见计量、区间压缩、层链顺序。
    report = client.map('layers', top_id)
    exp_counts, exp_own, exp_visible_bytes, exp_top_bytes = journal.meter()
    book.expect('NL-MAP-COUNTS', '[语义岗哨] 来源图分类计数（全零数据计入 data，不进 zero/hole）',
                report['counts'], exp_counts, guard=True)
    book.expect('NL-MAP-OWN', '顶层自有覆盖计数', report['own'], exp_own)
    book.expect('NL-MAP-VISIBLE', '[语义岗哨] 全零数据按 512 个有效数据字节计入可见用量',
                report['visible_data_bytes'], exp_visible_bytes, guard=True)
    book.expect('NL-MAP-TOP', '顶层自有数据字节', report['top_data_bytes'], exp_top_bytes)
    book.expect('NL-MAP-RUNS', '[语义岗哨] 相邻区间只在来源与类型都相同时合并（块 1/2/3 必须断开）',
                report['runs'], journal.runs(), guard=True)
    book.expect('NL-MAP-CHAIN', '来源图层链顺序（顶到底）', report['chain'],
                [layer['id'] for layer in reversed(journal.layers)])

    # 中间层与基底层各自独立计量，防止只在顶层算对。
    for index, layer_id in ((0, base_id), (1, mid_id)):
        layer_report = client.map('layers', layer_id)
        counts, own, visible_bytes, top_bytes = journal.meter(index)
        book.expect(f'NL-METER-L{index}', f'[语义岗哨] 第 {index} 层独立计量（全零数据仍计 512B）',
                    (layer_report['counts'], layer_report['own'],
                     layer_report['visible_data_bytes'], layer_report['top_data_bytes']),
                    (counts, own, visible_bytes, top_bytes), guard=True)
        book.expect(f'NL-RUNS-L{index}', f'第 {index} 层区间压缩',
                    layer_report['runs'], journal.runs(index))

    # 单块追查：逐层继承状态、首次命中与穿透未分配。
    for lba in (0, 1, 2, 3, 8):
        actual = client.trace('layers', top_id, lba)
        steps, winner, kind = journal.trace_steps_full(lba)
        book.expect(f'NL-TRACE-{lba}', f'块 {lba} 单块追查路径/首命中/类型',
                    (actual['steps'], actual['winner'], actual['kind']), (steps, winner, kind))
    trace2 = client.trace('layers', top_id, 2)
    book.check('NL-GUARD-TRACE2', '[语义岗哨] 块 2 必须命中中间层 data，而非顶层 zero（字节同为零）',
               (trace2['winner'], trace2['kind']) == (mid_id, 'data'), guard=True)

    # 对照：source 类专门抓字节相等但来源层/覆盖类型变了。
    comparison = client.compare(base_id, top_id)
    totals, cmp_runs = journal.compare(0, 2)
    book.expect('NL-CMP-COUNTS', '[语义岗哨] 对照三类计数（source=字节相同但来源/类型不同）',
                comparison['counts'], totals, guard=True)
    book.expect('NL-CMP-RUNS', '对照区间呈现与逐侧描述符', comparison['runs'], cmp_runs)
    block2 = next((run for run in comparison['runs'] if run['start'] == 2), None)
    book.check('NL-GUARD-CMP2', '[语义岗哨] 块 2 两侧字节同为零：hole vs 全零 data，必须判 source',
               block2 is not None and block2['relation'] == 'source', guard=True)
    block8 = next((run for run in comparison['runs'] if run['start'] == 8), None)
    book.check('NL-GUARD-CMP8', '[语义岗哨] 块 8 同字节跨层换源：基底 vs 顶层，必须判 source',
               block8 is not None and block8['relation'] == 'source', guard=True)

    # 扁平化：身份独立推导、来源身份更换、用量与读值保持。
    flat = client.flatten(top_id)
    flat_key, _flat_body, flat_marks = journal.flat_body()
    book.expect('NL-FLAT-ID', '[语义岗哨] 扁平层身份由独立规范 JSON 摘要推导',
                flat['id'], flat_key, guard=True)
    book.expect('NL-FLAT-MARKS', '扁平层保留全部可见覆盖（含显式清零，不含未分配）',
                flat['marks'], len(flat_marks))
    flat_map = client.map('layers', flat['id'])
    book.expect('NL-FLAT-CHAIN', '扁平层无父且链中只有自己', flat_map['chain'], [flat['id']])
    expected_flat_runs = [{**run, 'source': flat['id']} if run['kind'] != 'hole' else run
                          for run in journal.runs()]
    book.expect('NL-FLAT-RUNS', '[语义岗哨] 扁平后可见段来源统一换成扁平层身份，段边界保持',
                flat_map['runs'], expected_flat_runs, guard=True)
    book.expect('NL-FLAT-COUNTS', '扁平后分类与可见数据用量不变',
                (flat_map['counts'], flat_map['visible_data_bytes']),
                (exp_counts, exp_visible_bytes))
    before = client.read('layers', top_id, 0, journal.blocks)['rows']
    after = client.read('layers', flat['id'], 0, journal.blocks)['rows']
    book.expect('NL-FLAT-READ', '扁平前后逐块字节与类型一致',
                [(r['kind'], r['hex']) for r in after],
                [(r['kind'], r['hex']) for r in before])
    book.expect('NL-FLAT-REPEAT', '同内容重复扁平幂等（同身份只安装一次）',
                client.flatten(top_id),
                {'id': flat['id'], 'added': False, 'blocks': journal.blocks, 'marks': len(flat_marks)})
    book.expect('NL-ORIGIN-KEPT', '扁平不改动原层链：顶层身份与交接包仍可读',
                client.packet(top_id)['tip'], top_id)


# --------------------------------------------------------------------------- 场景：显式清零遮住非零父块

def scenario_mask(client, book):
    journal = Journal(8)
    root = client.create('遮罩 · 基底', blocks=8)
    journal.begin()
    for op in (client.data(0, DATA_HEX), client.data(1, OTHER_HEX),
               client.data(2, ZERO_HEX), client.data(3, OTHER_HEX)):
        journal.apply(op)
    root = client.edit(root, client.data(0, DATA_HEX), client.data(1, OTHER_HEX),
                       client.data(2, ZERO_HEX), client.data(3, OTHER_HEX))
    root_id = client.seal(root)
    journal.seal()
    book.expect('MSK-SEAL-ROOT', '基底封存身份与独立摘要一致', root_id, journal.layers[0]['id'])

    child = client.create('遮罩 · 清零层', parent=root_id)
    journal.begin()
    journal.apply(client.zero(1, 2))              # 遮住父层非零块 1 与全零数据块 2
    child = client.edit(child, client.zero(1, 2))
    child_id = client.seal(child)
    journal.seal()
    book.expect('MSK-SEAL-CHILD', '清零层封存身份与独立摘要一致', child_id, journal.layers[1]['id'])

    rows = client.read('layers', child_id, 0, 4)['rows']
    for lba in range(4):
        expected = journal.resolve(lba, 1)
        actual = rows[lba]
        book.expect(f'MSK-READ-{lba}', f'遮罩层块 {lba} 读值/类型/来源',
                    (actual['hex'], actual['kind'], actual['source']),
                    (expected['hex'], expected['kind'], expected['source']))
    book.check('MSK-GUARD-ZERO', '[语义岗哨] 块 1 父层非零字节被显式清零遮挡：零字节 + zero 类型 + 子层来源',
               (rows[1]['hex'], rows[1]['kind'], rows[1]['source'])
               == (ZERO_HEX, 'zero', child_id), guard=True)

    report = client.map('layers', child_id)
    counts, own, visible_bytes, top_bytes = journal.meter(1)
    book.expect('MSK-MAP-COUNTS', '[语义岗哨] 清零遮挡后分类：data 2 / zero 2 / hole 4',
                report['counts'], counts, guard=True)
    book.expect('MSK-MAP-OWN', '清零层自有 zero=2、data=0', report['own'], own)
    book.expect('MSK-MAP-BYTES', '可见数据字节只剩未被遮挡的两个父块',
                report['visible_data_bytes'], visible_bytes)
    book.expect('MSK-MAP-RUNS', '相邻清零块合并、与相邻 data/hole 断开', report['runs'], journal.runs(1))

    steps, winner, kind = journal.trace_steps_full(1, 1)
    actual = client.trace('layers', child_id, 1)
    book.expect('MSK-TRACE', '块 1 追查：子层 zero 首命中，不继续下钻',
                (actual['steps'], actual['winner'], actual['kind']), (steps, winner, kind))

    comparison = client.compare(root_id, child_id)
    totals, _ = journal.compare(0, 1)
    book.expect('MSK-CMP', '对照：被清零的块 1 判 bytes，块 2 同零字节判 source',
                comparison['counts'], totals)
    block2 = next((run for run in comparison['runs'] if run['start'] == 2), None)
    book.check('MSK-GUARD-CMP2', '[语义岗哨] 块 2 父 data(全零) 被子 zero 遮挡：字节相等仍判 source',
               block2 is not None and block2['relation'] == 'source', guard=True)


# --------------------------------------------------------------------------- 场景：撤销覆写重新露出父层

def scenario_reveal(client, book):
    journal = Journal(8)
    root = client.create('回露 · 基底', blocks=8)
    journal.begin()
    journal.apply(client.data(4, OTHER_HEX))
    root = client.edit(root, client.data(4, OTHER_HEX))
    root_id = client.seal(root)
    journal.seal()

    middle = client.create('回露 · 中间层', parent=root_id)
    journal.begin()
    journal.apply(client.zero(4, 1))
    middle = client.edit(middle, client.zero(4, 1))
    middle_id = client.seal(middle)
    journal.seal()

    top = client.create('回露 · 顶层', parent=middle_id)
    journal.begin()
    journal.apply(client.data(4, DATA_HEX))
    top = client.edit(top, client.data(4, DATA_HEX))
    # 第一次撤销：顶层覆写消失，露出中间层的显式清零。
    journal.apply(client.inherit(4, 1))
    top = client.edit(top, client.inherit(4, 1))
    row = client.read('drafts', top['id'], 4, 1)['rows'][0]
    expected = journal.resolve(4, 1)
    book.expect('RVL-STEP1', '撤销顶层覆写后露出中间层显式清零',
                (row['kind'], row['source'], row['hex']),
                (expected['kind'], expected['source'], expected['hex']))
    book.check('RVL-GUARD-MID', '[语义岗哨] 露出的是中间层 zero 而非顶层残留 data',
               (row['kind'], row['source']) == ('zero', middle_id), guard=True)

    # 再次覆写并撤销：顶层最终无条目，穿透中间层露出基底非零数据。
    journal.apply(client.zero(4, 1))
    top = client.edit(top, client.zero(4, 1))
    journal.apply(client.inherit(4, 1))
    top = client.edit(top, client.inherit(4, 1))
    top_id = client.seal(top)
    journal.seal()
    book.expect('RVL-SEAL', '回露链顶层封存身份与独立摘要一致', top_id, journal.layers[2]['id'])

    row = client.read('layers', top_id, 4, 1)['rows'][0]
    expected = journal.resolve(4)
    book.expect('RVL-STEP2', '顶层无条目后穿透中间层，露出基底非零数据块',
                (row['kind'], row['source'], row['hex']),
                (expected['kind'], expected['source'], expected['hex']))
    steps, winner, kind = journal.trace_steps_full(4)
    actual = client.trace('layers', top_id, 4)
    book.expect('RVL-TRACE', '追查路径完整记录两层 inherit 后命中基底',
                (actual['steps'], actual['winner'], actual['kind']), (steps, winner, kind))
    counts, own, visible_bytes, _ = journal.meter(2)
    live_map = client.map('layers', top_id)
    book.expect('RVL-MAP', '回露后顶层 own 全空，可见用量归基底',
                (live_map['own'], live_map['visible_data_bytes']), (own, visible_bytes))


# --------------------------------------------------------------------------- 场景：相邻区间合并（第二层深/覆盖组合）

def scenario_merge(client, book):
    journal = Journal(8)
    root = client.create('合并 · 基底', blocks=8)
    journal.begin()
    journal.apply(client.data(0, DATA_HEX))
    journal.apply(client.data(1, DATA_HEX))
    root = client.edit(root, client.data(0, DATA_HEX), client.data(1, DATA_HEX))
    root_id = client.seal(root)
    journal.seal()

    top = client.create('合并 · 顶层', parent=root_id)
    journal.begin()
    journal.apply(client.zero(2, 2))            # 块 2、3 显式清零
    journal.apply(client.data(4, ZERO_HEX))     # 块 4 全零数据：与块 3 字节相同但类型不同
    top = client.edit(top, client.zero(2, 2), client.data(4, ZERO_HEX))
    top_id = client.seal(top)
    journal.seal()

    report = client.map('layers', top_id)
    book.expect('MRG-RUNS', '[语义岗哨] 同类型同来源才合并：zero 段、全零 data、hole 必须断开',
                report['runs'], journal.runs(1), guard=True)
    by_start = {run['start']: run for run in report['runs']}
    book.check('MRG-GUARD-BOUNDARY', '[语义岗哨] 块 3(zero) 与块 4(全零 data) 字节相等也不许并段',
               by_start.get(2) == {'start': 2, 'count': 2, 'kind': 'zero', 'source': top_id}
               and by_start.get(4) == {'start': 4, 'count': 1, 'kind': 'data', 'source': top_id}, guard=True)
    counts, own, visible_bytes, top_bytes = journal.meter(1)
    book.expect('MRG-METER', '[语义岗哨] 全零数据块计 512B 数据用量，不计 zero',
                (report['counts'], report['own'],
                 report['visible_data_bytes'], report['top_data_bytes']),
                (counts, own, visible_bytes, top_bytes), guard=True)

    flat = client.flatten(top_id)
    flat_key, _body, _marks = journal.flat_body(1)
    book.expect('MRG-FLAT-ID', '该组合扁平身份同样可独立推导', flat['id'], flat_key)
    flat_map = client.map('layers', flat['id'])
    expected_flat_runs = [{**run, 'source': flat['id']} if run['kind'] != 'hole' else run
                          for run in journal.runs(1)]
    book.expect('MRG-FLAT-RUNS', '[语义岗哨] 扁平后可见段来源换成扁平层身份，段边界保持',
                flat_map['runs'], expected_flat_runs, guard=True)


SCENARIOS = [('north-lane', '北线三连零（清零/全零数据/未分配）全链路语义', scenario_north_lane),
             ('mask', '层深 2：显式清零遮住非零父块', scenario_mask),
             ('reveal', '层深 3：撤销当前覆写后重新露出父层', scenario_reveal),
             ('merge', '层深 2：相邻区间合并与全零数据计量', scenario_merge)]


# --------------------------------------------------------------------------- 变异自检（岗哨有效性）

def _patch(namespace, name, value):
    original = getattr(namespace, name)
    setattr(namespace, name, value)
    return lambda: setattr(namespace, name, original)


def _probes():
    """返回 (变异说明, 还原函数, 预期必然触发的断言编号)。"""
    from stratagauge.view import resolver, inspect, runs as runs_mod, compare as compare_mod
    from stratagauge.model.marks import Mark, ZERO_DATA

    # M1：全零 data 被错判成 zero 覆盖（字节完全不变，只改类型）。
    cell_kind = resolver.Cell.kind.fget

    def m1():
        resolver.Cell.kind = property(
            lambda self: 'zero' if self.mark is not None and self.mark.kind == 'data'
            and self.mark.read == ZERO_DATA else cell_kind(self))

    yield ('M1 全零 data 被错判为 zero 覆盖（读字节不变）',
           m1, lambda: setattr(resolver.Cell, 'kind', property(cell_kind)),
           {'NL-GUARD-KIND', 'NL-MAP-COUNTS', 'MRG-GUARD-BOUNDARY'})

    # M2：未分配块被伪装成显式清零（洞也返回零字节，只改类型与来源）。
    real_resolve = resolver.resolve

    def fake_resolve(view, addresses):
        winners = real_resolve(view, addresses)
        for lba in addresses:
            winners.setdefault(lba, resolver.Cell(view.sources[0][0]['id'], Mark('zero')))
        return winners

    def m2():
        return [_patch(resolver, 'resolve', fake_resolve),
                _patch(inspect, 'resolve', fake_resolve),
                _patch(compare_mod, 'resolve', fake_resolve)]

    yield ('M2 未分配块被伪装成显式清零（洞字节仍为零）',
           m2, lambda: None,
           {'NL-GUARD-KIND', 'NL-MAP-COUNTS', 'NL-READ-3'})

    # M3：全零数据漏计数据字节（读值与类型不变，只改计量）。
    real_map = inspect.volume_map

    def m3():
        def patched(view):
            report = real_map(view)
            addresses = range(view.blocks)
            values = real_resolve(view, addresses)
            nonzero_data = sum(1 for cell in values.values()
                               if cell.kind == 'data' and cell.data != ZERO_DATA)
            top_id = view.sources[0][0]['id']
            top_nonzero = sum(1 for cell in values.values()
                              if cell.kind == 'data' and cell.data != ZERO_DATA
                              and cell.source == top_id)
            report['visible_data_bytes'] = nonzero_data * BLOCK_BYTES
            report['top_data_bytes'] = top_nonzero * BLOCK_BYTES
            return report
        return [_patch(inspect, 'volume_map', patched)]

    yield ('M3 全零数据漏计 512B 用量', m3, lambda: None,
           {'NL-MAP-VISIBLE', 'NL-METER-L1', 'MRG-METER'})

    # M4：区间合并不看来源与类型，连续地址强行并段。
    def collapsed_runs(items):
        items = list(items)
        if not items:
            return []
        start, descriptor = items[0]
        return [{'start': start, 'count': len(items), **descriptor}]

    def m4():
        return [_patch(runs_mod, 'runs', collapsed_runs),
                _patch(inspect, 'runs', collapsed_runs),
                _patch(compare_mod, 'runs', collapsed_runs)]

    yield ('M4 区间合并不看来源与类型差异', m4, lambda: None,
           {'NL-MAP-RUNS', 'MRG-RUNS', 'MSK-MAP-RUNS'})

    # M5：对照只比字节，字节相等一律 same（抹掉 source 类）。
    def m5():
        from stratagauge.model.geometry import interval
        from stratagauge.view.resolver import Cell

        def bytes_only_compare(left, right, start, count):
            addresses = interval(start, count, left.blocks)
            a, b = real_resolve(left, addresses), real_resolve(right, addresses)
            segments, previous, seg_start = [], None, 0
            totals = {'bytes': 0, 'source': 0, 'same': 0}
            for lba in addresses:
                x, y = a.get(lba, Cell(None)), b.get(lba, Cell(None))
                relation = 'bytes' if x.data != y.data else 'same'
                totals[relation] += 1
                descriptor = {'relation': relation, 'left': x.descriptor(), 'right': y.descriptor()}
                if previous is not None and previous['relation'] != relation:
                    segments.append({'start': seg_start, 'count': lba - seg_start, **previous})
                    seg_start = lba
                previous = descriptor
            segments.append({'start': seg_start, 'count': len(addresses) - seg_start, **previous})
            return {'start': start, 'count': count, 'runs': segments, 'counts': totals}

        return [_patch(compare_mod, 'compare', bytes_only_compare)]

    yield ('M5 对照把字节相等的来源/类型差异误判为 same', m5, lambda: None,
           {'NL-CMP-COUNTS', 'NL-GUARD-CMP2', 'NL-GUARD-CMP8', 'MSK-CMP'})


def run_probe():
    failures = []
    for title, mutate, undo, expected in _probes():
        undos = mutate()
        if undos is None:
            undos = []
        book = CheckBook()
        crashed = []
        try:
            with TemporaryDirectory() as tmp:
                with service(Path(tmp) / 'probe.sqlite3') as client:
                    for name, _desc, func in SCENARIOS:
                        try:
                            func(client, book)
                        except (AssertionError, KeyError, StopIteration, TypeError) as exc:
                            crashed.append(f'{name}: {type(exc).__name__}')
        finally:
            for restore in undos:
                restore()
            undo()
        tripped = {item['id'] for item in book.results if not item['ok']}
        missing = expected - tripped
        print(f"[变异 {'有效' if not missing else '漏报'}] {title}")
        if crashed:
            print(f"    场景中止（同样证明缺陷被拦住）：{', '.join(crashed)}")
        print(f"    触发断言：{', '.join(sorted(tripped)) or '（无）'}")
        if missing:
            failures.append((title, missing))
            print(f'    !! 预期岗哨未触发：{sorted(missing)}')
    if failures:
        print('\n变异自检发现岗哨漏报，回归套件不合格。')
        return 1
    print('\n5 类缺陷全部被专门岗哨捕获，回归套件可有效拦截“字节相等但语义错误”的回归。')
    return 0


# --------------------------------------------------------------------------- 入口

def run_scenarios(chosen):
    with TemporaryDirectory() as tmp:
        with service(Path(tmp) / 'regression.sqlite3') as client:
            book = CheckBook()
            for name, desc, func in chosen:
                print(f'── 场景 {name}：{desc}')
                func(client, book)
    failed = [item for item in book.results if not item['ok']]
    for item in book.results:
        tag = '语义岗哨' if item['guard'] else '常规断言'
        mark = 'PASS' if item['ok'] else 'FAIL'
        print(f"  [{mark}|{tag}] {item['id']:18s} {item['title']}")
        if not item['ok']:
            print(f"             {item['detail']}")
    guards = sum(1 for item in book.results if item['guard'])
    print(f"\n共 {len(book.results)} 条断言，{guards} 条语义岗哨；"
          f"失败 {len(failed)} 条。")
    return 1 if failed else 0


def explain():
    print('场景：')
    for name, desc, _func in SCENARIOS:
        print(f'  {name:12s} {desc}')
    print('\n带 [语义岗哨] 的断言专抓“字节仍相等，但覆盖类型、来源身份或数据计量被改坏”的回归：')
    with TemporaryDirectory() as tmp:
        with service(Path(tmp) / 'explain.sqlite3') as client:
            book = CheckBook()
            for _name, _desc, func in SCENARIOS:
                func(client, book)
    for item in book.results:
        if item['guard']:
            print(f"  {item['id']:18s} {item['title']}")
    print('\npython3 -m examples.storage_regression --probe 会注入 5 类缺陷，逐一确认岗哨必然报警。')


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('workflow', nargs='?', default='all',
                        choices=['all', 'explain', *(name for name, _, _ in SCENARIOS)])
    parser.add_argument('--probe', action='store_true', help='注入缺陷验证语义岗哨有效性')
    args = parser.parse_args()
    if args.probe:
        return run_probe()
    if args.workflow == 'explain':
        explain()
        return 0
    chosen = SCENARIOS if args.workflow == 'all' else [
        item for item in SCENARIOS if item[0] == args.workflow]
    return run_scenarios(chosen)


if __name__ == '__main__':
    raise SystemExit(main())
