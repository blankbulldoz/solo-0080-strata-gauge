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
ALPHA = 'a1' * 512
BETA = 'b2' * 512
GAMMA = 'c3' * 512
DELTA = 'd4' * 512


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


def merge_walk(call):
    """Two offline forks off a shared sealed layer, rejoined by a merge session."""
    # 共同祖先 R：块 0..11，块 1 为数据块，块 3 为显式清零。
    root = call('/drafts', {'label': '合并演练 · 共同祖先', 'blocks': 12}, 201)
    base = close(call, change(call, root, data(1, DATA), {'kind': 'zero', 'start': 3, 'count': 1}))

    # 左分支跨两层：A 先封存，L 再封存。
    draft_a = call('/drafts', {'label': '合并演练 · 左路首层', 'parent': base}, 201)
    draft_a = change(call, draft_a, data(0, ALPHA), data(1, BETA),
                     {'kind': 'zero', 'start': 6, 'count': 1})
    left_mid = close(call, draft_a)
    draft_l = call('/drafts', {'label': '合并演练 · 左路端点', 'parent': left_mid}, 201)
    # 块 1：中途写 BETA，端点又读回祖先值 DATA（同值重写，仍算左路碰过）。
    # 块 4：在草稿里写过又恢复继承，任何封存层都没有条目，不参与合并判断。
    draft_l = change(call, draft_l, data(1, DATA), data(4, GAMMA), data(5, ALPHA),
                     data(7, GAMMA), data(8, DELTA))
    draft_l = change(call, draft_l, {'kind': 'inherit', 'start': 4, 'count': 1})
    left = close(call, draft_l)

    # 右分支单层。
    draft_r = call('/drafts', {'label': '合并演练 · 右路端点', 'parent': base}, 201)
    draft_r = change(call, draft_r, data(0, BETA), data(2, BETA), data(5, ALPHA),
                     data(6, ZERO), {'kind': 'zero', 'start': 7, 'count': 1})
    right = close(call, draft_r)

    # 失败路径：无共同祖先、异几何、相同端点。
    stranger = close(call, call('/drafts', {'label': '异仓层', 'blocks': 12}, 201))
    call('/merges', {'label': '无共同祖先', 'left': left, 'right': stranger}, 400)
    other_geometry = close(call, call('/drafts', {'label': '异几何', 'blocks': 8}, 201))
    call('/merges', {'label': '异几何', 'left': left, 'right': other_geometry}, 400)
    call('/merges', {'label': '同端点', 'left': left, 'right': left}, 400)

    session = call('/merges', {'label': '两路回收', 'left': left, 'right': right}, 201)
    assert session['state'] == 'open' and session['base'] == base
    assert session['left_branch'] == [left, left_mid] and session['right_branch'] == [right]
    assert session['counts'] == {'touched': 7, 'pending': 3, 'resolved': 4, 'conflicts': 3}
    by_lba = {row['lba']: row for row in session['decisions']}
    preview = {row['lba']: row for row in session['addresses']}
    # 碰过判断：同值重写（块 1、块 5）保留条目，草稿撤掉的块 4 没有任何封存条目而缺席。
    assert set(by_lba) == {0, 1, 2, 5, 6, 7, 8}
    assert 4 not in by_lba and by_lba[1]['state'] == 'auto' and by_lba[5]['state'] == 'auto'
    # 待处理冲突：块 0 字节不同；块 6 字节同为零但类型不同（数据 vs 清零）；块 7 数据 vs 清零。
    assert [row['lba'] for row in session['decisions'] if row['state'] == 'pending'] == [0, 6, 7]
    assert (preview[6]['left']['kind'], preview[6]['right']['kind']) == ('zero', 'data')
    assert preview[6]['left']['hex'] == preview[6]['right']['hex'] == ZERO
    assert (preview[7]['left']['kind'], preview[7]['right']['kind']) == ('data', 'zero')
    # 单边采用：块 2 采右路，块 8 采左路。
    assert by_lba[2]['decided_side'] == 'right' and by_lba[8]['decided_side'] == 'left'

    # 未处理完不能发布；陈旧修订与非冲突地址都被拒绝。
    call(f"/merges/{session['id']}/publish", {'revision': session['revision']}, 409)
    call(f"/merges/{session['id']}/resolve",
         {'revision': session['revision'], 'start': 2, 'count': 1, 'side': 'right'}, 400)
    stale = session['revision']
    for lba, side in ((0, 'left'), (6, 'left'), (7, 'right')):
        session = call(f"/merges/{session['id']}/resolve",
                       {'revision': session['revision'], 'start': lba, 'count': 1, 'side': side})
    call(f"/merges/{session['id']}/resolve",
         {'revision': stale, 'start': 7, 'count': 1, 'side': 'left'}, 409)
    assert session['counts']['pending'] == 0
    published = call(f"/merges/{session['id']}/publish", {'revision': session['revision']})
    assert published['state'] == 'published'
    merged = published['published']['id']
    assert published['published'] == {'id': merged, 'added': True, 'marks': 7, 'parent': base}
    # 重复发布被拒，会话保持只读结论。
    call(f"/merges/{session['id']}/publish", {'revision': published['revision']}, 409)

    # 合并层以共同祖先为读父层，原读块、来源图、追查与交接均可核对。
    report = call(f'/layers/{merged}/map')
    assert report['chain'] == [merged, base]
    assert report['counts'] == {'data': 5, 'zero': 3, 'hole': 4}
    assert report['top_data_bytes'] == 5 * 512 and report['visible_data_bytes'] == 5 * 512
    rows = {row['lba']: row for row in call(f'/layers/{merged}/read?start=0&count=12')['rows']}
    # 冲突择侧结果。
    assert (rows[0]['kind'], rows[0]['source'], rows[0]['hex']) == ('data', merged, ALPHA)
    assert (rows[6]['kind'], rows[6]['source']) == ('zero', merged)
    assert (rows[7]['kind'], rows[7]['source'], rows[7]['hex']) == ('zero', merged, ZERO)
    # 自动合入与单边采用。
    assert (rows[1]['kind'], rows[1]['source'], rows[1]['hex']) == ('data', merged, DATA)
    assert (rows[2]['kind'], rows[2]['source'], rows[2]['hex']) == ('data', merged, BETA)
    assert (rows[8]['kind'], rows[8]['source'], rows[8]['hex']) == ('data', merged, DELTA)
    # 未碰过的地址沿共同祖先链继承；草稿撤掉的块 4 落到祖先的未分配零。
    assert (rows[3]['kind'], rows[3]['source']) == ('zero', base)
    assert rows[4]['kind'] == 'hole' and rows[4]['source'] is None
    assert [step['kind'] for step in call(f'/layers/{merged}/trace?lba=4')['steps']] == ['inherit', 'inherit']
    assert call(f'/layers/{merged}/trace?lba=0')['winner'] == merged
    # 分叉原层保持独立可读，可随时复核两侧的不同结论。
    assert call(f'/layers/{left}/read?start=7&count=1')['rows'][0]['kind'] == 'data'
    assert call(f'/layers/{right}/read?start=7&count=1')['rows'][0]['kind'] == 'zero'
    packet = call(f'/layers/{merged}/packet')
    assert [item['id'] for item in packet['layers']] == [base, merged] and packet['tip'] == merged
    # 合并会话在目录里留痕，重新打开仍是发布后的只读结论。
    assert any(item['id'] == session['id'] and item['state'] == 'published'
               for item in call('/inventory')['merges'])
    assert call(f"/merges/{session['id']}")['state'] == 'published'
    return session, merged


FLOWS = ('new-draft', 'fork-draft', 'edit-draft', 'read-range', 'map-volume', 'seal-layer', 'compare-layers',
         'flatten-layer', 'trace-block', 'export-chain', 'verify-chain', 'receive-chain', 'abandon-draft',
         'merge-branches')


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
                if name == 'merge-branches':
                    merge_walk(call)
                else:
                    verify_flow(name, call, *keys, Path(tmp) / f'{name}.sqlite3')
                print(f'完成 {name}')


if __name__ == '__main__':
    main()
