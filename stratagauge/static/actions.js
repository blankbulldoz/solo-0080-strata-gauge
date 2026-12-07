import {call, note} from './requests.js';
import {drawCompare, drawRebasePlan, node, short} from './drawing.js';

const titles = {create: '新建工作卷', fork: '派生工作卷', edit: '编辑工作卷', finish: '确认操作', receive: '交接接收', compare: '封存对比', rebase: '换底 · 改挂修订基底'};

export function bindActions(desk) {
  const dialog = document.querySelector('#panel');
  const panelResult = document.querySelector('#panelResult');
  const forms = [...dialog.querySelectorAll('form[id]')];
  let context;
  let rebasePlan = null;
  const rebaseForm = document.querySelector('#rebase');
  const rebasePreviewBox = document.querySelector('#rebasePreview');
  const rebaseAccept = document.querySelector('#rebaseAccept');
  const editKind = document.querySelector('#edit select');
  const updateEdit = () => {
    document.querySelector('#countField').hidden = editKind.value === 'data';
    document.querySelector('#dataField').hidden = editKind.value !== 'data';
  };
  editKind.addEventListener('change', updateEdit);

  const layerOption = layer => {
    const option = node('option', `${short(layer.id)} · ${layer.blocks} 块`);
    option.value = layer.id;
    return option;
  };

  const resetRebasePreview = () => {
    rebasePlan = null;
    rebasePreviewBox.replaceChildren();
    rebaseAccept.hidden = true;
    rebaseAccept.textContent = '确认换底并生成封存子层';
  };

  for (const select of rebaseForm.querySelectorAll('select')) {
    select.addEventListener('change', resetRebasePreview);
  }

  document.querySelector('#rebaseCancel').addEventListener('click', async () => {
    const data = new FormData(rebaseForm);
    if (rebasePlan) {
      try {
        await call('/api/rebase/commit', {
          source: data.get('source'), parent: data.get('parent'),
          preview_id: rebasePlan.preview_id, decision: 'cancel',
        });
      } catch (error) {
        note(panelResult, error.message, true);
        return;
      }
    }
    resetRebasePreview();
    dialog.close();
  });

  function show(mode, params = {}) {
    context = params;
    note(panelResult, '');
    document.querySelector('#panelTitle').textContent = titles[mode];
    for (const form of forms) form.hidden = form.id !== mode;
    if (mode === 'edit') updateEdit();
    if (mode === 'finish') document.querySelector('#finishMessage').textContent = params.label;
    if (mode === 'compare') {
      for (const select of document.querySelectorAll('#compare select')) {
        select.replaceChildren(...desk.layers().map(layerOption));
      }
    }
    if (mode === 'rebase') {
      resetRebasePreview();
      const [sourceSelect, parentSelect] = rebaseForm.querySelectorAll('select');
      const layers = desk.layers();
      sourceSelect.replaceChildren(...layers.map(layerOption));
      const placeholder = node('option', '选择同几何新父层…');
      placeholder.value = '';
      placeholder.disabled = true;
      parentSelect.replaceChildren(placeholder, ...layers.map(layerOption));
      const preset = params.row?.id;
      sourceSelect.value = preset && layers.some(layer => layer.id === preset)
        ? preset : (layers[0]?.id ?? '');
      parentSelect.value = '';
    }
    dialog.showModal();
  }

  for (const toggle of document.querySelectorAll('[data-panel]')) {
    toggle.addEventListener('click', () => show(toggle.dataset.panel));
  }

  async function submit(form, data, mode, target, submitter) {
    const {row, action} = target;
    if (form === 'create' || form === 'fork') {
      const body = {label: data.get('label')};
      if (form === 'fork') body.parent = row.id;
      else body.blocks = Number(data.get('blocks'));
      const created = await call('/api/drafts', body);
      return ['drafts', created.id, '已创建工作卷。'];
    }
    if (form === 'edit') {
      const kind = data.get('kind');
      const start = Number(data.get('start'));
      const op = kind === 'data' ? {kind, lba: start, hex: data.get('hex').replace(/\s/g, '')} :
        {kind, start, count: Number(data.get('count'))};
      await call(`/api/drafts/${row.id}/edit`, {revision: row.revision, ops: [op]});
      return ['drafts', row.id, '编辑已提交。'];
    }
    if (form === 'finish') {
      if (action === 'flatten') {
        const output = await call(`/api/layers/${row.id}/flatten`, {});
        return ['layers', output.id, '独立层可读。'];
      }
      const output = await call(`/api/drafts/${row.id}/${action}`, {revision: row.revision});
      return output.sealed ? ['layers', output.sealed, '已封存。'] : [null, null, '已放弃工作层。'];
    }
    if (form === 'compare') {
      const result = await call('/api/compare', Object.fromEntries(data));
      drawCompare(panelResult, result);
      return null;
    }
    if (form === 'rebase') {
      const source = data.get('source');
      const parent = data.get('parent');
      if (submitter?.name === 'stage' && submitter.value === 'preview') {
        const plan = await call('/api/rebase/preview', {source, parent});
        rebasePlan = plan;
        drawRebasePlan(rebasePreviewBox, plan);
        rebaseAccept.hidden = false;
        rebaseAccept.textContent = plan.conflicts.count
          ? `接受显式清零并确认换底（${plan.conflicts.count} 个冲突地址写入清零）`
          : '确认换底并生成封存子层';
        note(panelResult, `预览已生成 · 审签单号 ${short(plan.preview_id)} · 请逐区间核对后确认。`);
        return null;
      }
      if (!rebasePlan || rebasePlan.source !== source || rebasePlan.parent !== parent) {
        throw new Error('预览已失效，请重新生成逐区间预览。');
      }
      const result = await call('/api/rebase/commit', {
        source, parent, preview_id: rebasePlan.preview_id,
        decision: rebasePlan.conflicts.count ? 'accept-zero' : 'confirm',
      });
      rebasePlan = null;
      return ['layers', result.id,
        `换底完成：封存子层 ${short(result.id)} 已挂在新父层 ${short(parent)} 下，写入 ${result.marks} 个覆写。`];
    }
    const file = data.get('packet');
    if (!file.size || file.size > 112 * 1024 * 1024) throw new Error('交接文件为空或超出 112 MiB。');
    const result = await call(`/api/packets/${mode}`, await file.text());
    const message = `顶层 ${short(result.tip)} · ${result.layers} 层 · ${result.marks} 个覆盖项`;
    if (mode === 'verify') {
      note(panelResult, `核验通过 · ${message}`);
      return null;
    }
    return ['layers', result.tip, `新增 ${result.added} 层 · ${message}`];
  }

  for (const form of forms) form.addEventListener('submit', async event => {
    event.preventDefault();
    const data = new FormData(form);
    const buttons = [...form.querySelectorAll('button')];
    for (const button of buttons) button.disabled = true;
    note(panelResult, '处理中…');
    try {
      const selection = await submit(form.id, data, event.submitter?.value || 'verify', context, event.submitter);
      if (selection) {
        dialog.close();
        await desk.refresh(...selection);
      }
    } catch (error) {
      note(dialog.open ? panelResult : document.querySelector('#status'), error.message, true);
    } finally {
      for (const button of buttons) button.disabled = false;
    }
  });
  return show;
}
