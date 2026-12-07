"""Run repeatable storage handoffs against a disposable loopback service."""
import argparse
import os
import subprocess
import sys
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from stratagauge.projection.reader import block_report as projection_block
from stratagauge.projection.reader import load_projection
from stratagauge.web.server import make_server

NORTH = Path(__file__).with_name('north-lane.json')
SEGMENT_SAMPLE = Path(__file__).with_name('north-segment-4096.json')
PROJECT_ROOT = Path(__file__).resolve().parents[1]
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


def offline_cli(*args):
    """Run the packaged offline reader against an artifact file (no warehouse)."""
    env = dict(os.environ)
    env['PYTHONPATH'] = str(PROJECT_ROOT) + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    return subprocess.run([sys.executable, '-m', 'stratagauge', 'project', *args],
                          cwd=str(PROJECT_ROOT), env=env, capture_output=True, text=True, timeout=30)


def run_segment_projection(_source_call, top, destination):
    """Cut a North-Lane segment and re-read its last target block from the artifact alone."""
    lane_packet = json.loads(NORTH.read_text(encoding='utf-8'))
    artifact_dir = destination.parent
    big_path = artifact_dir / 'north-segment-s1-n11-b4096.json'
    small_path = artifact_dir / 'north-segment-s1-n9-b1024.json'
    compact_path = artifact_dir / 'north-segment-s5-n4-b4096.json'
    tampered_path = artifact_dir / 'north-segment-tampered.json'

    with desk(destination.with_name('segment-north.sqlite3')) as lane:
        # 北线样例包仍走现有核验/接收路径，接收 3 层后再从顶层截段。
        received = lane('/packets/receive', lane_packet)
        assert received['added'] == 3 and received['tip'] == top
        tip = received['tip']

        # 输入约束：未知层、越界起点/长度、不支持的目标块长、多余字段。
        lane('/layers/' + 'f' * 64 + '/projection',
             {'start': 0, 'length': 1, 'block_size': 1024}, 404)
        lane(f'/layers/{tip}/projection', {'start': 12, 'length': 1, 'block_size': 4096}, 400)
        lane(f'/layers/{tip}/projection', {'start': 11, 'length': 2, 'block_size': 1024}, 400)
        lane(f'/layers/{tip}/projection', {'start': 1, 'length': 11, 'block_size': 512}, 400)
        lane(f'/layers/{tip}/projection', {'start': 1, 'length': 11, 'block_size': 2048}, 400)
        lane(f'/layers/{tip}/projection', {'start': 1, 'length': 11}, 400)
        lane(f'/layers/{tip}/projection',
             {'start': 1, 'length': 11, 'block_size': 4096, 'extra': 1}, 400)
        # 投影产物不是层链交接包，不能混入现有 packets 核验入口。
        lane('/packets/verify', {'format': 'stratagauge-segment'}, 400)

        # 旗舰段：源块 1..11（起点字节 512，切在 4096 目标网格中间；
        # 有效 11*512=5632 字节，末尾同样切在目标块中间），目标块 4096。
        big = lane(f'/layers/{tip}/projection',
                   {'start': 1, 'length': 11, 'block_size': 4096})
        big_get = lane(f'/layers/{tip}/projection?start=1&length=11&block_size=4096')
        assert big_get['digest'] == big['digest']
        big_path.write_text(json.dumps(big, ensure_ascii=False, indent=2), encoding='utf-8')
        # 与仓内同一解析规则的区间读值逐字节核对有效前缀。
        rows = lane(f'/layers/{tip}/read?start=1&count=11')['rows']
        assert [r['lba'] for r in rows] == list(range(1, 12))
        assert big['image'][:11 * 1024] == ''.join(r['hex'] for r in rows)
        assert big['selection'] == {'start_lba': 1, 'length_blocks': 11,
                                    'start_byte': 512, 'valid_bytes': 5632}
        assert (big['valid_length'], big['image_bytes'], big['padding_bytes'],
                big['target']) == (5632, 8192, 2560, {'block_bytes': 4096, 'blocks': 2})
        # 仓内生成的产物与随仓样例逐字段一致（格式被固定下来）。
        assert big == json.loads(SEGMENT_SAMPLE.read_text(encoding='utf-8'))

        # 1024 目标块变体：起点与末尾都切在目标块网格中间。
        small = lane(f'/layers/{tip}/projection',
                     {'start': 1, 'length': 9, 'block_size': 1024})
        small_path.write_text(json.dumps(small, ensure_ascii=False, indent=2), encoding='utf-8')
        assert (small['valid_length'], small['image_bytes'], small['padding_bytes'],
                small['target']['blocks']) == (4608, 5120, 512, 5)

        # 紧凑段：唯一一个 4096 块同时含原数据、空洞与补零，验证数据完整读回。
        compact = lane(f'/layers/{tip}/projection',
                       {'start': 5, 'length': 4, 'block_size': 4096})
        compact_path.write_text(json.dumps(compact, ensure_ascii=False, indent=2), encoding='utf-8')
        assert (compact['valid_length'], compact['padding_bytes']) == (2048, 2048)

    # 以下只使用投影产物文件：不打开卷仓、不访问 HTTP 服务。
    verify_proc = offline_cli('verify', str(big_path))
    assert verify_proc.returncode == 0, verify_proc.stderr
    verified = json.loads(verify_proc.stdout)
    assert verified['digest_ok'] is True and verified['target']['blocks'] == 2

    read_proc = offline_cli('read', str(big_path), '--block', '-1')
    assert read_proc.returncode == 0, read_proc.stderr
    last = json.loads(read_proc.stdout)
    assert last['block'] == 1 and last['block_bytes'] == 4096
    assert last['valid_length'] == 5632
    assert last['valid_bytes_in_block'] == 1536 and last['padding_bytes_in_block'] == 2560
    assert last['all_zero'] is True and last['hex'] == ZERO * 8
    assert [(i['offset'], i['length'], i['kind'], i.get('source_start_lba'),
             i.get('source_count')) for i in last['intervals']] == [
        (0, 1536, 'hole', 9, 3), (1536, 2560, 'pad', None, None)]
    assert last['zero_origin'] == {'stored_zero_data': 0, 'explicit_zero': 0,
                                   'hole': 1536, 'padding': 2560}

    big_env = load_projection(big_path)
    first = projection_block(big_env, 0)
    assert [(i['offset'], i['length'], i['kind'], (i.get('source') or '')[:12],
             i.get('source_start_lba')) for i in first['intervals']] == [
        (0, 512, 'zero', top[:12], 1),
        (512, 512, 'data', '6d2c715bf4f0', 2),
        (1024, 2560, 'hole', '', 3),
        (3584, 512, 'data', top[:12], 8)]
    assert first['hex'][3584 * 2:] == OTHER
    assert first['zero_origin'] == {'stored_zero_data': 512, 'explicit_zero': 512,
                                    'hole': 2560, 'padding': 0}

    small_env = load_projection(small_path)
    last_small = projection_block(small_env, -1)
    assert (last_small['block'], last_small['valid_bytes_in_block'],
            last_small['padding_bytes_in_block']) == (4, 512, 512)
    assert [(i['kind'], i['length'], i.get('source_start_lba')) for i in last_small['intervals']] == [
        ('hole', 512, 9), ('pad', 512, None)]
    block3 = projection_block(small_env, 3)
    assert [(i['kind'], i['length']) for i in block3['intervals']] == [('hole', 512), ('data', 512)]
    assert block3['hex'][512 * 2:] == OTHER
    block0_small = projection_block(small_env, 0)
    assert block0_small['zero_origin']['stored_zero_data'] == 512
    assert block0_small['zero_origin']['explicit_zero'] == 512

    compact_env = load_projection(compact_path)
    only = projection_block(compact_env, 0)
    assert [(i['kind'], i['length']) for i in only['intervals']] == [
        ('hole', 1536), ('data', 512), ('pad', 2048)]
    assert only['hex'][1536 * 2:2048 * 2] == OTHER
    assert only['valid_bytes_in_block'] == 2048 and only['padding_bytes_in_block'] == 2048

    # 改动产物一个字节/字段后，离线核验必须拒绝。
    tampered = json.loads(big_path.read_text(encoding='utf-8'))
    tampered['selection']['valid_bytes'] = 1
    tampered_path.write_text(json.dumps(tampered), encoding='utf-8')
    bad = offline_cli('verify', str(tampered_path))
    assert bad.returncode == 2 and 'digest_mismatch' in bad.stderr
    bad_read = offline_cli('read', str(tampered_path), '--block', '-1')
    assert bad_read.returncode == 2

    print('  段投影演示：北线顶层 ' + top[:12] + ' · 截源块 [1,12) → 目标块 4096')
    print('  产物 ' + big_path.name + f"：{big['target']['blocks']} 块 × 4096 B，"
          f"原有效长度 {big['valid_length']} B，末尾补零 {big['padding_bytes']} B")
    print('  仅持产物离线复读最后块 #1：4096 B 全零；块内有效 1536 B（未分配空洞 lba 9-11）'
          ' + 补零 2560 B')
    print('  零来源核对（最后块）：显式清零 0 B · 全零数据 0 B · 空洞 1536 B · 补零 2560 B')
    print('  首块子区间：显式清零 lba1 512B / 全零数据 lba2 512B / 空洞 lba3-7 2560B /'
          ' 原数据 7c… lba8 512B，数据字节逐位读回')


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
    elif name == 'segment-projection':
        run_segment_projection(call, top, destination)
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
         'flatten-layer', 'segment-projection', 'trace-block', 'export-chain', 'verify-chain',
         'receive-chain', 'abandon-draft')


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
