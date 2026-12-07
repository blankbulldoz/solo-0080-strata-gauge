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

        # 演练与服务同进程：保留服务对象，以便读取卷仓的可观察查询记录。
        call.server = server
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


def show_queries(title, records):
    print(f'    查询记录 · {title}：{len(records)} 次覆盖窗口读取')
    for query in records:
        print(f'      - {query.table:<10} owner={query.owner[:12]} '
              f'window=[{query.start},{query.stop}) returned={query.returned}')


def descriptor_table(report):
    """把来源图的压缩区间展开成 lba -> {source, kind}，供三入口对账。"""
    table = {}
    for run in report['runs']:
        for lba in range(run['start'], run['start'] + run['count']):
            table[lba] = {'source': run['source'], 'kind': run['kind']}
    return table


def check_shared_entries(call, kind, key, chain, probes, label):
    """同一卷上的 map / read / trace 必须由共享判断给出一致的来源与类型。"""
    base = f'/{kind}/{key}'
    report = call(base + '/map')
    assert report['chain'] == chain, (label, report['chain'], chain)
    mapped = descriptor_table(report)
    rows = call(base + '/read?start=0&count=12')['rows']
    read_desc = {row['lba']: {'source': row['source'], 'kind': row['kind']} for row in rows}
    assert read_desc == mapped, (label, read_desc, mapped)
    for lba in probes:
        traced = call(base + f'/trace?lba={lba}')
        expected = mapped[lba]
        assert (traced['winner'], traced['kind']) == (expected['source'], expected['kind']), \
            (label, lba, traced, expected)
        assert [step['source'] for step in traced['steps']] == chain[:len(traced['steps'])]
        if expected['kind'] == 'hole':
            assert traced['winner'] is None and traced['kind'] == 'hole'
            assert all(step['kind'] == 'inherit' for step in traced['steps'])
        else:
            assert traced['steps'][-1] == expected
    return report, mapped


def shared_rules_walk(call, baseline, previous, top):
    """北线三层链 + 工作层覆写后恢复继承：说明三个入口共享的规则与取数窗口。"""
    log = call.server.database.query_log
    north_chain = [top, previous, baseline]

    print('  北线：lba0/1/8 在基底，lba2 为轮值前存放的全零数据、lba8 被改写，')
    print('        轮值后 lba1 显式清零、lba8 再改回 OTHER；lba3 等地址未分配。')
    _, mapped = check_shared_entries(call, 'layers', top, north_chain, (0, 1, 2, 3, 8), '北线')
    assert mapped[0] == {'source': baseline, 'kind': 'data'}
    assert mapped[1] == {'source': top, 'kind': 'zero'}
    assert mapped[2] == {'source': previous, 'kind': 'data'}   # 全零字节仍是 data
    assert mapped[3] == {'source': None, 'kind': 'hole'}
    assert mapped[8] == {'source': top, 'kind': 'data'}
    north_rows = {row['lba']: row for row in call(f'/layers/{top}/read?start=0&count=12')['rows']}
    assert (north_rows[0]['hex'], north_rows[1]['hex'], north_rows[2]['hex'],
            north_rows[3]['hex'], north_rows[8]['hex']) == (DATA, ZERO, ZERO, ZERO, OTHER)

    log.reset()
    call(f'/layers/{top}/map')
    map_qs = log.snapshot()
    show_queries('来源图 · 整卷窗口', map_qs)
    assert [query.shape()[:4] for query in map_qs] == [
        ('layer_mark', top, 0, 12), ('layer_mark', previous, 0, 12), ('layer_mark', baseline, 0, 12)]
    assert len(map_qs) == len(north_chain) == 3  # 12 块的整卷图只有 3 次层窗口查询

    log.reset()
    call(f'/layers/{top}/read?start=1&count=3')
    read_qs = log.snapshot()
    show_queries('区间读 · 窗口 [1,4)', read_qs)
    assert [query.shape()[:4] for query in read_qs] == [
        ('layer_mark', top, 1, 4), ('layer_mark', previous, 1, 4), ('layer_mark', baseline, 1, 4)]

    log.reset()
    traced2 = call(f'/layers/{top}/trace?lba=2')
    trace2_qs = log.snapshot()
    show_queries('单点追查 · lba=2 首次命中轮值前的全零数据', trace2_qs)
    assert [query.shape() for query in trace2_qs] == [
        ('layer_mark', top, 2, 3, 0), ('layer_mark', previous, 2, 3, 1)]
    assert traced2 == {'lba': 2, 'steps': [
        {'source': top, 'kind': 'inherit'}, {'source': previous, 'kind': 'data'}],
        'winner': previous, 'kind': 'data'}

    log.reset()
    call(f'/layers/{top}/trace?lba=3')
    trace3_qs = log.snapshot()
    show_queries('单点追查 · lba=3 穿透全部层仍未分配', trace3_qs)
    assert [query.shape() for query in trace3_qs] == [
        ('layer_mark', top, 3, 4, 0), ('layer_mark', previous, 3, 4, 0),
        ('layer_mark', baseline, 3, 4, 0)]

    log.reset()
    call(f'/layers/{top}/trace?lba=1')
    trace1_qs = log.snapshot()
    show_queries('单点追查 · lba=1 顶层显式清零即终止', trace1_qs)
    assert [query.shape() for query in trace1_qs] == [('layer_mark', top, 1, 2, 1)]

    print('  覆写再继承卷：从北线顶层派生工作层，先覆写 lba=2 数据、对 lba=3 显式清零。')
    work = call('/drafts', {'label': '共享规则 · 覆写再继承', 'parent': top}, 201)
    wid = work['id']
    work = change(call, work, data(2, OTHER))
    work = change(call, work, {'kind': 'zero', 'start': 3, 'count': 1})
    draft_chain = [wid, top, previous, baseline]

    log.reset()
    draft_map = call(f'/drafts/{wid}/map')
    draft_map_qs = log.snapshot()
    show_queries('覆写态来源图 · 工作层在前的四层整卷窗', draft_map_qs)
    assert draft_map['chain'] == draft_chain
    assert draft_map['own'] == {'data': 1, 'zero': 1}
    assert [query.shape()[:4] for query in draft_map_qs] == [
        ('draft_mark', wid, 0, 12), ('layer_mark', top, 0, 12),
        ('layer_mark', previous, 0, 12), ('layer_mark', baseline, 0, 12)]

    _, over_mapped = check_shared_entries(call, 'drafts', wid, draft_chain, (2, 3), '覆写态')
    assert over_mapped[2] == {'source': wid, 'kind': 'data'}
    assert over_mapped[3] == {'source': wid, 'kind': 'zero'}
    over_row2 = call(f'/drafts/{wid}/read?start=2&count=1')['rows'][0]
    assert (over_row2['kind'], over_row2['source'], over_row2['hex']) == ('data', wid, OTHER)
    over_trace3 = call(f'/drafts/{wid}/trace?lba=3')
    assert over_trace3 == {'lba': 3, 'steps': [{'source': wid, 'kind': 'zero'}],
                           'winner': wid, 'kind': 'zero'}

    log.reset()
    over_trace2 = call(f'/drafts/{wid}/trace?lba=2')
    over_trace2_qs = log.snapshot()
    show_queries('覆写态单点追查 · lba=2 工作层点窗一次命中', over_trace2_qs)
    assert (over_trace2['winner'], over_trace2['kind']) == (wid, 'data')
    assert [query.shape() for query in over_trace2_qs] == [('draft_mark', wid, 2, 3, 1)]

    print('  恢复继承：对 lba=2、lba=3 提交 inherit，删除工作层覆写后再核对三个入口。')
    work = change(call, work, {'kind': 'inherit', 'start': 2, 'count': 1},
                  {'kind': 'inherit', 'start': 3, 'count': 1})

    _, restored = check_shared_entries(call, 'drafts', wid, draft_chain, (0, 1, 2, 3, 8), '恢复态')
    assert restored[2] == {'source': previous, 'kind': 'data'}
    assert restored[3] == {'source': None, 'kind': 'hole'}
    restored_row2 = call(f'/drafts/{wid}/read?start=2&count=1')['rows'][0]
    assert (restored_row2['kind'], restored_row2['source'], restored_row2['hex']) == \
        ('data', previous, ZERO)
    restored_trace2 = call(f'/drafts/{wid}/trace?lba=2')
    assert restored_trace2 == {'lba': 2, 'steps': [
        {'source': wid, 'kind': 'inherit'}, {'source': top, 'kind': 'inherit'},
        {'source': previous, 'kind': 'data'}], 'winner': previous, 'kind': 'data'}
    restored_trace3 = call(f'/drafts/{wid}/trace?lba=3')
    assert (restored_trace3['winner'], restored_trace3['kind']) == (None, 'hole')
    assert [step['kind'] for step in restored_trace3['steps']] == ['inherit'] * 4

    log.reset()
    call(f'/drafts/{wid}/trace?lba=2')
    restored_trace2_qs = log.snapshot()
    show_queries('恢复后单点追查 · lba=2 两个空点窗后在轮值前命中', restored_trace2_qs)
    assert [query.shape() for query in restored_trace2_qs] == [
        ('draft_mark', wid, 2, 3, 0), ('layer_mark', top, 2, 3, 0),
        ('layer_mark', previous, 2, 3, 1)]

    log.reset()
    call(f'/drafts/{wid}/read?start=2&count=2')
    restored_read_qs = log.snapshot()
    show_queries('恢复后区间读 · 窗口 [2,4) 每层按同一窗口取数', restored_read_qs)
    assert all((query.start, query.stop) == (2, 4) for query in restored_read_qs)
    assert [query.owner for query in restored_read_qs] == draft_chain

    print('  共享规则核对通过：map 连续区间、read 行与 trace 步骤对同一地址给出相同来源/类型；')
    print('  查询记录证明：来源图每源一次整卷窗（查询数=链深，不按地址拆链查询）；')
    print('  区间读每源一次 [start,start+count) 窗，单点追查每源一次 [lba,lba+1) 点窗且每窗至多一行，')
    print('  两种受限读取窗口各按需要取数，追查不会取回其它地址的覆盖负载。')


def verify_flow(name, call, baseline, previous, top, destination):
    root, middle, final = (f'/layers/{key}' for key in (baseline, previous, top))
    if name == 'shared-rules':
        return shared_rules_walk(call, baseline, previous, top)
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


FLOWS = ('new-draft', 'fork-draft', 'edit-draft', 'read-range', 'map-volume', 'seal-layer', 'compare-layers',
         'flatten-layer', 'trace-block', 'export-chain', 'verify-chain', 'receive-chain', 'abandon-draft',
         'shared-rules')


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
