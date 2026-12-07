"""换底用例：预览审签与确认安装。

预览是只读的确定性规划；确认时服务端重新计算规划并核对审签单号，
客户端无法通过提交内容改变将要安装的覆盖。存在空洞冲突且未选择
“接受显式清零”时拒绝安装；``decision='cancel'`` 只返回取消回执，
不产生任何层或覆盖。
"""
from ..model.errors import GaugeError, conflict
from ..model.layers import Layer, layer_id
from ..view.rebase import classify, preview_report
from .ancestry import check_fork
from .working_view import open_view

_ACCEPT = {'accept-zero', 'accept_zero', 'acceptzero', 'zero',
           'accept-conflicts', 'accept_conflicts', 'acceptconflicts', 'accept'}
_CANCEL = {'cancel', 'cancelled', 'abort'}
_CONFIRM = {'confirm', 'approve', 'commit', 'yes', 'ok', ''}


def _decision(body):
    raw = body.get('decision')
    if isinstance(raw, str):
        value = raw.strip().lower()
        if value in _CANCEL:
            return 'cancel'
        if value in _ACCEPT:
            return 'accept-zero'
        if value in _CONFIRM:
            return 'confirm'
        raise GaugeError('换底决定须为确认、接受显式清零或取消。', 'invalid_decision', 400)
    if body.get('cancel') is True:
        return 'cancel'
    if body.get('accept_zero') is True or body.get('accept_zeros') is True \
            or body.get('accept_conflicts') is True:
        return 'accept-zero'
    return 'confirm'


def _load(drafts, layers, body):
    source_id = layer_id(body.get('source'))
    parent_id = layer_id(body.get('parent'))
    source_view = open_view(drafts, layers, 'layer', source_id)
    parent_view = open_view(drafts, layers, 'layer', parent_id)
    if source_view.blocks != parent_view.blocks:
        raise GaugeError('换底要求原封存层与新父层具有相同卷几何。', 'geometry_mismatch', 400)
    # 新子层会使新父层链加深一层，沿用派生的链深上限校验。
    check_fork(layers, parent_id)
    return source_id, parent_id, source_view, parent_view


def preview(drafts, layers, body):
    source_id, parent_id, source_view, parent_view = _load(drafts, layers, body)
    plan = classify(source_view, parent_view)
    return preview_report(source_id, parent_id, plan)


def commit(drafts, layers, body):
    source_id, parent_id, source_view, parent_view = _load(drafts, layers, body)
    plan = classify(source_view, parent_view)
    report = preview_report(source_id, parent_id, plan)
    decision = _decision(body)

    if decision == 'cancel':
        return {
            'cancelled': True,
            'source': source_id,
            'parent': parent_id,
            'preview_id': report['preview_id'],
            'conflict_count': report['conflicts']['count'],
            'conflict_addresses': report['conflicts']['addresses'],
        }

    supplied = body.get('preview_id')
    if supplied is not None and supplied != report['preview_id']:
        raise conflict('审签预览与当前卷仓不一致，请重新生成逐区间预览后再确认。')

    conflict_count = report['conflicts']['count']
    if conflict_count and decision != 'accept-zero':
        raise GaugeError(
            f'原卷有 {conflict_count} 个空洞地址在新父层已分配块，无法继续作为空洞；'
            '请在逐区间预览中选择接受显式清零，或取消换底。',
            'rebase_conflict', 409)

    child = Layer(source_view.blocks, parent_id, plan['mark_map'])
    key, added = layers.install(child)
    return {
        'id': key,
        'added': added,
        'cancelled': False,
        'source': source_id,
        'parent': parent_id,
        'preview_id': report['preview_id'],
        'marks': len(plan['mark_map']),
        'totals': report['totals'],
        'conflict_addresses': report['conflicts']['addresses'],
    }
