/* global XHS_SYNC_CONFIG */
importScripts('config.js');
importScripts('config.local.js');

const DEBOUNCE_MS = 2500;
const DEBOUNCE_ALARM_MS = 8000;
const SITES = {
  xhs: {
    key: 'xhs',
    label: '小红书',
    cookieUrl: 'https://www.xiaohongshu.com/',
    domains: ['xiaohongshu.com'],
    keyCookies: ['web_session', 'a1', 'webid', 'gid'],
    periodAlarm: 'xhs-cookie-sync-5m',
    debounceAlarm: 'xhs-cookie-sync-debounce'
  },
  weibo: {
    key: 'weibo',
    label: '微博',
    cookieUrl: 'https://weibo.com/',
    domains: ['weibo.com', 'weibo.cn'],
    keyCookies: ['sub', 'subp', 'ssologinstate', 'xsrf-token', 'wbpsess', 'srt', 'alf', 'mlogin'],
    periodAlarm: 'weibo-cookie-sync-5m',
    debounceAlarm: 'weibo-cookie-sync-debounce'
  }
};
const SITE_KEYS = Object.keys(SITES);
const debounceTimers = {};
const inflightSync = {};
const lastSyncAt = {};

function ensurePeriodAlarm(site) {
  chrome.alarms.get(site.periodAlarm, (alarm) => {
    if (!alarm) {
      chrome.alarms.create(site.periodAlarm, { periodInMinutes: 5 });
    }
  });
}

function ensureAllPeriodAlarms() {
  SITE_KEYS.forEach((key) => ensurePeriodAlarm(SITES[key]));
}

function matchesSiteDomain(domain, site) {
  const host = String(domain || '').toLowerCase().replace(/^\./, '');
  if (!host) return false;
  return site.domains.some((d) => host === d || host.endsWith('.' + d));
}

function isSiteCookieChange(changeInfo, site) {
  const cookie = changeInfo && changeInfo.cookie;
  if (!cookie) return false;
  if (matchesSiteDomain(cookie.domain, site)) return true;
  const name = String(cookie.name || '').toLowerCase();
  return !cookie.domain && site.keyCookies.includes(name);
}

function scheduleDebouncedSync(site, reason) {
  if (debounceTimers[site.key]) clearTimeout(debounceTimers[site.key]);
  debounceTimers[site.key] = setTimeout(() => {
    debounceTimers[site.key] = null;
    syncSite(site.key, reason || 'auto');
  }, DEBOUNCE_MS);
  chrome.alarms.create(site.debounceAlarm, { when: Date.now() + DEBOUNCE_ALARM_MS });
}

function getSiteCookieHeader(site) {
  return new Promise((resolve, reject) => {
    chrome.cookies.getAll({ url: site.cookieUrl }, (cookies) => {
      const err = chrome.runtime.lastError;
      if (err) {
        reject(new Error(`读取${site.label} Cookie 失败`));
        return;
      }
      const list = (cookies || []).slice().sort((a, b) => {
        const ka = `${a.name}|${a.domain}|${a.path || '/'}`;
        const kb = `${b.name}|${b.domain}|${b.path || '/'}`;
        return ka < kb ? -1 : ka > kb ? 1 : 0;
      });
      resolve(list.map((c) => `${c.name}=${c.value}`).join('; '));
    });
  });
}

function syncSite(siteKey, source) {
  const site = SITES[siteKey];
  if (!site) return Promise.resolve({ ok: false, site: siteKey, message: '未知站点' });
  if (inflightSync[siteKey]) return inflightSync[siteKey];
  const now = Date.now();
  if (source === 'auto' && lastSyncAt[siteKey] && now - lastSyncAt[siteKey] < 8000) {
    return Promise.resolve({ ok: true, site: siteKey, message: '刚刚已同步' });
  }
  lastSyncAt[siteKey] = now;
  inflightSync[siteKey] = (async () => {
    try {
      const cookie = await getSiteCookieHeader(site);
      const res = await fetch(XHS_SYNC_CONFIG.receiverUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Sync-Token': XHS_SYNC_CONFIG.token
        },
        body: JSON.stringify({ site: siteKey, cookie, source: source || 'auto' })
      });
      let data = {};
      try {
        data = await res.json();
      } catch (e) {
        data = {};
      }
      if (!res.ok) {
        return Object.assign(
          { site: siteKey, ok: false, message: (data && data.message) || `接收口返回 ${res.status}` },
          data && data.status ? { status: data.status } : {}
        );
      }
      return Object.assign({ site: siteKey }, data || {});
    } catch (e) {
      return { site: siteKey, ok: false, unreachable: true, message: '本地接收口不可用，请确认 127.0.0.1:8766 已启动' };
    } finally {
      inflightSync[siteKey] = null;
    }
  })();
  return inflightSync[siteKey];
}

function syncAllSites(source) {
  return Promise.all(SITE_KEYS.map((key) => syncSite(key, source))).then((results) => ({ ok: true, results }));
}

async function fetchStatus() {
  try {
    const res = await fetch(XHS_SYNC_CONFIG.statusUrl, {
      headers: { 'X-Sync-Token': XHS_SYNC_CONFIG.token }
    });
    let data = {};
    try {
      data = await res.json();
    } catch (e) {
      data = {};
    }
    if (!res.ok) return { ok: false, message: (data && data.message) || `读取状态失败 ${res.status}` };
    return data;
  } catch (e) {
    return { ok: false, unreachable: true, message: '本地接收口不可用，请确认 127.0.0.1:8766 已启动' };
  }
}

chrome.cookies.onChanged.addListener((changeInfo) => {
  SITE_KEYS.forEach((key) => {
    const site = SITES[key];
    if (!isSiteCookieChange(changeInfo, site)) return;
    const reason = changeInfo && changeInfo.removed ? 'cookie-removed' : 'cookie-changed';
    scheduleDebouncedSync(site, reason);
  });
});

chrome.alarms.onAlarm.addListener((alarm) => {
  const name = alarm && alarm.name;
  for (const key of SITE_KEYS) {
    const site = SITES[key];
    if (name === site.periodAlarm) {
      syncSite(site.key, 'periodic');
      return;
    }
    if (name === site.debounceAlarm) {
      if (debounceTimers[site.key]) {
        clearTimeout(debounceTimers[site.key]);
        debounceTimers[site.key] = null;
      }
      syncSite(site.key, 'auto');
      return;
    }
  }
});

chrome.runtime.onInstalled.addListener(() => {
  ensureAllPeriodAlarms();
  syncAllSites('installed');
});

chrome.runtime.onStartup.addListener(() => {
  ensureAllPeriodAlarms();
  syncAllSites('startup');
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || typeof msg !== 'object') return false;
  if (msg.type === 'sync-now') {
    if (msg.site && SITES[msg.site]) {
      syncSite(msg.site, msg.source || 'popup').then((result) => sendResponse(result));
    } else {
      syncAllSites(msg.source || 'popup').then((result) => sendResponse(result));
    }
    return true;
  }
  if (msg.type === 'get-status') {
    fetchStatus().then((result) => sendResponse(result));
    return true;
  }
  return false;
});

ensureAllPeriodAlarms();
