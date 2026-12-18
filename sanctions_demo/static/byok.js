'use strict';
(function () {
  const STORAGE_KEY = 'tradedocket_byok_config_v1';

  function parseStored(raw, remember) {
    if (!raw) return null;
    try {
      const obj = JSON.parse(raw);
      if (!obj || typeof obj !== 'object') return null;
      const api_key = String(obj.api_key || '').trim();
      const model = String(obj.model || '').trim();
      const base_url = String(obj.base_url || 'https://api.deepseek.com').trim();
      if (!api_key || !model) return null;
      return { api_key, model, base_url, remember: Boolean(remember) };
    } catch (_) {
      return null;
    }
  }

  function load() {
    try {
      const fromSession = parseStored(window.sessionStorage.getItem(STORAGE_KEY), false);
      if (fromSession) return fromSession;
    } catch (_) {}
    try {
      const fromLocal = parseStored(window.localStorage.getItem(STORAGE_KEY), true);
      if (fromLocal) return fromLocal;
    } catch (_) {}
    return null;
  }

  function clear() {
    try { window.sessionStorage.removeItem(STORAGE_KEY); } catch (_) {}
    try { window.localStorage.removeItem(STORAGE_KEY); } catch (_) {}
  }

  function save({ api_key, model, base_url, remember }) {
    const payload = JSON.stringify({
      api_key: String(api_key || '').trim(),
      model: String(model || '').trim(),
      base_url: String(base_url || 'https://api.deepseek.com').trim(),
    });
    clear();
    const store = remember ? window.localStorage : window.sessionStorage;
    store.setItem(STORAGE_KEY, payload);
    return load();
  }

  function isActive() {
    return Boolean(load()?.api_key);
  }

  function shouldAttachHeaders(path, method) {
    const m = String(method || 'GET').toUpperCase();
    if (m !== 'POST') return false;
    const p = String(path || '').split('?')[0];
    return (
      p === '/api/v2/runs' ||
      p === '/api/v2/byok/validate' ||
      p === '/api/live' ||
      /^\/api\/v2\/runs\/[^/]+\/(advance|fork)$/.test(p) ||
      /^\/api\/live\/[^/]+\/advance$/.test(p)
    );
  }

  function headersFor(path, method, explicitCfg) {
    if (!shouldAttachHeaders(path, method)) return {};
    const cfg = explicitCfg || load();
    if (!cfg || !cfg.api_key) return {};
    return {
      'X-User-API-Key': cfg.api_key,
      'X-User-Model': cfg.model || '',
      'X-User-Base-URL': cfg.base_url || 'https://api.deepseek.com',
    };
  }

  function maskKey(key) {
    const k = String(key || '').trim();
    if (!k) return '';
    if (k.length <= 8) return '••••';
    return `${k.slice(0, 3)}••••${k.slice(-4)}`;
  }

  function isQuotaTriggerCode(code) {
    return (
      code === 'free_quota_exceeded' ||
      code === 'global_daily_limit' ||
      code === 'run_step_limit'
    );
  }

  window.TradeDocketBYOK = {
    load,
    save,
    clear,
    isActive,
    headersFor,
    maskKey,
    isQuotaTriggerCode,
  };
})();
