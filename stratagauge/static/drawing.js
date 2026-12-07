const labels = {data: '数据', zero: '显式清零', hole: '未分配', inherit: '继承', bytes: '读值不同', source: '读值相同 · 来源不同', same: '相同'};
export const stateLabels = {open: '编辑中', sealed: '已封存', abandoned: '已放弃'};
export const short = key => key?.slice(0, 12) || '—';

const rebaseActions = {
  inherit: '继承新父层 · 不另存',
  'store-data': '子层另存数据块',
  'store-zero': '子层写入显式清零',
  'keep-hole': '保留空洞',
  conflict: '空洞冲突 · 待决定',
};

export function node(tag, text = '', cls = '') {
  const value = document.createElement(tag);
  value.textContent = text;
  if (cls) value.className = cls;
  return value;
}

export function drawInventory(target, rows, selected, choose) {
  target.replaceChildren();
  if (!rows.length) target.append(node('p', '暂无记录'));
  for (const row of rows) {
    const button = node('button', row.label ?? short(row.id), row.label ? '' : 'mono');
    button.setAttribute('aria-current', String(row.id === selected));
    button.title = row.label ?? row.id;
    button.append(node('small', `${row.blocks} 块${row.state ? ` · ${stateLabels[row.state]}` : row.parent ? ' · 派生层' : ' · 独立层'}`));
    button.addEventListener('click', () => choose(row));
    target.append(button);
  }
}

export function drawMap(report, choose) {
  const metrics = [['逻辑块数', report.volume.blocks], ['本层数据字节', report.top_data_bytes],
    ['可见数据字节', report.visible_data_bytes], ['显式清零 / 未分配', `${report.counts.zero} / ${report.counts.hole}`]];
  document.querySelector('#metrics').replaceChildren(...metrics.map(([label, value]) => {
    const tile = node('div');
    tile.append(node('dt', label), node('dd', String(value), 'mono'));
    return tile;
  }));
  const strip = document.querySelector('#strip');
  strip.replaceChildren(...report.runs.map(run => {
    const button = node('button', '', run.kind);
    button.style.flex = `${run.count} 1 0`;
    button.title = `[${run.start}, ${run.start + run.count}) · ${labels[run.kind]} · ${short(run.source)}`;
    button.setAttribute('aria-label', button.title);
    button.addEventListener('click', () => choose(run));
    return button;
  }));
  document.querySelector('#mapLimits').replaceChildren(node('span', '0'), node('span', String(report.volume.blocks - 1)));
  document.querySelector('#chain').replaceChildren(...report.chain.map((key, index) => {
    const item = node('li', `${index === 0 ? '顶 ' : '← '}${short(key)}`);
    item.title = key;
    return item;
  }));
}

function formatSource(value) {
  return `${labels[value.kind]} · ${short(value.source)}`;
}

export function drawRead(target, result) {
  const entries = result.rows.map(row => {
    const detail = node('details');
    detail.append(node('summary', `块 ${row.lba} · ${formatSource(row)}`));
    const octets = row.hex.match(/../g);
    const lines = Array.from({length: 16}, (_, i) => octets.slice(i * 32, (i + 1) * 32).join(' '));
    detail.append(node('pre', lines.join('\n')));
    return detail;
  });
  target.replaceChildren(...(entries.length ? entries : [node('p', '空区间')]));
}

export function drawTrace(target, result) {
  target.replaceChildren(node('p', `块 ${result.lba} · ${formatSource({kind: result.kind, source: result.winner})}`),
    ...result.steps.map(step => node('div', `${short(step.source)} · ${labels[step.kind]}`)));
}

export function drawCompare(target, result) {
  const table = node('table');
  const head = table.createTHead().insertRow();
  for (const title of ['区间', '对比结果', '左层来源', '右层来源']) head.append(node('th', title));
  const body = table.createTBody();
  for (const run of result.runs) {
    const row = body.insertRow();
    for (const value of [`[${run.start}, ${run.start + run.count})`, labels[run.relation], formatSource(run.left), formatSource(run.right)]) row.append(node('td', value));
  }
  target.replaceChildren(node('p', `读值变化 ${result.counts.bytes} 块 · 仅来源变化 ${result.counts.source} 块`), table);
}

function sourceText(descriptor) {
  return `${labels[descriptor.kind] ?? descriptor.kind} · ${short(descriptor.source)}`;
}

export function drawRebasePlan(target, plan) {
  target.replaceChildren();
  const sheet = node('div', '', 'rebase-sheet');

  const head = node('div', '', 'rebase-head');
  head.append(node('strong', `逐区间审签预览 · 单号 ${short(plan.preview_id)}`));
  head.append(node('span', `${plan.blocks} 块几何 · 原封存层 ${short(plan.source)} → 新父层 ${short(plan.parent)}`));
  head.append(node('code', plan.preview_id, 'rebase-id'));
  sheet.append(head);

  const totals = plan.totals;
  const chips = node('div', '', 'rebase-chips');
  const chipSpecs = [
    ['子层将存覆写', String(totals.child_marks), 'chip-store'],
    ['数据 / 显式清零', `${totals.child_data} / ${totals.child_zero}`, ''],
    ['从新父层继承', String(totals.inherit), 'chip-inherit'],
    ['保留空洞', String(totals.keep_hole), 'chip-hole'],
    ['冲突地址', String(totals.conflict), totals.conflict ? 'chip-conflict' : ''],
  ];
  for (const [label, value, cls] of chipSpecs) {
    const chip = node('span', '', `chip ${cls}`);
    chip.append(node('b', value), node('em', label));
    chips.append(chip);
  }
  sheet.append(chips);

  if (plan.conflicts.count) {
    const warn = node('div', '', 'conflict-warn');
    warn.append(node('strong',
      `发现 ${plan.conflicts.count} 个冲突地址：原卷此处是空洞，新父层却已分配块，空洞无法保留。`));
    for (const item of plan.conflicts.items) {
      const line = node('div', '', 'conflict-line');
      line.append(document.createTextNode(`块 ${item.lba}：原卷未分配 → 新父层 `));
      const source = node('span', sourceText(item.new), 'conflict-new');
      line.append(source);
      line.append(document.createTextNode('；确认后子层在该地址写显式清零。'));
      warn.append(line);
    }
    sheet.append(warn);
  }

  const table = node('table', '', 'rebase-table');
  const headRow = table.createTHead().insertRow();
  for (const title of ['区间', '换底处理', '原封存层读面', '新父层读面', '子层落项']) {
    headRow.append(node('th', title));
  }
  const body = table.createTBody();
  for (const run of plan.intervals) {
    const row = body.insertRow();
    if (run.action === 'conflict') row.className = 'conflict-row';
    row.append(node('td', `[${run.start}, ${run.start + run.count})${run.count > 1 ? ` ×${run.count}` : ''}`));
    row.append(node('td', rebaseActions[run.action] ?? run.action, `action-cell action-${run.action}`));
    row.append(node('td', sourceText(run.old)));
    row.append(node('td', sourceText(run.new)));
    let landing = '—';
    if (run.mark) landing = run.mark.kind === 'data'
      ? `数据块 · ${run.mark.hex.slice(0, 16)}…` : '显式清零';
    row.append(node('td', landing));
  }
  sheet.append(table);
  target.append(sheet);
}
