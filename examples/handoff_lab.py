"""轻量交接演练：两个卷仓演示共同基底 + 双分支后缀接收 + 缺口恢复。

经真实 HTTP 回环接口运行，场景与验收点：

1. 源仓构造两段共同基底 R→C，再从 C 分出分支甲（两层后缀 A1→TA）与分支乙（TB）。
2. 暖接收仓先用格式 1 完整包收共同基底 C（R、C 两层）。
3. 发送侧按接收仓目录声明的边界 C 生成格式 2 后缀包，计量省去的块负载与包体字节。
4. 暖仓轻量接收两个分支；重送同一份轻量包新增层数为 0；字节与来源逐块一致。
5. 冷接收仓直接收分支甲轻量包：因缺少边界 C 而失败，返回 ancestry_gap 缺口，
   目录不留半条新链；随后收格式 1 完整包恢复，读回同样的字节和来源，
   再收同一轻量包新增为 0。
6. 附加：只手工塞入边界 C 而缺祖先 R 的“部分祖先仓”，证明缺口指向 R，
   完整包可补齐恢复。

可直接运行：python3 -m examples.light_handoff
也由 examples.fieldwalk 的 incremental-handoff 工作流调用。
"""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from stratagauge.store.database import Database
from stratagauge.store.layer_table import Layers
from stratagauge.transfer.packet import verify_packet
from stratagauge.web.server import make_server

ROOT_PAYLOAD = '11' * 512
BASE_PAYLOAD = '22' * 512
A0_PAYLOAD = '33' * 512
A1_PAYLOAD = '44' * 512
B_PAYLOAD = '55' * 512
ZERO_DATA = '00' * 512
BLOCKS = 16


def data(lba, hex_value):
    return {'kind': 'data', 'lba': lba, 'hex': hex_value}


def zero_mark(start, count):
    return {'kind': 'zero', 'start': start, 'count': count}


class Client:
    def __init__(self, server):
        self.server = server

    @property
    def api(self):
        return f'http://127.0.0.1:{self.server.server_port}/api'

    def request(self, path, body=None):
        payload = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
        req = Request(self.api + path, payload, {'Content-Type': 'application/json'})
        try:
            response = urlopen(req, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def call(self, path, body=None, status=200):
        code, answer = self.request(path, body)
        assert code == status, (path, status, code, answer)
        return answer


@contextmanager
def desk(db_path):
    server = make_server(0, db_path)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Client(server)
    finally:
        server.shutdown()
        thread.join()


def seal_layer(client, label, ops, parent=None, blocks=None):
    body = {'label': label}
    if parent is None:
        body['blocks'] = blocks
    else:
        body['parent'] = parent
    draft = client.call('/drafts', body, 201)
    if ops:
        draft = client.call(f"/drafts/{draft['id']}/edit",
                            {'revision': draft['revision'], 'ops': list(ops)})
    return client.call(f"/drafts/{draft['id']}/seal",
                      {'revision': draft['revision']})['sealed']


class Reporter:
    def __init__(self, verbose):
        self.verbose = verbose
        self.checks = 0

    def say(self, text=''):
        if self.verbose:
            print(text, flush=True)

    def check(self, condition, label):
        assert condition, f'断言失败：{label}'
        self.checks += 1
        self.say(f'  ✓ {label}')


def run(verbose=True):
    rep = Reporter(verbose)
    rep.say('=== 层尺 · 轻量交接（格式 2 后缀）双仓演练 ===')
    evidence = {}
    with TemporaryDirectory(prefix='strata-light-') as tmp_name:
        tmp = Path(tmp_name)
        with desk(tmp / 'source.sqlite3') as src:
            # ---- 源仓：共同基底 R→C，再分两个分支 ----
            r = seal_layer(src, '共同基底 · 根层 R', [
                data(0, ROOT_PAYLOAD), zero_mark(2, 1), data(4, ROOT_PAYLOAD)], blocks=BLOCKS)
            c = seal_layer(src, '共同基底 · 基座 C', [
                data(3, BASE_PAYLOAD), data(4, ZERO_DATA), zero_mark(5, 1)], parent=r)
            a1 = seal_layer(src, '分支甲 · 一层 A1', [
                data(0, A0_PAYLOAD), zero_mark(2, 1), data(6, A0_PAYLOAD)], parent=c)
            ta = seal_layer(src, '分支甲 · 顶层 TA', [
                data(7, A1_PAYLOAD), zero_mark(1, 1)], parent=a1)
            tb = seal_layer(src, '分支乙 · 顶层 TB', [
                zero_mark(0, 1), data(2, B_PAYLOAD), data(9, B_PAYLOAD)], parent=c)
            evidence.update({'R': r, 'C': c, 'A1': a1, 'TA': ta, 'TB': tb})
            rep.say(f'源仓拓扑：R {r[:12]} → C {c[:12]}（共同基底）')
            rep.say(f'  分支甲：C → A1 {a1[:12]} → TA {ta[:12]}（两层后缀）')
            rep.say(f'  分支乙：C → TB {tb[:12]}（一层后缀）')

            # 源仓整卷读值留作跨仓比对基准
            ta_rows = src.call(f'/layers/{ta}/read?start=0&count={BLOCKS}')['rows']
            tb_rows = src.call(f'/layers/{tb}/read?start=0&count={BLOCKS}')['rows']
            ta_map = src.call(f'/layers/{ta}/map')
            tb_map = src.call(f'/layers/{tb}/map')

            # ---- 暖接收仓：先收共同基底完整包 ----
            with desk(tmp / 'warm.sqlite3') as warm:
                full_c = src.call(f'/layers/{c}/packet')
                rep.check(full_c['version'] == 1 and [item['id'] for item in full_c['layers']] == [r, c],
                          '共同基底导出为格式 1 完整包 [R, C]')
                received_c = warm.call('/packets/receive', full_c)
                rep.check(received_c['added'] == 2 and received_c['tip'] == c,
                          f'暖仓接收共同基底完整包，新增 {received_c["added"]} 层')
                warm_ids = {layer['id'] for layer in warm.call('/inventory')['layers']}
                rep.check(warm_ids == {r, c}, '暖仓目录恰好持有 R、C 两层（接收仓声明）')

                # ---- 发送侧：按声明边界 C 规划分支甲轻量包 ----
                plan_a = src.call('/packets/plan', {'tip': ta, 'base': c})
                packet_a, save_a = plan_a['packet'], plan_a['savings']
                rep.check(packet_a['version'] == 2 and packet_a['base'] == c,
                          '分支甲轻量包为格式 2 且省略边界指向 C')
                rep.check([item['id'] for item in packet_a['layers']] == [a1, ta]
                          and packet_a['layers'][0]['parent'] == c,
                          '后缀恰好是 C 之后的 [A1, TA]，跨边界父边为 C')
                rep.check((save_a['omitted_layers'], save_a['sent_layers']) == (2, 2),
                          f'计量：省略 {save_a["omitted_layers"]} 层、发送 {save_a["sent_layers"]} 层')
                rep.check(save_a['saved_data_blocks'] == 4 and save_a['saved_block_bytes'] == 2048,
                          f'省下基底块负载 {save_a["saved_data_blocks"]} 块 / {save_a["saved_block_bytes"]} 字节')
                rep.check(save_a['sent_data_blocks'] == 3 and save_a['sent_block_bytes'] == 1536,
                          f'后缀实际块负载 {save_a["sent_data_blocks"]} 块 / {save_a["sent_block_bytes"]} 字节')
                rep.check(save_a['full_packet_bytes'] > save_a['suffix_packet_bytes']
                          and save_a['saved_packet_bytes'] == save_a['full_packet_bytes'] - save_a['suffix_packet_bytes'],
                          f'规范包体 {save_a["full_packet_bytes"]}B → {save_a["suffix_packet_bytes"]}B，'
                          f'线上省下 {save_a["saved_packet_bytes"]}B')

                # 同一导出能力的两种入口
                suffix_env = src.call(f'/layers/{ta}/suffix?base={c}')
                rep.check(suffix_env['savings']['saved_block_bytes'] == save_a['saved_block_bytes'],
                          'GET /layers/{id}/suffix 返回同一节省计量')
                raw_suffix = src.call(f'/layers/{ta}/packet?base={c}')
                rep.check(raw_suffix['version'] == 2 and raw_suffix['base'] == c and 'savings' not in raw_suffix,
                          '现有 packet 入口带 base 时直接返回可交接的格式 2 包')
                bad_boundary = src.call(f'/layers/{ta}/suffix?base={"f" * 64}', status=400)
                rep.check(bad_boundary['error'] == 'bad_boundary',
                          '声明边界不在祖先链上时发送侧拒绝并指出 bad_boundary')

                rep.say(f'  [节省] 分支甲：完整包 {save_a["full_packet_bytes"]} 字节 → 轻量包 '
                        f'{save_a["suffix_packet_bytes"]} 字节；少发前缀 {save_a["omitted_layers"]} 层、'
                        f'{save_a["saved_data_blocks"]} 个数据块负载（{save_a["saved_block_bytes"]} 字节），'
                        f'包体省 {save_a["saved_packet_bytes"]} 字节')

                # ---- 接收侧：先核验边界身份与整段祖先可读性 ----
                verified_a = warm.call('/packets/verify', packet_a)
                rep.check(verified_a['version'] == 2 and verified_a['layers'] == 2,
                          '暖仓核验轻量包结构通过，后缀 2 层')
                boundary = verified_a['boundary']
                rep.check(boundary['id'] == c and boundary['chain'] == [r, c]
                          and boundary['prefix_layers'] == 2,
                          '省略边界 C 身份匹配，整段祖先 [R, C] 逐层可读')
                rep.check(boundary['prefix_block_bytes'] == save_a['saved_block_bytes'],
                          '接收仓实测前缀负载与发送侧节省计量一致（2048 字节）')

                # ---- 轻量接收两个分支 ----
                received_a = warm.call('/packets/receive', packet_a)
                rep.check(received_a['added'] == 2, f'轻量接收分支甲，新增 {received_a["added"]} 层')
                rep.check(received_a['boundary']['chain'] == [r, c],
                          '接收响应回证边界祖先段完整')

                plan_b = src.call('/packets/plan', {'tip': tb, 'base': c})
                save_b = plan_b['savings']
                rep.check([item['id'] for item in plan_b['packet']['layers']] == [tb],
                          '分支乙后缀只有 TB 一层')
                rep.check(save_b['saved_block_bytes'] == 2048 and save_b['saved_data_blocks'] == 4,
                          f'分支乙同样省下共同基底 4 块 / {save_b["saved_block_bytes"]} 字节负载')
                received_b = warm.call('/packets/receive', plan_b['packet'])
                rep.check(received_b['added'] == 1, f'轻量接收分支乙，新增 {received_b["added"]} 层')
                rep.say(f'  [节省] 分支乙：完整包 {save_b["full_packet_bytes"]} 字节 → 轻量包 '
                        f'{save_b["suffix_packet_bytes"]} 字节；少发 {save_b["saved_data_blocks"]} 个数据块负载')

                # ---- 重送同一份：新增层数为零 ----
                repeat_a = warm.call('/packets/receive', packet_a)
                repeat_b = warm.call('/packets/receive', plan_b['packet'])
                rep.check(repeat_a['added'] == 0 and repeat_b['added'] == 0,
                          '重送分支甲、分支乙同一份轻量包，新增层数均为 0')
                warm_ids = {layer['id'] for layer in warm.call('/inventory')['layers']}
                rep.check(warm_ids == {r, c, a1, ta, tb}, '暖仓最终持有 5 层且无重复副本')

                # ---- 字节与来源一致性 ----
                warm_ta_rows = warm.call(f'/layers/{ta}/read?start=0&count={BLOCKS}')['rows']
                warm_tb_rows = warm.call(f'/layers/{tb}/read?start=0&count={BLOCKS}')['rows']
                rep.check(warm_ta_rows == ta_rows, '分支甲暖仓读取的 16 块字节、类型与来源完全一致')
                rep.check(warm_tb_rows == tb_rows, '分支乙暖仓读取的 16 块字节、类型与来源完全一致')
                rep.check(warm.call(f'/layers/{ta}/map') == ta_map
                          and warm.call(f'/layers/{tb}/map') == tb_map,
                          '两个分支的来源图（含链序与来源身份）与源仓一致')
                evidence['warm'] = {'save_a': save_a, 'save_b': save_b}

            # ---- 冷接收仓：轻量包进入缺祖先的仓 ----
            with desk(tmp / 'cold.sqlite3') as cold:
                rep.check(cold.call('/inventory')['layers'] == [], '冷仓初始为空')
                status, gap = cold.request('/packets/receive', packet_a)
                rep.check(status == 400 and gap['error'] == 'ancestry_gap',
                          f'缺祖先仓接收轻量包被拒（HTTP {status}，code={gap.get("error")}）')
                rep.check(gap['gap']['boundary'] == c and gap['gap']['missing'] == [c],
                          f'缺口被指出：边界 {c[:12]}… 本身缺失')
                rep.check('格式 1' in gap['message'] and '完整' in gap['message'],
                          '错误信息明确指引改用格式 1 完整包恢复')
                status_v, gap_v = cold.request('/packets/verify', packet_a)
                rep.check(status_v == 400 and gap_v['error'] == 'ancestry_gap',
                          '仅核验接口同样报告祖先缺口（不落盘）')
                rep.check(cold.call('/inventory')['layers'] == [],
                          '失败后冷仓目录仍为空，没有留下半条新链')

                # ---- 改用格式 1 完整包恢复 ----
                full_ta = src.call(f'/layers/{ta}/packet')
                rep.check(full_ta['version'] == 1
                          and [item['id'] for item in full_ta['layers']] == [r, c, a1, ta],
                          '源仓可随时提供分支甲格式 1 完整包 [R,C,A1,TA]')
                recovered = cold.call('/packets/receive', full_ta)
                rep.check(recovered['added'] == 4, f'完整包恢复接收，新增 {recovered["added"]} 层')
                cold_rows = cold.call(f'/layers/{ta}/read?start=0&count={BLOCKS}')['rows']
                rep.check(cold_rows == ta_rows, '恢复后 16 块字节、类型与来源与源仓完全相同')
                rep.check(cold.call(f'/layers/{ta}/map') == ta_map, '恢复后来源图与链序与源仓一致')
                rep.check(cold.call('/packets/receive', full_ta)['added'] == 0,
                          '完整包重收新增层数为 0')
                after = cold.call('/packets/receive', packet_a)
                rep.check(after['added'] == 0 and after['boundary']['prefix_layers'] == 2,
                          '祖先补齐后同一轻量包可正常接收，幂等新增 0')
                evidence['cold'] = {'gap': gap['gap'], 'recovered_added': recovered['added']}

            # ---- 部分祖先仓：边界在、父链缺一段 ----
            partial_path = tmp / 'partial.sqlite3'
            Database(partial_path)  # 建表与 WAL
            verified_c = verify_packet(full_c)
            layer_c = verified_c.checked[c]
            raw = sqlite3.connect(partial_path)
            try:
                raw.execute('PRAGMA foreign_keys=OFF')
                Layers(raw).install(layer_c, c)  # 只装边界 C，其父 R 故意缺失
                raw.commit()
            finally:
                raw.close()
            with desk(partial_path) as partial:
                rep.check([layer['id'] for layer in partial.call('/inventory')['layers']] == [c],
                          '部分祖先仓预先只有边界 C 一层')
                status, gap = partial.request('/packets/receive', packet_a)
                rep.check(status == 400 and gap['error'] == 'ancestry_gap',
                          '部分祖先仓接收轻量包同样被拒')
                rep.check(gap['gap']['boundary'] == c and gap['gap']['missing'] == [r],
                          f'缺口精确指向缺失的祖先 R {r[:12]}…（而非边界本身）')
                rep.check(r[:12] in gap['message'], '错误信息写出缺口层身份')
                rep.check([layer['id'] for layer in partial.call('/inventory')['layers']] == [c],
                          '失败后部分祖先仓仍只有 C，后缀半链未落盘')
                recovered_partial = partial.call('/packets/receive', full_ta)
                rep.check(recovered_partial['added'] == 3,
                          f'完整包补齐 R 与后缀，C 已存在故新增 {recovered_partial["added"]} 层')
                rep.check(partial.call(f'/layers/{ta}/read?start=0&count={BLOCKS}')['rows'] == ta_rows,
                          '部分祖先仓完整恢复后字节与来源同样一致')

    rep.say('')
    rep.say(f'=== 演练通过：{rep.checks} 项断言全部成立 ===')
    rep.say('结论：暖仓凭已证完整的共同祖先段只收后缀，发送节省可计量；'
            '缺/残祖先的轻量包被原子拒绝并指明缺口，格式 1 完整包可无损恢复。')
    evidence['checks'] = rep.checks
    return evidence


def main():
    run(verbose=True)


if __name__ == '__main__':
    main()
