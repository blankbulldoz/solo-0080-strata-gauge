"""Run repeatable storage handoffs against a disposable loopback service."""
import argparse
import hashlib
import re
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


def pat(byte):
    """A full 512-byte data block filled with one hex byte pair."""
    return byte * 512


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


def rebase_scene(call):
    """Build one repository set showing zero-data, explicit zero, holes and overrides.

    原封存卷 source 挂在旧基底 old_base 上；new_parent 是同几何的修订基底，
    在若干地址与原卷读面一致（可继承）、被修订（须重存）或撞上原卷空洞
    （冲突，须决定显式清零或取消）。
    """
    old_draft = call('/drafts', {'label': '换底演练 · 旧基底', 'blocks': 16}, 201)
    old_base = close(call, change(call, old_draft,
                                  data(0, pat('11')), data(1, pat('11')),
                                  data(4, pat('33')), data(5, pat('33')),
                                  data(12, pat('99')), data(13, pat('99'))))
    source_draft = call('/drafts', {'label': '换底演练 · 原封存卷', 'parent': old_base}, 201)
    source = close(call, change(call, source_draft,
                                data(0, ZERO), {'kind': 'zero', 'start': 2, 'count': 2},
                                data(6, pat('22')), data(7, pat('22')),
                                data(8, pat('44')), data(9, ZERO)))
    new_draft = call('/drafts', {'label': '换底演练 · 修订新基底', 'blocks': 16}, 201)
    new_parent = close(call, change(call, new_draft,
                                   data(0, ZERO), data(1, pat('11')),
                                   data(2, pat('55')), data(3, pat('55')),
                                   data(4, pat('33')), data(5, pat('66')),
                                   data(8, pat('44')), data(10, pat('88')),
                                   {'kind': 'zero', 'start': 9, 'count': 1},
                                   {'kind': 'zero', 'start': 11, 'count': 1},
                                   data(12, pat('99')), data(13, pat('aa')),
                                   data(14, ZERO)))
    return {'old': old_base, 'source': source, 'parent': new_parent}


def repository_fingerprint(call):
    """Content fingerprint of the whole volume store via the real HTTP API."""
    inventory = call('/inventory')
    parts = [json.dumps(inventory, sort_keys=True, ensure_ascii=False)]
    for layer in inventory['layers']:
        packet = call(f"/layers/{layer['id']}/packet")
        parts.append(json.dumps(packet, sort_keys=True, ensure_ascii=False))
    digest = hashlib.sha256('\n'.join(parts).encode('utf-8')).hexdigest()
    return digest, inventory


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
    elif name == 'rebase-layer':
        # 换底演练使用独立卷仓，便于把“取消后仓仓原样”核对到内容指纹。
        with desk(destination) as repo:
            scene = rebase_scene(repo)
            old_base, source, new_parent = scene['old'], scene['source'], scene['parent']

            # 同一组卷同时呈现：同值全零数据（块 0、9，类型仍为 data）、
            # 显式清零（块 2-3）、空洞（块 10、11、14、15）、非零覆写（块 6-8）。
            source_rows = repo(f'/layers/{source}/read?start=0&count=16')['rows']
            golden_source = [
                (0, 'data', source, ZERO), (1, 'data', old_base, pat('11')),
                (2, 'zero', source, ZERO), (3, 'zero', source, ZERO),
                (4, 'data', old_base, pat('33')), (5, 'data', old_base, pat('33')),
                (6, 'data', source, pat('22')), (7, 'data', source, pat('22')),
                (8, 'data', source, pat('44')), (9, 'data', source, ZERO),
                (10, 'hole', None, ZERO), (11, 'hole', None, ZERO),
                (12, 'data', old_base, pat('99')), (13, 'data', old_base, pat('99')),
                (14, 'hole', None, ZERO), (15, 'hole', None, ZERO)]
            assert [(r['lba'], r['kind'], r['source'], r['hex']) for r in source_rows] == golden_source
            assert repo(f'/layers/{source}/map')['counts'] == {'data': 10, 'zero': 2, 'hole': 4}
            # 新父层在块 9 放的是显式清零，正好考验“全零数据”的类型不可被字节值推断。
            assert repo(f'/layers/{new_parent}/read?start=9&count=1')['rows'][0] == {
                'lba': 9, 'kind': 'zero', 'source': new_parent, 'hex': ZERO}

            # 输入约束：几何不一致拒绝；未知原层或新父层 404。
            odd_draft = repo('/drafts', {'label': '换底异几何', 'blocks': 8}, 201)
            odd_layer = close(repo, odd_draft)
            repo('/rebase/preview', {'source': source, 'parent': odd_layer}, 400)
            repo('/rebase/preview', {'source': 'f' * 64, 'parent': new_parent}, 404)
            repo('/rebase/preview', {'source': source, 'parent': 'f' * 64}, 404)

            before_fp, before_inventory = repository_fingerprint(repo)

            preview = repo('/rebase/preview', {'source': source, 'parent': new_parent})
            pid = preview['preview_id']
            assert re.fullmatch(r'[0-9a-f]{64}', pid)
            assert preview['totals'] == {
                'addresses': 16, 'inherit': 5, 'store_data': 5, 'store_zero': 2,
                'keep_hole': 1, 'conflict': 3, 'child_data': 5, 'child_zero': 5,
                'child_marks': 10}
            assert preview['conflicts']['addresses'] == [10, 11, 14]
            assert sum(run['count'] for run in preview['intervals']) == 16
            actions = {(run['start'], run['count']): run['action']
                       for run in preview['intervals']}
            assert actions[(2, 2)] == 'store-zero'
            assert actions[(6, 2)] == 'store-data'
            assert actions[(9, 1)] == 'store-data'
            assert actions[(10, 1)] == 'conflict'
            assert actions[(11, 1)] == 'conflict'
            assert actions[(14, 1)] == 'conflict'
            assert actions[(15, 1)] == 'keep-hole'
            planned_lbas = [mark['lba'] for mark in preview['child_marks']]
            assert planned_lbas == [2, 3, 5, 6, 7, 9, 10, 11, 13, 14]

            # 有冲突时不能跳过决定盲目确认；伪造审签单号同样拒绝。
            repo('/rebase/commit', {'source': source, 'parent': new_parent,
                                    'preview_id': pid, 'decision': 'confirm'}, 409)
            repo('/rebase/commit', {'source': source, 'parent': new_parent,
                                    'preview_id': '0' * 64,
                                    'decision': 'accept-zero'}, 409)

            # 取消换底：拿到取消回执，卷仓内容指纹与目录逐字节不变。
            cancelled = repo('/rebase/commit', {'source': source, 'parent': new_parent,
                                                'preview_id': pid, 'decision': 'cancel'})
            assert cancelled == {'cancelled': True, 'source': source, 'parent': new_parent,
                                 'preview_id': pid, 'conflict_count': 3,
                                 'conflict_addresses': [10, 11, 14]}
            after_fp, after_inventory = repository_fingerprint(repo)
            assert after_fp == before_fp
            assert [layer['id'] for layer in after_inventory['layers']] == \
                   [layer['id'] for layer in before_inventory['layers']]

            # 接受显式清零并审签确认：生成挂在新父层下的封存子层。
            committed = repo('/rebase/commit', {'source': source, 'parent': new_parent,
                                               'preview_id': pid,
                                               'decision': 'accept-zero'})
            child = committed['id']
            assert committed['added'] is True and committed['marks'] == 10
            again = repo('/rebase/commit', {'source': source, 'parent': new_parent,
                                            'preview_id': pid,
                                            'decision': 'accept-zero'})
            assert again['id'] == child and again['added'] is False and again['marks'] == 10

            # 预览的实际覆写数 == 发布后来源图顶层拥有数 == 交接包顶层覆盖项数。
            child_map = repo(f'/layers/{child}/map')
            assert child_map['chain'] == [child, new_parent]
            assert child_map['volume']['parent'] == new_parent
            assert child_map['counts'] == {'data': 10, 'zero': 5, 'hole': 1}
            assert child_map['own'] == {'data': 5, 'zero': 5}
            assert child_map['own']['data'] + child_map['own']['zero'] == \
                preview['totals']['child_marks'] == committed['marks'] == 10
            packet = repo(f'/layers/{child}/packet')
            tip_marks = packet['layers'][-1]['marks']
            assert [mark['lba'] for mark in tip_marks] == planned_lbas
            assert len(tip_marks) == 10

            # 逐地址核对读值与覆盖类型：非冲突地址原样维持，来源身份允许改变；
            # 三个冲突地址按审签决定由空洞转为子层显式清零。
            child_rows = repo(f'/layers/{child}/read?start=0&count=16')['rows']
            golden_child = [
                (0, 'data', new_parent, ZERO), (1, 'data', new_parent, pat('11')),
                (2, 'zero', child, ZERO), (3, 'zero', child, ZERO),
                (4, 'data', new_parent, pat('33')), (5, 'data', child, pat('33')),
                (6, 'data', child, pat('22')), (7, 'data', child, pat('22')),
                (8, 'data', new_parent, pat('44')), (9, 'data', child, ZERO),
                (10, 'zero', child, ZERO), (11, 'zero', child, ZERO),
                (12, 'data', new_parent, pat('99')), (13, 'data', child, pat('99')),
                (14, 'zero', child, ZERO), (15, 'hole', None, ZERO)]
            assert [(r['lba'], r['kind'], r['source'], r['hex']) for r in child_rows] == golden_child
            assert [r['hex'] for r in child_rows] == [r['hex'] for r in source_rows]
            # 块 9：原卷是全零“数据”，新父层是显式清零；子层必须另存全零数据，
            # 不能被新父层的清零顶替而改变覆盖类型。
            trace9 = repo(f'/layers/{child}/trace?lba=9')
            assert trace9['winner'] == child and trace9['kind'] == 'data'
            assert trace9['steps'] == [{'source': child, 'kind': 'data'}]
            # 块 0 的同值全零数据可从新父层继承，子层不另存，来源身份改挂新父层。
            trace0 = repo(f'/layers/{child}/trace?lba=0')
            assert trace0 == {'lba': 0,
                              'steps': [{'source': child, 'kind': 'inherit'},
                                        {'source': new_parent, 'kind': 'data'}],
                              'winner': new_parent, 'kind': 'data'}
            # 块 15 两侧皆空洞，换底后仍是未分配。
            trace15 = repo(f'/layers/{child}/trace?lba=15')
            assert trace15['winner'] is None and trace15['kind'] == 'hole'

            # 既有层完全未被改写：原封存卷读面不变，旧基底计量不变。
            assert repo(f'/layers/{source}/read?start=0&count=16')['rows'] == source_rows
            assert repo(f'/layers/{old_base}/map')['counts'] == {'data': 6, 'zero': 0, 'hole': 10}


FLOWS = ('new-draft', 'fork-draft', 'edit-draft', 'read-range', 'map-volume', 'seal-layer', 'compare-layers',
         'flatten-layer', 'trace-block', 'export-chain', 'verify-chain', 'receive-chain', 'abandon-draft',
         'rebase-layer')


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
