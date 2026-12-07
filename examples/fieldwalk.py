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
        evidence = result['history']
        assert evidence['common_ancestor'] == baseline
        assert evidence['left_path'] == [] and evidence['right_path'] == [previous, top]
        assert evidence['records']['left'] == []
        right = {row['lba']: row['events'] for row in evidence['records']['right']}
        assert set(right) == {1, 8}
        assert right[1] == [{'lba': 1, 'layer': top, 'event': 'depart', 'source': top, 'kind': 'zero'}]
        # 块 8 在轮值前离开基底值，顶层又读回基底值：恢复后仍保留中间变化证据
        assert right[8] == [
            {'lba': 8, 'layer': previous, 'event': 'depart', 'source': previous, 'kind': 'data'},
            {'lba': 8, 'layer': top, 'event': 'return', 'source': top, 'kind': 'data'}]
        assert call(f'/layers/{previous}/trace?lba=8')['winner'] == previous
        assert call(f'/layers/{top}/trace?lba=8')['winner'] == top
        # 只有来源变化、字节始终一样的块不产生历史事件，但原有 source 分类仍可用
        same_bytes = close(call, change(call, call('/drafts', {'parent': baseline, 'label': '同字节覆写'}, 201), data(0, DATA)))
        drifted = call('/compare', {'left': baseline, 'right': same_bytes, 'start': 0, 'count': 1})
        assert drifted['counts'] == {'bytes': 0, 'source': 1, 'same': 0}
        assert drifted['history']['records'] == {'left': [], 'right': []}
        assert drifted['history']['common_ancestor'] == baseline
        # 没有共同祖先时明确呈现，原有读值分类照常给出
        rootless = close(call, change(call, call('/drafts', {'blocks': 12, 'label': '独立根卷'}, 201), data(0, OTHER)))
        apart = call('/compare', {'left': top, 'right': rootless, 'start': 0, 'count': 4})
        assert apart['history'] == {'common_ancestor': None, 'left_path': [], 'right_path': [], 'records': []}
        assert sum(apart['counts'].values()) == 4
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
    elif name == 'abandon-draft':
        new = call('/drafts', {'parent': top, 'label': '放弃演练'}, 201)
        path = f"/drafts/{new['id']}"
        new = change(call, new, data(3, OTHER))
        call(path + '/abandon', {'revision': 0}, 409)
        assert call(path + '/abandon', {'revision': new['revision']})['state'] == 'abandoned'
        call(path + '/read?start=3&count=1', status=409)
        assert call(final + '/trace?lba=3')['kind'] == 'hole'


FLOWS = ('new-draft', 'fork-draft', 'edit-draft', 'read-range', 'map-volume', 'seal-layer', 'compare-layers',
         'flatten-layer', 'trace-block', 'export-chain', 'verify-chain', 'receive-chain', 'abandon-draft')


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
