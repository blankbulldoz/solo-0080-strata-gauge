const labels = {data: '数据', zero: '显式清零', hole: '未分配', inherit: '继承', bytes: '读值不同', source: '读值相同 · 来源不同', same: '相同', pad: '末尾补零'};
const projectionLabels = {data: '原数据', zero: '显式清零', hole: '空洞（未分配）', pad: '末尾补零'};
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

export function drawProjection(target, artifact) {
  const blockBytes = artifact.target.block_bytes;
  const blockCount = artifact.target.blocks;
  const lastIndex = blockCount - 1;
  const blockStart = lastIndex * blockBytes;
  const blockEnd = blockStart + blockBytes;
  const validInLast = Math.max(0, Math.min(artifact.valid_length, blockEnd) - blockStart);

  const image = new Uint8Array(artifact.image.length / 2);
  for (let i = 0; i < image.length; i++) image[i] = parseInt(artifact.image.slice(i * 2, i * 2 + 2), 16);

  const pieces = [];
  const audit = {stored_zero_data: 0, explicit_zero: 0, hole: 0, padding: 0, data_nonzero: 0};
  for (const run of artifact.map) {
    const lo = Math.max(run.offset, blockStart);
    const hi = Math.min(run.offset + run.length, blockEnd);
    if (hi <= lo) continue;
    let nonzero = false;
    for (let i = lo; i < hi; i++) {
      if (image[i] !== 0) { nonzero = true; break; }
    }
    pieces.push({offset: lo - blockStart, length: hi - lo, kind: run.kind, source: run.source || null,
      lba: run.source_start_lba ?? null, count: run.source_count ?? null});
    if (run.kind === 'data') audit[nonzero ? 'data_nonzero' : 'stored_zero_data'] += hi - lo;
    else if (run.kind === 'zero') audit.explicit_zero += hi - lo;
    else if (run.kind === 'hole') audit.hole += hi - lo;
    else audit.padding += hi - lo;
  }

  const report = node('div', '', 'projection-report');
  report.append(node('p', `摘要 ${short(artifact.digest)}… · ${blockBytes} B × ${blockCount} 输出块 · 原有效长度 ${artifact.valid_length} B · 末尾补零 ${artifact.padding_bytes} B`));
  report.append(node('p', `最后输出块 #${lastIndex}：块内有效 ${validInLast} B · 块内补零 ${blockBytes - validInLast} B`));

  const table = node('table');
  const head = table.createTHead().insertRow();
  for (const title of ['块内偏移', '长度(B)', '来源种类', '来源层', '原卷块']) head.append(node('th', title));
  const body = table.createTBody();
  for (const piece of pieces) {
    const row = body.insertRow();
    const lba = piece.lba === null ? '—' : piece.count > 1 ? `${piece.lba}–${piece.lba + piece.count - 1}` : String(piece.lba);
    for (const value of [String(piece.offset), String(piece.length), projectionLabels[piece.kind] ?? piece.kind,
      piece.source ? short(piece.source) : '—', lba]) row.append(node('td', value));
  }
  report.append(table);
  report.append(node('p', `零来源核对（最后块）：显式清零 ${audit.explicit_zero} B · 存放的全零数据 ${audit.stored_zero_data} B · 空洞 ${audit.hole} B · 补零 ${audit.padding} B`, 'audit'));

  const blob = new Blob([JSON.stringify(artifact, null, 2)], {type: 'application/json'});
  const download = node('a', '下载段投影 JSON（只带此文件即可离线核验复读）', 'download');
  download.href = URL.createObjectURL(blob);
  download.download = `strata-segment-${artifact.source.tip.slice(0, 12)}-s${artifact.selection.start_lba}-n${artifact.selection.length_blocks}-b${blockBytes}.json`;
  report.append(download);
  target.replaceChildren(report);
}
