const labels = {data: '数据', zero: '显式清零', hole: '未分配', inherit: '继承', bytes: '读值不同', source: '读值相同 · 来源不同', same: '相同'};
const mergeStateLabels = {pending: '待择侧', resolved: '已择侧', auto: '自动合入'};
const sideLabels = {left: '左', right: '右'};
export const stateLabels = {open: '编辑中', sealed: '已封存', abandoned: '已放弃'};
export const short = key => key?.slice(0, 12) || '—';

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

function sideCell(side) {
  if (!side.touched) return node('td', '未碰过');
  const value = node('td', `${labels[side.kind]} · ${short(side.source)}`);
  value.title = side.hex;
  return value;
}

export function drawMerge(target, report, onResolve) {
  const table = node('table');
  const head = table.createTHead().insertRow();
  for (const title of ['块', '状态', '左分支', '右分支', '择侧']) head.append(node('th', title));
  const body = table.createTBody();
  report.addresses.forEach((row, index) => {
    const lba = report.decisions[index].lba;
    const tr = body.insertRow();
    tr.append(node('td', String(lba)), node('td', mergeStateLabels[row.state]), sideCell(row.left), sideCell(row.right),
      node('td', row.decided_side ? sideLabels[row.decided_side] : '—'));
    if (row.state === 'pending') {
      for (const side of ['left', 'right']) {
        const button = node('button', `取${sideLabels[side]}`);
        button.addEventListener('click', () => onResolve(lba, side));
        tr.append(button);
      }
    }
  });
  const summary = node('p', `共同祖先 ${short(report.base)} · 碰过 ${report.counts.touched} 块 · 冲突 ${report.counts.conflicts} 块 · 待处理 ${report.counts.pending} 块`);
  summary.title = report.base;
  const parts = [summary, table];
  if (report.counts.pending === 0 && report.state === 'open') {
    const publish = node('button', '全部处理完，发布合并层');
    publish.className = 'primary';
    publish.addEventListener('click', () => onResolve(null, 'publish'));
    parts.push(publish);
  }
  target.replaceChildren(...parts);
}
