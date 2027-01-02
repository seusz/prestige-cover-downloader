let makers = [];
let selected = new Set();
let logLines = [];
let currentMode = 'both';

const $ = id => document.getElementById(id);
const api = async (path, body) => {
  const opt = body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
  };
  const r = await fetch(path, opt);
  return r.json();
};

function fmt(n) { return (n || 0).toLocaleString('zh-CN'); }

function makerLabel(m) {
  if (m === 'prestige') return 'prestige (蚊香社)';
  if (m === 'dmm') return 'dmm (DMM 大厂)';
  if (m === 'hash') return 'hash (哈希媒体)';
  return m;
}

function renderMakers() {
  const box = $('maker-chips');
  box.innerHTML = '';
  makers.forEach(m => {
    const el = document.createElement('div');
    el.className = 'chip' + (selected.has(m) ? ' on' : '');
    el.textContent = makerLabel(m);
    el.onclick = () => {
      if (selected.has(m)) selected.delete(m); else selected.add(m);
      renderMakers(); refreshPreview();
    };
    box.appendChild(el);
  });
}

function getModes() {
  if (currentMode === 'both') return ['full', 'vertical'];
  return [currentMode];
}

function getConfigForm() {
  return {
    proxy: $('proxy').value.trim(),
    workers: Number($('workers').value) || 6,
    rate: Number($('rate').value) || 8,
    timeout: Number($('timeout').value) || 20,
    retries: Number($('retries').value) || 0,
    download_dir: $('download_dir').value.trim(),
    enable_dmm: $('enable_dmm').checked,
    allow_full_std: $('allow_full_std').checked,
    allow_vertical_std: $('allow_vertical_std').checked,
    strict_hd: $('strict_hd').checked,
    makers: Array.from(selected),
    modes: getModes(),
  };
}

function applyConfig(c) {
  $('proxy').value = c.proxy || '';
  $('workers').value = c.workers;
  $('rate').value = c.rate;
  $('timeout').value = c.timeout;
  $('retries').value = c.retries;
  $('download_dir').value = c.download_dir || '';
  $('enable_dmm').checked = c.enable_dmm !== false;
  $('allow_full_std').checked = !!c.allow_full_std;
  $('allow_vertical_std').checked = !!c.allow_vertical_std;
  $('strict_hd').checked = !!c.strict_hd;
  // 首次启动默认只选蚊香社等内置地址库，避免误触发 8 万项 DMM 全量下载
  selected = new Set((c.makers && c.makers.length)
    ? c.makers.filter(m => makers.includes(m))
    : makers.filter(m => m !== 'dmm'));
  if (c.modes && c.modes.length === 1) currentMode = c.modes[0];
  else currentMode = 'both';
  document.querySelectorAll('#mode-group button').forEach(b =>
    b.classList.toggle('active', b.dataset.mode === currentMode));
  renderMakers();
}

async function refreshPreview() {
  const r = await api('/api/preview', {makers: Array.from(selected), modes: getModes()});
  $('preview-count').textContent = fmt(r.pending);
}

async function refreshStatus() {
  const s = await api('/api/status');
  $('stat-catalog').textContent = fmt(s.catalog_items);
  $('stat-files').textContent = fmt(s.files_on_disk);
  $('stat-failed').textContent = fmt(s.record_failed);
  const badge = $('stat-state');
  badge.textContent = s.running ? (s.phase === 'resniff' ? '嗅探中' : '下载中') : '空闲';
  badge.classList.toggle('busy', s.running);
  $('btn-start').disabled = s.running;
  $('btn-stop').disabled = !s.running;
  $('btn-resniff').disabled = s.running;

  const total = s.total || 0;
  const skipped = s.skipped || 0;
  const done = (s.done || 0) + (s.failed || 0) + skipped;
  const pct = total ? Math.min(100, Math.round(done / total * 100)) : 0;
  $('progress-fill').style.width = pct + '%';
  $('progress-text').textContent = total
    ? `成功 ${fmt(s.done)} / 失败 ${fmt(s.failed)}${skipped ? ' / 未下载 ' + fmt(skipped) : ''} / 共 ${fmt(total)} (${pct}%)`
    : '空闲 · 点击「开始下载」启动';
  $('progress-current').textContent = s.current || '';
  return s;
}

async function refreshLogs() {
  const r = await api('/api/logs');
  if (r.logs.length) {
    logLines = logLines.concat(r.logs).slice(-400);
    const box = $('logbox');
    box.innerHTML = logLines.map(l =>
      `<div class="${l.includes('FAIL') ? 'fail' : ''}">${l.replace(/</g, '&lt;')}</div>`).join('');
    box.scrollTop = box.scrollHeight;
  }
}

async function refreshFailed() {
  const r = await api('/api/failed?limit=100');
  $('failed-count').textContent = `(${r.items.length})`;
  const box = $('failed-list');
  if (!r.items.length) { box.innerHTML = '<p class="empty">暂无失败记录</p>'; return; }
  box.innerHTML = r.items.slice(0, 40).map(it =>
    `<div class="failed-row"><code>${it.id} [${it.mode}]</code>` +
    `<span class="err" title="${it.error}">${it.error}</span>` +
    `<button class="mini" data-id="${it.id}">重嗅探</button></div>`).join('');
  box.querySelectorAll('button[data-id]').forEach(b => {
    b.onclick = async () => {
      const resniff = await api('/api/resniff', {item_ids: [b.dataset.id], retry_download: false});
      alert(resniff.message);
      refreshFailed(); refreshStatus(); refreshLogs();
    };
  });
}

async function init() {
  const s = await refreshStatus();
  makers = s.makers;
  applyConfig(s.config);
  $('save-tip').textContent = '';
  $('preview-count').textContent = fmt((await api('/api/preview', {})).pending);
  refreshFailed();
  refreshLogs();

  document.querySelectorAll('#mode-group button').forEach(b => {
    b.onclick = () => {
      currentMode = b.dataset.mode;
      document.querySelectorAll('#mode-group button').forEach(x => x.classList.toggle('active', x === b));
      refreshPreview();
    };
  });
  $('mk-all').onclick = () => { selected = new Set(makers); renderMakers(); refreshPreview(); };
  $('mk-none').onclick = () => { selected = new Set(); renderMakers(); refreshPreview(); };
  $('mk-prestige').onclick = () => { selected = new Set(['prestige']); renderMakers(); refreshPreview(); };
  $('mk-dmm').onclick = () => {
    if (!$('enable_dmm').checked) { $('enable_dmm').checked = true; }
    selected = new Set(['dmm']); renderMakers(); refreshPreview();
  };
  $('btn-preview').onclick = refreshPreview;
  $('btn-refresh-failed').onclick = refreshFailed;

  $('btn-save').onclick = async () => {
    const r = await api('/api/config', getConfigForm());
    if (!r.ok) { alert(r.message); return; }
    $('download_dir').value = r.config.download_dir;
    $('save-tip').textContent = '已保存 → ' + r.download_dir_abs;
    setTimeout(() => $('save-tip').textContent = '', 4000);
    const s = await refreshStatus();
    makers = s.makers;
    applyConfig(s.config);
    refreshPreview();
  };

  $('btn-browse').onclick = () => openDirBrowser($('download_dir').value.trim());
  $('btn-close-modal').onclick = () => { $('dir-modal').hidden = true; };
  $('btn-dir-go').onclick = () => loadDir($('dir-path').value.trim());
  $('dir-path').onkeydown = e => { if (e.key === 'Enter') loadDir($('dir-path').value.trim()); };
  $('btn-dir-pick').onclick = async () => {
    const p = $('dir-path').value.trim();
    if (!p) return;
    $('download_dir').value = p;
    $('dir-modal').hidden = true;
    const r = await api('/api/config', {download_dir: p});
    if (!r.ok) { alert(r.message); return; }
    $('save-tip').textContent = '下载目录已切换 → ' + r.download_dir_abs;
    setTimeout(() => $('save-tip').textContent = '', 4000);
    refreshStatus(); refreshPreview();
  };
  $('btn-start').onclick = async () => {
    await api('/api/config', getConfigForm());
    const r = await api('/api/start', {makers: Array.from(selected), modes: getModes()});
    if (!r.ok) alert(r.message);
    refreshStatus(); refreshLogs();
  };
  $('btn-stop').onclick = async () => {
    const r = await api('/api/stop', {});
    $('stop-tip').textContent = r.ok ? '已发出停止指令' : (r.message || '当前无运行任务');
    setTimeout(() => $('stop-tip').textContent = '', 3000);
    refreshStatus(); refreshLogs();
  };
  $('btn-resniff').onclick = async () => {
    await api('/api/config', getConfigForm());
    const r = await api('/api/resniff', {limit: 0, retry_download: false});
    if (!r.ok) alert(r.message);
    refreshFailed(); refreshStatus(); refreshLogs();
  };

  setInterval(async () => {
    const s = await refreshStatus();
    if (s.running || s.phase === 'resniff') {
      refreshLogs();
      refreshPreview();
    }
  }, 1500);
}
async function loadDir(path) {
  const r = await api('/api/list-dir?path=' + encodeURIComponent(path || ''));
  $('dir-hint').textContent = r.ok ? r.path : (r.error || '无法读取目录');
  const box = $('dir-list');
  if (!r.ok) { box.innerHTML = '<p class="empty">目录不可访问，请直接输入绝对路径</p>'; return; }
  $('dir-path').value = r.path;
  let html = '';
  if (r.parent) {
    html += `<div class="dir-item up" data-path="${r.parent.replace(/"/g, '&quot;')}">↑ 上级目录</div>`;
  }
  html += r.dirs.map(d =>
    `<div class="dir-item" data-path="${d.path.replace(/"/g, '&quot;')}"><span class="dir-ico"></span>${d.name}</div>`).join('');
  box.innerHTML = html || '<p class="empty">当前目录没有子目录</p>';
  box.querySelectorAll('.dir-item').forEach(el => {
    el.onclick = () => loadDir(el.dataset.path);
  });
}

function openDirBrowser(path) {
  $('dir-modal').hidden = false;
  loadDir(path);
}

init();
