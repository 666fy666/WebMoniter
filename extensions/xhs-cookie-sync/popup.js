const SITE_DEFS = [
  { key: 'xhs', label: '小红书' },
  { key: 'weibo', label: '微博' }
];

const SOURCE_LABELS = {
  auto: 'Cookie 变化自动同步',
  periodic: '每 5 分钟定时同步',
  installed: '扩展安装/更新',
  startup: '浏览器启动',
  popup: '立即同步',
  'cookie-changed': 'Cookie 变化自动同步',
  'cookie-removed': 'Cookie 清除后自动同步'
};

const els = {};
SITE_DEFS.forEach(({ key }) => {
  els[key] = {
    dot: document.getElementById(`${key}-dot`),
    state: document.getElementById(`${key}-state`),
    message: document.getElementById(`${key}-message`),
    source: document.getElementById(`${key}-source`),
    attempt: document.getElementById(`${key}-attempt`),
    success: document.getElementById(`${key}-success`),
    button: document.getElementById(`${key}-syncBtn`)
  };
});

function fmtTime(value) {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function renderSite(def, entry, raw) {
  const ui = els[def.key];
  const data = (entry && typeof entry === 'object') ? entry : {};
  const hasRecord = Boolean(data.at || data.last_success_at);
  const unreachable = Boolean(raw && raw.unreachable);
  if (data.ok === true) {
    ui.dot.className = 'dot ok';
    ui.state.textContent = '同步成功';
  } else if (hasRecord || data.ok === false) {
    ui.dot.className = 'dot bad';
    ui.state.textContent = '同步失败';
  } else if (unreachable) {
    ui.dot.className = 'dot neutral';
    ui.state.textContent = '接收口不可用';
  } else {
    ui.dot.className = 'dot neutral';
    ui.state.textContent = '尚无同步记录';
  }
  ui.message.textContent = data.message || (raw && raw.message) || '';
  ui.source.textContent = data.source ? (SOURCE_LABELS[data.source] || data.source) : '—';
  ui.attempt.textContent = fmtTime(data.at);
  ui.success.textContent = fmtTime(data.last_success_at);
}

function renderAll(raw) {
  const payload = raw || {};
  const sites = (payload.sites && typeof payload.sites === 'object') ? payload.sites : {};
  SITE_DEFS.forEach((def) => renderSite(def, sites[def.key], payload));
}

function loadStatus() {
  chrome.runtime.sendMessage({ type: 'get-status' }, (res) => {
    if (chrome.runtime.lastError) {
      renderAll({ ok: false, unreachable: true, message: '无法连接扩展后台，请重新加载扩展' });
      return;
    }
    renderAll(res || { ok: false, unreachable: true, message: '没有返回状态' });
  });
}

SITE_DEFS.forEach((def) => {
  const ui = els[def.key];
  ui.button.addEventListener('click', () => {
    ui.button.disabled = true;
    ui.button.textContent = '同步中…';
    chrome.runtime.sendMessage({ type: 'sync-now', site: def.key, source: 'popup' }, () => {
      loadStatus();
      ui.button.disabled = false;
      ui.button.textContent = `立即同步${def.label}`;
    });
  });
});

loadStatus();
