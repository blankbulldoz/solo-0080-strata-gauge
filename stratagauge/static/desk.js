import {call, note} from './requests.js';
import {drawInventory, drawLocate, drawMap, drawRead, drawTrace, node, short, stateLabels} from './drawing.js';
import {bindActions} from './actions.js';

const $ = selector => document.querySelector(selector);
let items = {drafts: [], layers: []};
let selected;
let generation = 0;
const show = bindActions({layers: () => items.layers, refresh});

function button(title, fn) {
  const control = node('button', title);
  control.addEventListener('click', fn);
  return control;
}

function inventory() {
  for (const kind of ['drafts', 'layers']) {
    drawInventory($(`#${kind}`), items[kind], selected?.key, row => {
      note($('#status'), '');
      open(kind, row.id).catch(error => note($('#status'), error.message, true));
    });
  }
}

function controls(kind, row) {
  const bar = $('#volumeActions');
  bar.replaceChildren();
  const finish = (title, action, label) => button(title, () => show('finish', {row, action, label}));
  if (kind === 'drafts' && row.state === 'open') {
    bar.append(button('编辑', () => show('edit', {row})), finish('封存', 'seal', '结束编辑并生成不可变封存层？'),
      finish('放弃', 'abandon', '丢弃此工作层的覆盖内容并结束编辑？'));
  } else if (kind === 'layers') {
    const link = node('a', '下载交接包');
    link.href = `/api/layers/${row.id}/packet`;
    bar.append(button('派生', () => show('fork', {row})), finish('扁平化', 'flatten', '生成保持当前读值与稀疏类型的无父层封存卷？'), link);
  }
}

async function open(kind, key) {
  const version = ++generation;
  if (!kind || !key || items[kind].find(row => row.id === key)?.state === 'abandoned') {
    selected = kind && key ? {kind, key} : null;
    $('#empty').hidden = false;
    $('#empty p').textContent = selected ? '该工作层已放弃。' : '新建工作卷，或接收一条封存层链。';
    $('#volume').hidden = true;
    inventory();
    return;
  }
  const result = await call(`/api/${kind}/${key}/map`);
  if (generation !== version) return;
  selected = {kind, key, version};
  const row = result.volume;
  $('#empty').hidden = true;
  $('#volume').hidden = false;
  $('#volumeTitle').textContent = kind === 'drafts' ? row.label : short(key);
  $('#volumeTitle').title = key;
  $('#volumeState').textContent = kind === 'drafts' ? `${stateLabels[row.state]} · 修订 ${row.revision}` : '已封存 · 只读';
  controls(kind, row);
  $('#locateSection').hidden = kind !== 'layers';
  drawMap(result, run => {
    $('#readForm').elements.start.value = run.start;
    $('#readForm').elements.count.value = Math.min(run.count, 64);
    $('#traceForm').elements.lba.value = run.start;
    $('#locateForm').elements.start.value = run.start * 512;
    $('#locateForm').elements.count.value = run.count * 512;
    $('#traceForm').requestSubmit();
  });
  $('#readForm').elements.start.value = 0;
  $('#readForm').elements.count.value = Math.min(4, row.blocks);
  $('#traceForm').elements.lba.value = 0;
  $('#locateForm').elements.start.value = 0;
  $('#locateForm').elements.count.value = row.blocks * 512;
  $('#reading').replaceChildren();
  $('#tracing').replaceChildren();
  $('#locating').replaceChildren();
  inventory();
}

async function refresh(kind, key, message) {
  items = await call('/api/inventory');
  inventory();
  await open(kind, key);
  note($('#status'), message ?? '');
}

for (const [name, output, draw] of [['read', '#reading', drawRead], ['trace', '#tracing', drawTrace], ['locate', '#locating', drawLocate]]) {
  $(`#${name}Form`).addEventListener('submit', async event => {
    event.preventDefault();
    const focus = selected;
    if (!focus) return;
    const query = new URLSearchParams(new FormData(event.currentTarget));
    const target = $(output);
    const marker = {};
    target.latest = marker;
    note(target, '读取中…');
    try {
      const value = await call(`/api/${focus.kind}/${focus.key}/${name}?${query}`);
      if (focus === selected && target.latest === marker) {
        target.classList.remove('error');
        draw(target, value);
      }
    } catch (error) {
      if (focus === selected && target.latest === marker) note(target, error.message, true);
    }
  });
}

refresh().then(() => {
  const row = items.drafts.find(item => item.state === 'open') ?? items.layers[0];
  return row ? open(row.state ? 'drafts' : 'layers', row.id) : undefined;
}).catch(error => note($('#status'), error.message, true));
