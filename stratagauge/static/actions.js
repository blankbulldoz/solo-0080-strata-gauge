import {call, note} from './requests.js';
import {drawCompare, drawPlan, node, short} from './drawing.js';

const titles = {create: '新建工作卷', fork: '派生工作卷', edit: '编辑工作卷', finish: '确认操作', receive: '交接接收', compare: '封存对比', layout: '冷库布局规划'};

export function bindActions(desk) {
  const dialog = document.querySelector('#panel');
  const panelResult = document.querySelector('#panelResult');
  const forms = [...dialog.querySelectorAll('form[id]')];
  let context;
  const editKind = document.querySelector('#edit select');
  const updateEdit = () => {
    document.querySelector('#countField').hidden = editKind.value === 'data';
    document.querySelector('#dataField').hidden = editKind.value !== 'data';
  };
  editKind.addEventListener('change', updateEdit);

  function show(mode, params = {}) {
    context = params;
    note(panelResult, '');
    document.querySelector('#panelTitle').textContent = titles[mode];
    for (const form of forms) form.hidden = form.id !== mode;
    if (mode === 'edit') updateEdit();
    if (mode === 'finish') document.querySelector('#finishMessage').textContent = params.label;
    if (mode === 'compare') {
      for (const select of document.querySelectorAll('#compare select')) {
        select.replaceChildren(...desk.layers().map(layer => {
          const option = node('option', `${short(layer.id)} · ${layer.blocks} 块`);
          option.value = layer.id;
          return option;
        }));
      }
    }
    if (mode === 'layout') {
      const host = document.querySelector('#layoutTips');
      const layers = desk.layers();
      host.replaceChildren(...(layers.length ? layers : []).map(layer => {
        const label = node('label');
        const box = node('input');
        box.type = 'checkbox';
        box.name = 'tip';
        box.value = layer.id;
        label.append(box, document.createTextNode(`${short(layer.id)} · ${layer.blocks} 块`));
        return label;
      }));
      if (!layers.length) host.append(node('p', '仓内暂无封存层。'));
    }
    dialog.showModal();
  }

  for (const toggle of document.querySelectorAll('[data-panel]')) {
    toggle.addEventListener('click', () => show(toggle.dataset.panel));
  }

  async function submit(form, data, mode, target) {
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
    if (form === 'layout') {
      const result = await call('/api/layout/plan', {tips: data.getAll('tip'), budget: Number(data.get('budget'))});
      drawPlan(panelResult, result);
      return null;
    }
    const file = data.get('packet');
    if (!file.size || file.size > 112 * 1024 * 1024) throw new Error('交接文件为空或超出 112 MiB。');
    const text = await file.text();
    let layout = false;
    try {
      layout = JSON.parse(text).format === 'stratagauge-layout';
    } catch {}
    const result = await call(`/api/${layout ? 'layout' : 'packets'}/${mode}`, text);
    if (layout) {
      const message = `${result.volumes.length} 卷 · ${result.layers} 层 · ${result.marks} 个覆盖项`;
      if (mode === 'verify') {
        note(panelResult, `核验通过 · ${message}`);
        return null;
      }
      return ['layers', result.volumes[0].recovered, `新增 ${result.added} 层 · ${message}`];
    }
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
      const selection = await submit(form.id, data, event.submitter?.value || 'verify', context);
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
