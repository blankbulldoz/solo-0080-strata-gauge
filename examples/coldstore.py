"""演示冷库布局规划：共同基底分叉的预算边界，以及共享深链加遮蔽链的混合布局。"""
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

ZERO = '00' * 512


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


def zero(start, count):
    return {'kind': 'zero', 'start': start, 'count': count}


def seal(call, label, ops, blocks=None, parent=None):
    body = {'label': label, 'parent': parent} if parent else {'label': label, 'blocks': blocks}
    draft = call('/drafts', body, 201)
    if ops:
        draft = call(f"/drafts/{draft['id']}/edit", {'revision': draft['revision'], 'ops': ops})
    return call(f"/drafts/{draft['id']}/seal", {'revision': draft['revision']})['sealed']


def snapshot(call, key, blocks):
    rows = call(f'/layers/{key}/read?start=0&count={blocks}')['rows']
    return [(row['kind'], row['hex']) for row in rows]


def shared_base(call, tmp):
    """4 块共同基底都存数据，两条分支各改一个不同块：预算 3360 可恢复两卷，3359 报最低用量。"""
    base = seal(call, '冷库 · 共同基底', [data(0, '11' * 512), data(1, '22' * 512),
                                        data(2, '33' * 512), data(3, '44' * 512)], blocks=4)
    top_a = seal(call, '冷库 · 分支一', [data(1, 'aa' * 512)], parent=base)
    top_b = seal(call, '冷库 · 分支二', [data(2, 'bb' * 512)], parent=base)
    tips = [top_a, top_b]
    call('/layout/plan', {'tips': [top_a, top_a], 'budget': 3360}, 400)
    call('/layout/plan', {'tips': [f'{i:064x}' for i in range(13)], 'budget': 3360}, 400)
    call('/layout/plan', {'tips': [top_a, 'ff' * 32], 'budget': 3360}, 404)

    plan = call('/layout/plan', {'tips': tips, 'budget': 3360})
    assert plan['fits'] and plan['total'] == 3360 and plan['deficit'] == 0
    assert plan['composition'] == {'summaries': 3, 'marks': 6, 'data': 6,
                                   'summary_bytes': 192, 'mark_bytes': 96, 'data_bytes': 3072}
    assert [v['layout'] for v in plan['volumes']] == ['chain', 'chain']
    assert [v['recovered'] for v in plan['volumes']] == tips
    print('预算 3360：两卷都保留祖先链，共享基底只计一次，共 3360 字节。')

    tight = call('/layout/plan', {'tips': tips, 'budget': 3359})
    assert not tight['fits'] and tight['total'] == 3360 and tight['deficit'] == 1
    assert tight['composition'] == plan['composition']
    part = tight['composition']
    print(f"预算 3359 不足：最低所需 {tight['total']} 字节 = 摘要 {part['summaries']}×64"
          f" + 覆盖 {part['marks']}×16 + 数据 {part['data']}×512"
          f"（{part['summary_bytes']} + {part['mark_bytes']} + {part['data_bytes']}）。")

    call('/layout/bundle', {'tips': tips, 'budget': 3359}, 409)
    bundle = call('/layout/bundle', {'tips': tips, 'budget': 3360})
    assert len(bundle['layers']) == 3 and [v['layout'] for v in bundle['volumes']] == ['chain', 'chain']
    broken = deepcopy(bundle)
    broken['layers'][0]['marks'][0]['hex'] = ZERO

    empty = Path(tmp) / 'empty-base.sqlite3'
    with desk(empty) as receiver:
        assert receiver('/layout/verify', bundle)['layers'] == 3
        receiver('/layout/verify', broken, 400)
        receiver('/layout/receive', broken, 400)
        assert receiver('/inventory')['layers'] == []
        receipt = receiver('/layout/receive', bundle)
        assert receipt['added'] == 3
        mapping = {v['tip']: v['recovered'] for v in receipt['volumes']}
        assert mapping == {top_a: top_a, top_b: top_b}
        assert receiver('/layout/receive', bundle)['added'] == 0
        for tip in tips:
            assert snapshot(receiver, mapping[tip], 4) == snapshot(call, tip, 4)
        assert all(kind == 'data' for kind, _ in snapshot(receiver, mapping[top_a], 4))
        print('空卷仓恢复两卷：读值与零分类一致，原顶层标识即恢复卷。')
    with desk(empty) as restarted:
        assert snapshot(restarted, top_a, 4) == snapshot(call, top_a, 4)


def mixed_layout(call, tmp):
    """共享深链的两卷保留祖先链，祖先数据多被顶层遮住的独立链扁平封存。"""
    g0 = seal(call, '共享 · 基底', [data(0, '10' * 512), data(1, '11' * 512),
                                  data(2, '12' * 512), data(3, '13' * 512)], blocks=8)
    g1 = seal(call, '共享 · 其二', [data(4, '14' * 512), zero(5, 1)], parent=g0)
    g2 = seal(call, '共享 · 其三', [data(5, '15' * 512), data(6, ZERO)], parent=g1)
    g3 = seal(call, '共享 · 其四', [zero(0, 1)], parent=g2)
    s1 = seal(call, '共享 · 分支一', [data(1, 'a1' * 512)], parent=g3)
    s2 = seal(call, '共享 · 分支二', [data(2, 'b2' * 512)], parent=g3)
    m0 = seal(call, '独立 · 基底', [data(i, f'{0x70 + i:02x}' * 512) for i in range(8)], blocks=8)
    m1 = seal(call, '独立 · 遮蔽顶', [zero(0, 4), data(4, 'c4' * 512), data(5, 'c5' * 512)], parent=m0)
    tips = [s1, s2, m1]
    assert snapshot(call, s1, 8) == [('zero', ZERO), ('data', 'a1' * 512), ('data', '12' * 512),
                                     ('data', '13' * 512), ('data', '14' * 512), ('data', '15' * 512),
                                     ('data', ZERO), ('hole', ZERO)]
    assert snapshot(call, m1, 8) == [('zero', ZERO)] * 4 + [('data', 'c4' * 512), ('data', 'c5' * 512),
                                                            ('data', '76' * 512), ('data', '77' * 512)]

    plan = call('/layout/plan', {'tips': tips, 'budget': 7408})
    assert plan['fits'] and plan['total'] == 7408
    assert [v['layout'] for v in plan['volumes']] == ['chain', 'chain', 'flat']
    assert plan['composition'] == {'summaries': 7, 'marks': 19, 'data': 13,
                                   'summary_bytes': 448, 'mark_bytes': 304, 'data_bytes': 6656}
    reports = {v['tip']: v for v in plan['volumes']}
    assert (reports[s1]['chain_bytes'], reports[s1]['flat_bytes']) == (4576, 3248)
    assert (reports[m1]['chain_bytes'], reports[m1]['flat_bytes']) == (5472, 2240)
    flat_id = call(f'/layers/{m1}/flatten', {})['id']
    assert reports[m1]['recovered'] == flat_id != m1
    print('共享深链两卷保留祖先链（公共 4 层只计一次），独立遮蔽链扁平封存'
      f"（{reports[m1]['chain_bytes']} → {reports[m1]['flat_bytes']} 字节），共 7408 字节。")

    bundle = call('/layout/bundle', {'tips': tips, 'budget': 7408})
    assert len(bundle['layers']) == 7 and bundle['volumes'][2]['chain'] == [flat_id]
    empty = Path(tmp) / 'empty-mixed.sqlite3'
    with desk(empty) as receiver:
        receipt = receiver('/layout/receive', bundle)
        assert receipt['added'] == 7
        mapping = {v['tip']: v['recovered'] for v in receipt['volumes']}
        assert mapping == {s1: s1, s2: s2, m1: flat_id}
        receiver(f'/layers/{m1}/map', status=404)
        for tip in tips:
            assert snapshot(receiver, mapping[tip], 8) == snapshot(call, tip, 8)
        rows = receiver(f"/layers/{mapping[s1]}/read?start=0&count=8")['rows']
        kinds = {row['lba']: row['kind'] for row in rows}
        assert kinds[0] == 'zero' and kinds[6] == 'data' and kinds[7] == 'hole'
        assert rows[6]['hex'] == ZERO
        print('空卷仓恢复三卷：读值与三种零（显式清零、全零数据、未分配）一致，'
              '遮蔽顶原标识不在仓内，凭映射找到扁平恢复卷。')


FLOWS = {'shared-base': shared_base, 'mixed-layout': mixed_layout}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workflow', choices=('all', *FLOWS))
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        with desk(Path(tmp) / 'source.sqlite3') as call:
            for name in FLOWS if args.workflow == 'all' else (args.workflow,):
                FLOWS[name](call, Path(tmp))
                print(f'完成 {name}')


if __name__ == '__main__':
    main()
