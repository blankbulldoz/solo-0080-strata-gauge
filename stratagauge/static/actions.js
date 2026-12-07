import {call, note} from './requests.js';
import {drawCompare, drawMerge, node, short} from './drawing.js';

const titles = {create: '新建工作卷', fork: '派生工作卷', edit: '编辑工作卷', finish: '确认操作', receive: '交接接收', compare: '封存对比', merge: '封存合并'};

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
    if (mode === 'compare' || mode === 'merge') {
      for (const select of document.querySelectorAll(`#${mode} select`)) {
        select.replaceChildren(...desk.layers().map(layer => {
          const option = node('option', `${short(layer.id)} · ${layer.blocks} 块`);
          option.value = layer.id;
          return option;
        }));
      }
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
    if (form === 'merge') {
      let report = await call('/api/merges', Object.fromEntries(data));
      const render = () => drawMerge(panelResult, report, async (lba, side) => {
        try {
          if (side === 'publish') {
            report = await call(`/api/merges/${report.id}/publish`, {revision: report.revision});
            note(panelResult, `合并层 ${short(report.published.id)} 已发布，读父层为共同祖先。`);
            await desk.refresh('layers', report.published.id);
            dialog.close();
          } else {
            report = await call(`/api/merges/${report.id}/resolve`,
              {revision: report.revision, start: lba, count: 1, side});
            render();
          }
        } catch (error) {
          note(panelResult, error.message, true);
        }
      });
      render();
      return null;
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
