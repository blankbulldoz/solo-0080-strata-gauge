"""Run repeatable storage handoffs against a disposable loopback service."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from stratagauge.view.locate import SCAN_BLOCKS
from stratagauge.web.server import make_server

NORTH = Path(__file__).with_name('north-lane.json')
DATA = '2e' * 512
ZERO = '00' * 512
OTHER = '7c' * 512


@contextmanager
def desk(database):
    with make_server(0, database) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def call(path, body=None, status=200):
            payload = json.dumps(body).encode() if body is not None else None
            url = f'http://127.0.0.1:{server.server_port}/api{path}'
            try:
                response = urlopen(Request(url, payload, {'Content-Type': 'application/json'}), timeout=5)
            except HTTPError as error:
                response = error
            with response:
                answer = json.load(response)
                assert response.status == status, (path, response.status, answer)
                return answer

        try:
            yield call
        finally:
            server.shutdown()
            thread.join()


def data(lba, value):
    return {'kind': 'data', 'lba': lba, 'hex': value}


def change(call, draft, *ops):
    return call(f"/drafts/{draft['id']}/edit", {'revision': draft['revision'], 'ops': ops})


def close(call, draft):
    return call(f"/drafts/{draft['id']}/seal", {'revision': draft['revision']})['sealed']


def seed(call):
    root = call('/drafts', {'label': '北线 · 基底', 'blocks': 12}, 201)
    baseline = close(call, change(call, root, data(0, DATA), data(1, DATA), data(8, OTHER)))
    middle = call('/drafts', {'label': '北线 · 轮值前', 'parent': baseline}, 201)
    previous = close(call, change(call, middle, data(2, ZERO), data(8, DATA)))
    draft = call('/drafts', {'label': '北线 · 轮值后', 'parent': previous}, 201)
    draft = change(call, draft, {'kind': 'zero', 'start': 1, 'count': 1}, data(8, OTHER))
    return baseline, previous, close(call, draft)


def sparse_chain(call):
    """Three sealed layers where upper marks shadow many base payloads."""
    fill = lambda value: '%02x' % value * 512
    base = call('/drafts', {'label': '定位 · 基底', 'blocks': 40}, 201)
    ops = []
    for lba in range(32):
        if lba in (22, 23):
            continue
        content = fill(lba)
        if lba == 15:
            content = content[:-8] + 'deadbeef'
        elif lba == 16:
            content = 'c0ffee01' + content[8:]
        elif lba == 21:
            content = ZERO
        ops.append(data(lba, content))
    base_key = close(call, change(call, base, *ops))
    middle = call('/drafts', {'label': '定位 · 中层', 'parent': base_key}, 201)
    ops = [data(lba, fill(0xA0 + lba)) for lba in range(4, 12)]
    ops[1] = data(5, 'c17fc2' + fill(0xA5)[6:])
    ops += [{'kind': 'zero', 'start': 12, 'count': 2}, data(33, fill(0x5A))]
    middle_key = close(call, change(call, middle, *ops))
    top = call('/drafts', {'label': '定位 · 顶层', 'parent': middle_key}, 201)
    top = change(call, top, {'kind': 'zero', 'start': 14, 'count': 1},
                 {'kind': 'zero', 'start': 20, 'count': 1}, data(34, fill(0x3C)))
    return base_key, middle_key, close(call, top)


def verify_flow(name, call, baseline, previous, top, destination):
    root, middle, final = (f'/layers/{key}' for key in (baseline, previous, top))
    if name == 'new-draft':
        call('/drafts', {'label': '越界', 'blocks': 4097}, 400)
        new = call('/drafts', {'label': '零号空卷', 'blocks': 1}, 201)
        assert call(f"/drafts/{new['id']}/map")['counts']['hole'] == 1
    elif name == 'fork-draft':
        call('/drafts', {'parent': 'f' * 64, 'label': '无父'}, 404)
        new = call('/drafts', {'parent': top, 'label': '核对派生'}, 201)
        report = call(f"/drafts/{new['id']}/map")
        assert report['chain'] == [new['id'], top, previous, baseline]
        assert report['own'] == {'data': 0, 'zero': 0} and report['counts']['zero'] == 1
    elif name == 'edit-draft':
        new = call('/drafts', {'parent': top, 'label': '核对覆盖'}, 201)
        path = f"/drafts/{new['id']}"
        fresh = change(call, new, data(1, OTHER), {'kind': 'inherit', 'start': 1, 'count': 1})
        call(path + '/edit', {'revision': 0, 'ops': [data(1, DATA)]}, 409)
        call(path + '/edit', {'revision': fresh['revision'], 'ops': [data(1, DATA), data(12, DATA)]}, 400)
        result = call(path + '/read?start=1&count=1')['rows'][0]
        assert (result['kind'], result['source'], result['hex']) == ('zero', top, ZERO)
        assert call(path + '/map')['volume']['revision'] == fresh['revision']
    elif name == 'read-range':
        assert not call(final + '/read?start=12&count=0')['rows']
        call(final + '/read?start=12&count=1', status=400)
        rows = call(final + '/read?start=0&count=4')['rows']
        assert [(r['kind'], r['source'], r['hex']) for r in rows] == [
            ('data', baseline, DATA), ('zero', top, ZERO), ('data', previous, ZERO), ('hole', None, ZERO)]
    elif name == 'map-volume':
        call('/layers/' + 'f' * 64 + '/map', status=404)
        report = call(final + '/map')
        assert report['counts'] == {'data': 3, 'zero': 1, 'hole': 8}
        assert report['top_data_bytes'] == 512 and report['visible_data_bytes'] == 1536
        assert sum(r['count'] for r in report['runs']) == 12
    elif name == 'seal-layer':
        new = call('/drafts', {'parent': top, 'label': '封存核对'}, 201)
        path = f"/drafts/{new['id']}"
        new = change(call, new, data(0, OTHER))
        call(path + '/seal', {'revision': 0}, 409)
        key = close(call, new)
        assert call(path + '/map')['chain'][0] == key
        assert call(f'/layers/{key}/read?start=0&count=1')['rows'][0]['hex'] == OTHER
    elif name == 'compare-layers':
        other = close(call, call('/drafts', {'blocks': 1, 'label': '异几何'}, 201))
        call('/compare', {'left': top, 'right': other}, 400)
        result = call('/compare', {'left': baseline, 'right': top, 'start': 0, 'count': 12})
        assert result['counts'] == {'bytes': 1, 'source': 2, 'same': 9}
        assert next(r for r in result['runs'] if r['start'] == 8)['relation'] == 'source'
    elif name == 'flatten-layer':
        call('/layers/' + 'f' * 64 + '/flatten', {}, 404)
        ref = call(final + '/flatten', {})
        assert ref['marks'] == 4 and call(final + '/flatten', {})['added'] is False
        path = f"/layers/{ref['id']}"
        assert call(path + '/map')['chain'] == [ref['id']]
        before = call(final + '/read?start=0&count=12')['rows']
        after = call(path + '/read?start=0&count=12')['rows']
        assert [(r['kind'], r['hex']) for r in before] == [(r['kind'], r['hex']) for r in after]
    elif name == 'trace-block':
        assert [s['kind'] for s in call(final + '/trace?lba=0')['steps']] == ['inherit', 'inherit', 'data']
        assert call(final + '/trace?lba=1')['winner'] == top
        assert call(final + '/trace?lba=3')['winner'] is None
        call(final + '/trace?lba=12', status=400)
    elif name == 'export-chain':
        packet = call(final + '/packet')
        assert packet == json.loads(NORTH.read_text())
        call('/layers/' + 'f' * 64 + '/packet', status=404)
    elif name in ('verify-chain', 'receive-chain'):
        packet = call(final + '/packet')
        broken = deepcopy(packet)
        broken['layers'][-1]['marks'][-1]['hex'] = ZERO
        with desk(destination) as receiver:
            if name == 'verify-chain':
                assert receiver('/packets/verify', packet)['layers'] == 3
                assert receiver('/packets/verify', broken, 400)['error'] == 'digest_mismatch'
                assert receiver('/inventory')['layers'] == []
            else:
                receiver('/packets/receive', broken, 400)
                assert receiver('/inventory')['layers'] == []
                assert receiver('/packets/receive', packet)['added'] == 3
                assert receiver('/packets/receive', packet)['added'] == 0
                assert receiver(final + '/map') == call(final + '/map')
        if name == 'receive-chain':
            with desk(destination) as restarted:
                assert restarted(final + '/read?start=8&count=1')['rows'][0]['hex'] == OTHER
    elif name == 'locate-signature':
        base_key, middle_key, top_key = sparse_chain(call)
        top = f'/layers/{top_key}'
        assert call(f'{top}/map')['counts'] == {'data': 28, 'zero': 4, 'hole': 8}
        call('/layers/' + 'f' * 64 + '/locate?start=0&count=1&pattern=ff', status=404)
        call(f'{top}/locate?start=0&count=1&pattern=zz', status=400)
        call(f'{top}/locate?start=0&count=1', status=400)
        call(f'{top}/locate?start=20481&count=0&pattern=ff', status=400)
        # 跨块命中：[8188, 8196) 横跨块 15|16 边界，同时跨过 8192 字节的内部扫描窗边界。
        # 三层在区间内共存放 40 个数据负载，其中 12 个被上层遮住；读回负载须恰为 28 个可见数据块。
        report = call(f'{top}/locate?start=0&count=20480&pattern=deadbeefc0ffee01')
        assert report['scan'] == {'windows': -(-40 // SCAN_BLOCKS), 'blocks': 32, 'payloads': 28}
        assert [hit['offset'] for hit in report['hits']] == [8188]
        assert [(s['offset'], s['count'], s['lba'], s['kind'], s['source'], s['zeros'])
                for s in report['hits'][0]['spans']] == [
            (8188, 4, 15, 'data', base_key, False), (8192, 4, 16, 'data', base_key, False)]
        # 单字节通配与字面对照
        wild = call(f'{top}/locate?start=2048&count=1024&pattern=c1??c2')
        assert [hit['offset'] for hit in wild['hits']] == [2560]
        assert wild['hits'][0]['spans'][0]['source'] == middle_key
        literal = call(f'{top}/locate?start=2048&count=1024&pattern=c17fc2')
        assert [hit['offset'] for hit in literal['hits']] == [2560]
        assert not call(f'{top}/locate?start=2048&count=1024&pattern=c1ffc2')['hits']
        # 三种零来源：块 20 显式清零、块 21 存起来的零数据、块 22 空洞
        zeros = call(f"{top}/locate?start=10240&count=2048&pattern={'00' * 1100}")
        hit = next(h for h in zeros['hits'] if h['offset'] == 10240)
        assert [(s['lba'], s['kind'], s['source'], s['zeros']) for s in hit['spans']] == [
            (20, 'zero', top_key, True), (21, 'data', base_key, True), (22, 'hole', None, True)]
        assert zeros['scan']['payloads'] == 1
        # 长空洞里的全零命中：起点不对齐、命中互相重叠、无负载读回
        hole = call(f"{top}/locate?start=18052&count=1200&pattern={'00' * 900}")
        assert [h['offset'] for h in hole['hits']] == list(range(18052, 18353))
        assert all(s['kind'] == 'hole' and s['source'] is None for h in hole['hits'] for s in h['spans'])
        assert hole['scan'] == {'windows': 1, 'blocks': 0, 'payloads': 0}
    elif name == 'abandon-draft':
        new = call('/drafts', {'parent': top, 'label': '放弃演练'}, 201)
        path = f"/drafts/{new['id']}"
        new = change(call, new, data(3, OTHER))
        call(path + '/abandon', {'revision': 0}, 409)
        assert call(path + '/abandon', {'revision': new['revision']})['state'] == 'abandoned'
        call(path + '/read?start=3&count=1', status=409)
        assert call(final + '/trace?lba=3')['kind'] == 'hole'


FLOWS = ('new-draft', 'fork-draft', 'edit-draft', 'read-range', 'map-volume', 'seal-layer', 'compare-layers',
         'flatten-layer', 'trace-block', 'export-chain', 'verify-chain', 'receive-chain', 'locate-signature',
         'abandon-draft')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workflow', choices=('all', 'example', *FLOWS))
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        with desk(Path(tmp) / 'source.sqlite3') as call:
            keys = seed(call)
            if args.workflow == 'example':
                packet = call(f'/layers/{keys[-1]}/packet')
                print(json.dumps(packet, ensure_ascii=False, indent=2))
                return
            for name in FLOWS if args.workflow == 'all' else (args.workflow,):
                verify_flow(name, call, *keys, Path(tmp) / f'{name}.sqlite3')
                print(f'完成 {name}')


if __name__ == '__main__':
    main()
