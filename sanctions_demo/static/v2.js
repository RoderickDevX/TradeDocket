'use strict';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const list = value => Array.isArray(value) ? value : [];
const objectRows = value => list(value).filter(row => row && typeof row === 'object');
const I18N = window.SanctionI18n;
const BYOK = window.TradeDocketBYOK;
const isEn = () => Boolean(I18N?.isEn());
const campName = id => I18N ? I18N.map('campNames', id, id) : (CAMP_NAMES[id] || id);
const toolShort = id => I18N ? I18N.map('toolShort', id, id) : (TOOL_SHORT[id] || id);
const skillPlain = id => I18N ? I18N.map('skillPlain', id, id) : (SKILL_PLAIN[id] || id);
const requestLabel = id => I18N ? I18N.map('requestLabels', id, id) : (REQUEST_LABELS[id] || id);
const adjLabel = id => I18N ? I18N.map('adjustmentLabels', id, id) : (ADJUSTMENT_LABELS[id] || id);
const stagesPlain = () => I18N ? I18N.stages() : STAGES_PLAIN;

const CAMP_NAMES = {
  interest_group: '利益集团',
  congress: '国会两院',
  gov_decision: '政府审查与拍板',
  target_gov: '目标国政府',
};

const TOOL_SHORT = {
  tariff_301: '关税审查推演',
  entity_list: '出口管制推演',
  congress_bill: '国会立法推演',
};

const SKILL_PLAIN = {
  initiate_action: '发布立案公告',
  public_rebuttal: '发表公开声明',
  bilateral_consult: '发起双边磋商',
  targeted_retaliation: '发出精准反制信号',
  submit_comment: '提交书面意见',
  hearing_response: '听证补充答复',
  targeted_lobby: '向议员递交游说',
  congressional_letter: '发出议员联名信',
  congressional_inquiry: '提出公开质询',
  legislative_action: '提出或审议法案',
  review_question: '提出审查提问',
  review_recommendation: '给出逐项审查建议',
  final_decision: '作出最终模拟拍板',
  request_exemption: '申请个案豁免或出口许可',
  post_adjustment: '审批后续调整',
};

const OUTCOME_LABELS = {
  retain: '模拟保留',
  delete: '模拟删除',
  conditional_exempt: '附条件豁免',
  defer: '暂缓实施',
  needs_more_info: '待补充材料',
  list_entity: '列入实体清单',
  reject_listing: '暂不列入',
  conditional_license: '附条件许可',
  pass_and_sign: '通过并签署生效',
  amend_exemptions: '修改豁免条款',
  veto_or_stall: '搁置或否决',
};

const REQUEST_LABELS = {
  retain: '主张保留',
  delete: '请求删除',
  exempt: '申请豁免',
  oppose: '反对加税',
  license: '申请许可',
  grace_period: '申请宽限',
  keep_deferred: '维持暂缓',
  support_control: '支持从严管制',
  amend: '建议修订条款',
};

const ADJUSTMENT_LABELS = {
  approve_exemption: '批复个案豁免/许可',
  reject_exemption: '驳回豁免申请',
  escalate: '启动加码升级',
  negotiate_withdraw: '开启谈判缓和',
  trigger_re_evaluation: '触发重新评估',
};

const STAGES_PLAIN = [
  { id: '01_initiate', label: '发起立案' },
  { id: '02_evaluate', label: '评估与权衡' },
  { id: '03_decide', label: '最终拍板' },
  { id: '04_adjust', label: '后续调整' },
];

let currentRun = null;
let stageModelCfg = null;
let busy = false;
let expandedSteps = new Set();
let viewStep = null;         // null 表示实时最新步，数字 1..N 表示回放浏览到第 N 步
let replayTimer = null;
let focusedNodeId = null;    // 点击图谱节点（角色或 prod:hts）聚焦高亮
let showEdgeLabels = false;
let activeIntelTab = 'feed'; // 'feed' | 'products' | 'actors'

// 交互式图谱位置与缩放状态
let graphCaseKey = null;
let graphPositions = new Map(); // id -> { x, y }
let graphNodesCache = [];       // 最近一次渲染的节点数组，供自动适配视野缩放
let graphTransform = { x: 0, y: 0, scale: 1 };
let graphDrag = null;           // { mode: 'pan'|'node', nodeId?, startX, startY, origX, origY, moved }

function stopReplay() {
  if (replayTimer) {
    clearInterval(replayTimer);
    replayTimer = null;
  }
}

async function api(path, options = {}) {
  const { byokOverride, skipByok, ...fetchOpts } = options;
  const method = (fetchOpts.method || 'GET').toUpperCase();
  const useByok = Boolean(byokOverride) || Boolean(stageModelCfg?.public_demo && stageModelCfg?.byok_supported && !stageModelCfg?.readonly);
  const byokHeaders = (useByok && !skipByok && BYOK)
    ? BYOK.headersFor(path, method, byokOverride)
    : {};
  const res = await fetch(path, {
    ...fetchOpts,
    headers: { 'Content-Type': 'application/json', 'X-Demo-Action': 'local', ...byokHeaders, ...(fetchOpts.headers || {}) },
  });
  const data = await res.json().catch(() => ({ detail: isEn() ? 'Cannot connect to local demo server' : '无法连接本地演示服务' }));
  if (!res.ok) {
    const err = new Error(data.detail || (isEn() ? 'Request failed' : '操作未能完成'));
    err.status = res.status;
    err.code = data.code || '';
    err.quota = data.quota || null;
    throw err;
  }
  return data;
}

function updateStageModelButton() {
  const btn = $('#stage-cfg-btn');
  if (!btn || !stageModelCfg) return;
  if (stageModelCfg.public_demo && stageModelCfg.readonly) {
    btn.textContent = isEn() ? 'Demo Info' : '演示说明';
    return;
  }
  if (stageModelCfg.public_demo && stageModelCfg.byok_supported) {
    const saved = BYOK?.load();
    if (saved) {
      btn.textContent = isEn() ? `API: ${saved.model} · Unlimited` : `自定义 API (${saved.model})`;
      return;
    }
    const q = stageModelCfg.quota;
    if (q?.enabled) {
      if (q.global_daily_exhausted) {
        btn.textContent = isEn() ? 'Daily Cap · Set API' : '日额度已满 · 自配 API';
      } else if (q.remaining_free_runs > 0) {
        btn.textContent = isEn()
          ? `Free ${q.remaining_free_runs}/${q.max_free_runs} · Set API`
          : `免费 ${q.remaining_free_runs}/${q.max_free_runs} · 自配 API`;
      } else {
        btn.textContent = isEn()
          ? `0/${q.max_free_runs} Free · Set API`
          : `免费已满 · 自配 API`;
      }
      return;
    }
  }
  btn.textContent = isEn() ? 'Model Config' : '模型设置';
}

function setStageByokFeedback(msg, isOk = false) {
  const box = $('#st-byok-feedback');
  if (!box) return;
  box.textContent = msg || '';
  box.hidden = !msg;
  box.classList.toggle('ok', Boolean(isOk));
}

async function openStageModelConfigModal({ triggerCode = '' } = {}) {
  const cfg = await api('/api/v2/model-config');
  stageModelCfg = cfg;
  updateStageModelButton();
  if (cfg.public_demo && cfg.readonly) {
    openModal(
      isEn() ? 'Public Demo Mode' : '公开演示模式',
      isEn() ? 'Read-Only Showcase Environment' : '只读展示与审计回放环境',
      `
      <div class="cfg-status-banner ready">
        <span class="cfg-status-dot" aria-hidden="true"></span>
        <span>${isEn() ? `Public Demo (Read-Only) · Reference Model: ${esc(cfg.model)}` : `公开演示只读模式 · 参考模型：${esc(cfg.model)}`}</span>
      </div>
      <p class="cfg-security-note">${isEn()
        ? 'All archived simulations, interactive actor graph, 6-drawer isolation audits, 7 guardrails, and Drawer 6 held-out comparisons are fully accessible. Online API key modification and live LLM calls are disabled on the public demo server.'
        : '本页面完整开放全部已保存推演的交互式博弈图谱、6 抽屉信息隔离审计、7 条红线校验及抽屉 6 历史对照。为保护服务器安全与额度，公开演示站点已禁用在线改写模型密钥与删除存档。'}</p>
    `);
    return;
  }

  if (cfg.public_demo && cfg.byok_supported) {
    const saved = BYOK?.load();
    const quota = cfg.quota || {};
    const used = Number(quota.used_free_runs ?? 0);
    const max = Number(quota.max_free_runs ?? 3);
    const rem = Number(quota.remaining_free_runs ?? Math.max(0, max - used));

    let bannerClass = 'info';
    let bannerText = '';
    if (triggerCode === 'free_quota_exceeded' || (!saved && quota.enabled && rem <= 0)) {
      bannerClass = '';
      bannerText = isEn()
        ? `Free demo quota reached (${used}/${max} simulations). Enter your own DeepSeek or OpenAI-compatible API key below for unlimited runs; archived replays remain permanently free.`
        : `免费体验额度已用完（${used}/${max} 次推演）。填写你自己的 DeepSeek 或 OpenAI 兼容 API 密钥即可继续不限次推演；所有已有推演回放与历史对照仍永久免费。`;
    } else if (triggerCode === 'global_daily_limit' || (!saved && quota.global_daily_exhausted)) {
      bannerClass = '';
      bannerText = isEn()
        ? 'Daily public server quota reached. Enter your own API key below to continue running live simulations immediately.'
        : '今日公开演示全站免费额度已达上限。填入你自己的 API 密钥即可立即继续实时推演。';
    } else if (triggerCode === 'run_step_limit') {
      bannerClass = '';
      bannerText = isEn()
        ? 'This simulation reached the per-run free protection step cap. Configure your own API key below to continue.'
        : '本场推演已达免费单场步数保护上限，请配置你自己的 API 密钥继续推进。';
    } else if (saved) {
      bannerClass = 'ready';
      const scopeText = saved.remember
        ? (isEn() ? 'saved in browser' : '保存在本机浏览器')
        : (isEn() ? 'current tab only' : '仅当前标签页有效');
      bannerText = isEn()
        ? `Custom API Active · ${saved.model} (${BYOK.maskKey(saved.api_key)} · ${scopeText}) · Unlimited Runs`
        : `已启用自定义 API · ${saved.model}（密钥 ${BYOK.maskKey(saved.api_key)} · ${scopeText}）· 不限次数`;
    } else {
      bannerClass = 'info';
      bannerText = isEn()
        ? `Free Demo Quota: ${rem}/${max} simulations remaining (deducted once per run on its first live step; forks count as 1 run). You may also supply your own API key anytime.`
        : `公开演示免费额度：剩余 ${rem}/${max} 次推演（按场次计次，首次推进扣 1 次，Fork 分叉计 1 次）。也可随时填入自己的 API 密钥不限次使用。`;
    }

    const keyPlaceholder = saved
      ? (isEn() ? `Saved (${BYOK.maskKey(saved.api_key)}) — leave blank to keep` : `已保存（${BYOK.maskKey(saved.api_key)}），留空则保持不变`)
      : (isEn() ? 'Paste your sk-... key' : '粘贴你的 sk-... 密钥');

    openModal(
      isEn() ? 'Custom API Key (Browser Only)' : '配置自定义 API 密钥（仅浏览器保存）',
      isEn() ? 'Public Demo Quota & Bring Your Own Key' : '公开演示额度与自带 API 配置',
      `
      <div class="cfg-status-banner ${bannerClass}">
        <span class="cfg-status-dot" aria-hidden="true"></span>
        <span>${esc(bannerText)}</span>
      </div>
      <div id="st-byok-feedback" class="cfg-modal-feedback" hidden></div>
      <div class="cfg-form">
        <label class="cfg-field">
          <span class="cfg-label">${isEn() ? 'Base URL' : '接口地址 <small>Base URL</small>'}</span>
          <input id="st-byok-url" class="cfg-input" type="url" placeholder="https://api.deepseek.com" value="${esc(saved?.base_url || 'https://api.deepseek.com')}">
          <span class="cfg-help">${isEn() ? 'Supports DeepSeek or any public OpenAI-compatible HTTPS endpoint.' : '支持 DeepSeek 官方或任意兼容 OpenAI 的公网 HTTPS 地址。'}</span>
        </label>
        <label class="cfg-field">
          <span class="cfg-label">${isEn() ? 'Model Name' : '模型名称 <small>Model</small>'}</span>
          <input id="st-byok-model" class="cfg-input" type="text" placeholder="deepseek-chat" value="${esc(saved?.model || 'deepseek-chat')}">
        </label>
        <label class="cfg-field">
          <span class="cfg-label">${isEn() ? 'API Key' : 'API 密钥 <small>API Key</small>'}</span>
          <input id="st-byok-key" class="cfg-input" type="password" placeholder="${esc(keyPlaceholder)}">
        </label>
        <label class="cfg-remember-row">
          <input type="checkbox" id="st-byok-remember"${saved?.remember ? ' checked' : ''}>
          <span>${isEn() ? 'Remember in this browser (localStorage; otherwise cleared when you close this tab)' : '记住在本机浏览器（不勾选则仅当前标签页有效，关闭页面自动清除）'}</span>
        </label>
        <div class="cfg-actions">
          <button type="button" id="st-byok-save" class="primary-btn">${isEn() ? 'Save & Use Custom API' : '保存并使用自定义 API'}</button>
          <div class="cfg-actions-row">
            <button type="button" id="st-byok-test" class="cfg-secondary-btn">${isEn() ? 'Test Connection' : '测试连接'}</button>
            ${saved ? `<button type="button" id="st-byok-clear" class="cfg-secondary-btn">${isEn() ? 'Clear Custom Key' : '清除自定义密钥'}</button>` : ''}
          </div>
        </div>
      </div>
      <p class="cfg-security-note">${isEn()
        ? '🔒 Your API key stays strictly inside your browser and is transmitted ephemerally over HTTPS per step. Never persisted on the server or written to logs.'
        : '🔒 密钥仅保存在当前浏览器内，每次推演通过 HTTPS 请求头临时调用，绝不写入服务器磁盘或推演日志，且仅允许公网 HTTPS 地址。'}</p>
    `);
    return;
  }

  openModal(
    isEn() ? 'LLM Configuration' : '模型连接设置',
    isEn() ? 'Configure OpenAI-Compatible API' : '配置大模型接口',
    `
    <div class="cfg-status-banner ${cfg.ready ? 'ready' : ''}">
      <span class="cfg-status-dot" aria-hidden="true"></span>
      <span>${cfg.ready ? (isEn() ? `Connected · Active Model: ${esc(cfg.model)}` : `已连接就绪 · 当前模型：${esc(cfg.model)}`) : (isEn() ? 'API key not configured yet' : '尚未配置密钥 · 填写后即可开始推演')}</span>
    </div>
    <div class="cfg-form">
      <label class="cfg-field">
        <span class="cfg-label">${isEn() ? 'Base URL' : '接口地址 <small>Base URL</small>'}</span>
        <input id="st-cfg-url" class="cfg-input" type="url" placeholder="https://api.deepseek.com" value="${esc(cfg.base_url || 'https://api.deepseek.com')}">
        <span class="cfg-help">${isEn() ? 'Supports DeepSeek or any OpenAI-compatible HTTPS endpoint.' : '支持 DeepSeek 官方接口或兼容 OpenAI 的 HTTPS 地址。'}</span>
      </label>
      <label class="cfg-field">
        <span class="cfg-label">${isEn() ? 'Model Name' : '模型名称 <small>Model</small>'}</span>
        <input id="st-cfg-model" class="cfg-input" type="text" placeholder="deepseek-flash" value="${esc(cfg.model || 'deepseek-flash')}">
      </label>
      <label class="cfg-field">
        <span class="cfg-label">${isEn() ? 'API Key' : 'API 密钥 <small>API Key</small>'}</span>
        <input id="st-cfg-key" class="cfg-input" type="password" placeholder="${isEn() ? 'Paste sk-... key' : '粘贴你的 sk-... 密钥'}">
      </label>
      <div class="cfg-actions">
        <button type="button" id="st-cfg-save" class="primary-btn">${isEn() ? 'Save Configuration' : '保存模型设置'}</button>
      </div>
    </div>
    <p class="cfg-security-note">${isEn() ? '🔒 Stored locally in .env (0600); never written to simulation logs or exposed to the UI.' : '🔒 密钥仅保存在本机 <code>.env</code> 文件中，不会写入推演记录，也不会在页面上明文回显。'}</p>
  `);
}

function handleStageQuotaError(err) {
  if (err?.quota && stageModelCfg) {
    stageModelCfg = { ...stageModelCfg, quota: err.quota };
    updateStageModelButton();
  }
  if (stageModelCfg?.byok_supported && BYOK?.isQuotaTriggerCode(err?.code)) {
    openStageModelConfigModal({ triggerCode: err.code }).catch(() => {});
    return true;
  }
  return false;
}

function showError(msg) {
  const box = $('#stage-error');
  box.textContent = msg || '';
  box.hidden = !msg;
}

function openModal(kicker, title, html) {
  $('#modal-kicker').textContent = kicker;
  $('#modal-title').textContent = title;
  $('#modal-body').innerHTML = html;
  if (!$('#stage-modal').open) $('#stage-modal').showModal();
  $('#modal-body').scrollTop = 0;
}

function initials(label) {
  const clean = String(label || '').replace(/[^\w\u4e00-\u9fa5]/g, '');
  if (/^[A-Za-z]/.test(clean)) return clean.slice(0, 2).toUpperCase();
  return clean.slice(0, 2) || (isEn() ? 'AG' : '角');
}

function outcomeClass(code) {
  if (!code) return '';
  if (code === 'delete' || code === 'reject_listing' || code === 'exempt' || code === 'oppose' || code === 'license' || code === 'grace_period' || code === 'keep_deferred') return 'delete';
  if (code === 'needs_more_info' || code === 'defer') return 'pending';
  return 'retain';
}

function formatRationaleHtml(text) {
  const raw = String(text || '').trim();
  if (!raw) return '';
  let parts = raw.split(/\n+/).map(s => s.trim()).filter(Boolean);
  // 兼容旧运行记录中整段不分行的长公文：按分号拆成清晰要点
  if (parts.length === 1 && raw.length > 100 && raw.includes('；')) {
    parts = raw.split('；').map(s => s.trim().replace(/[。；;]+$/, '')).filter(Boolean);
  }
  if (parts.length <= 1) {
    return `<p class="msg-rationale-para">${esc(raw.replace(/^[•·\-]\s*/, ''))}</p>`;
  }
  return `<ul class="msg-rationale-list">${parts.map(p => `<li>${esc(p.replace(/^[•·\-]\s*/, ''))}</li>`).join('')}</ul>`;
}

function updateToggleAllBtn() {
  const btn = $('#feed-toggle-all-btn');
  if (!btn) return;
  const toggles = document.querySelectorAll('[data-toggle-step]');
  if (!toggles.length) {
    btn.hidden = true;
    return;
  }
  btn.hidden = false;
  const allOpen = Array.from(toggles).every(t => expandedSteps.has(Number(t.dataset.toggleStep)));
  btn.textContent = allOpen
    ? (isEn() ? 'Collapse All' : '收起全部理由')
    : (isEn() ? 'Expand All' : '展开全部理由');
  btn.dataset.allOpen = allOpen ? '1' : '0';
}

function collectStepPayloads(drawers) {
  const map = new Map();
  Object.entries(drawers || {}).forEach(([dname, list]) => {
    (list || []).forEach(entry => {
      if (entry.step && entry.payload) map.set(entry.step, { ...entry, _drawer: dname });
    });
  });
  return map;
}

function actorTone(actor, skillCode) {
  if (!actor) return 'gov';
  if (actor.camp === 'target_gov') return 'foreign';
  if (actor.camp === 'gov_decision') return 'gov';
  if (actor.stance === 'support_protection') return 'hawk';
  if (actor.stance === 'oppose_tariff') return 'dove';
  if (skillCode === 'targeted_retaliation') return 'foreign';
  return 'gov';
}

function visualTextWidth(text, cjkPx = 12) {
  let w = 0;
  for (const ch of String(text || '')) {
    w += /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/.test(ch) ? cjkPx : cjkPx * 0.56;
  }
  return w;
}

function shortNodeLabel(label) {
  let s = String(label || '')
    .replace('美国贸易代表办公室 ', '')
    .replace('目标国政府（', '')
    .replace('）', '')
    .replace('议员团体', '议员')
    .replace(' Americas', '')
    .replace('美国本土', '本土')
    .replace('美国农业/', '')
    .replace('跨部门审查委员会（', '')
    .replace('特定平板彩色电视', '平板彩色电视')
    .replace('医用超声扫描设备', '医用超声设备')
    .replace('高端芯片设计与EDA软件工具', '芯片EDA工具')
    .replace('商用光通信模块组件', '商用光通信组件')
    .replace('特定光伏多晶硅及组件供应链', '光伏多晶硅')
    .replace('特定纺织服装上游原料', '纺织上游原料')
    // Clean English institutional & product shorteners (zero mid-word truncation)
    .replace(/\s*\((Final Authority|Final Auth\.|Review Hub|Interagency Review|EN Demo|Target Gov|Target)\)/gi, '')
    .replace(/^Government of China$/i, 'Gov. of China')
    .replace(/^Government of /i, 'Gov. of ')
    .replace(/^European Commission\s*\(DG Trade\)$/i, 'EU Commission')
    .replace(/^European Commission$/i, 'EU Commission')
    .replace(/^EU Council & Commission$/i, 'EU Council & Comm.')
    .replace(/^EU Parliament\s*\(INTA Committee\)$/i, 'EU Parliament INTA')
    .replace(/^Interagency (Section )?301 Committee$/i, '301 Committee')
    .replace(/^End-User Review Committee\s*\(ERC\)$/i, 'ERC Review')
    .replace(/^Bureau of Industry and Security\s*\(BIS\)$/i, 'BIS')
    .replace(/^Import-Competing Caucus$/i, 'Import Caucus')
    .replace(/^Export-Market Caucus$/i, 'Export Caucus')
    .replace(/^Import Supply-Chain Caucus$/i, 'Supply-Chain Caucus')
    .replace(/^U\.S\. Soybean Export Council$/i, 'Soybean Assoc.')
    .replace(/^U\.S\. Machine Tool & Controls Assoc\.?$/i, 'Machine Tool Assoc.')
    .replace(/^U\.S\. Healthcare & Pharmacy Supply Assoc\.?$/i, 'Healthcare Assoc.')
    .replace(/^CNC Horizontal Lathes$/i, 'CNC Lathes')
    .replace(/^Automatic Thermostats$/i, 'Auto Thermostats')
    .replace(/^Retail Insulin Medications$/i, 'Retail Insulin')
    .replace(/^Medical Ultrasound Scanners$/i, 'Medical Ultrasound')
    .replace(/^Flat-Panel Color TVs$/i, 'Flat-Panel TVs')
    .replace(/^Advanced Semiconductor EDA & Core IP$/i, 'Semi. EDA & IP')
    .replace(/^5G Base-Station RF, Optical & Server Chips$/i, '5G Base-Station Chips')
    .replace(/^Consumer OS & Commercial App Ecosystem$/i, 'Consumer OS & Apps')
    .replace(/^U\.S\. Rural Carrier Legacy Network Maintenance$/i, 'Rural Carrier Networks')
    .replace(/^Chinese Electric & Plug-In Hybrid Vehicles$/i, 'Chinese EVs')
    .replace(/^Imported Crystalline Silicon Solar Cells$/i, 'Imported Solar Cells')
    .replace(/^Imported Assembled Solar Modules$/i, 'Imported Solar Modules')
    .replace(/^Low-Grade Unprocessed Nickel Ore.*$/i, 'Low-Grade Nickel Ore')
    .replace(/^High-Grade Unprocessed Nickel Ore$/i, 'High-Grade Nickel Ore')
    .replace(/^CBAM Carbon Levy on Imported Steel & Aluminum$/i, 'CBAM Steel & Alum.')
    .replace(/^CBAM Carbon Levy on Cement, Fertilizer & Power$/i, 'CBAM Cement & Fert.')
    .replace(/^Metallic Coated Automotive Steel.*$/i, 'Coated Auto Steel')
    .replace(/^Australian Barley.*$/i, 'Australian Barley')
    .replace(/^Australian Bottled Wine.*$/i, 'Australian Wine')
    .replace(/^Non-FTA Steel & Aluminum Shapes$/i, 'Non-FTA Steel & Alum.')
    .replace(/^Non-FTA Textiles, Apparel & Footwear$/i, 'Non-FTA Textiles')
    .replace(/^Non-FTA Plastics & Electrical Components$/i, 'Non-FTA Elec. Parts')
    .replace(/^Gallium Metal & Semiconductor Compounds$/i, 'Gallium Items')
    .replace(/^Germanium Metal & Optical Substrates$/i, 'Germanium Items')
    .replace(/^High-Purity Graphite Anode Material$/i, 'Graphite Anode')
    .replace(/^Retaliatory Tariffs & Quota Powers$/i, 'ACI Tariff & Quotas')
    .replace(/^Services, Procurement & IP Remedies$/i, 'ACI Services & IP')
    .replace(/^U\.S\. Heavy Motorcycles.*$/i, 'Heavy Motorcycles')
    .replace(/^U\.S\. Cotton Denim & Apparel$/i, 'Cotton Denim')
    .replace(/\bAssociation\b/gi, 'Assoc.')
    .replace(/\bCommittee\b/gi, 'Cmte.')
    .replace(/\bCorporation\b/gi, 'Corp.')
    .replace(/\bDepartment\b/gi, 'Dept.')
    .replace(/\bTechnologies\b/gi, 'Tech')
    .replace(/\bSemiconductor\b/gi, 'Semi.')
    .replace(/\bEquipment\b/gi, 'Equip.')
    .replace(/\bMedications\b/gi, 'Meds')
    .trim();
  if (/[\u4e00-\u9fa5]/.test(s)) {
    if (s.length > 13) s = s.slice(0, 12) + '…';
  } else if (s.length > 22) {
    // Word-boundary trim so English words never chop mid-word
    const cut = s.slice(0, 21);
    const lastSpace = cut.lastIndexOf(' ');
    s = (lastSpace >= 10 ? cut.slice(0, lastSpace) : cut).trim() + '…';
  }
  return s || label;
}

function tariffRate(value) {
  if (typeof value === 'string' && value.trim()) value = Number(value);
  return Number.isFinite(value) && value >= 0 ? value : null;
}

function proposedTariffRates(caseData) {
  if (caseData.tool_id !== 'tariff_301') return null;
  return new Map(list(caseData.products).map(p => [p.hts, tariffRate(p.proposed_additional_rate_pct)]));
}

function rateText(rate) {
  return rate === 0 ? '0%' : `+${rate}%`;
}

function withRate(label, rate) {
  if (rate == null) return label;
  return isEn() ? `${label} (${rateText(rate)})` : `${label}（${rateText(rate)}）`;
}

function raisedRateLabel(rate) {
  return isEn() ? `Raised to ${rate}%` : `上调至 ${rate}%`;
}

function outcomeLabel(code, rate) {
  const label = I18N ? I18N.map('outcomeLabels', code, code) : (OUTCOME_LABELS[code] || code);
  if (code === 'delete') return withRate(label, 0);
  return code === 'retain' ? withRate(label, rate) : label;
}

function compactEdgeOutcome(code, rate) {
  if (!isEn()) return outcomeLabel(code, rate);
  const map = {
    conditional_exempt: 'Exempt',
    defer: 'Defer',
    needs_more_info: 'More Info',
    list_entity: 'List',
    reject_listing: 'No List',
    conditional_license: 'Cond. License',
    pass_and_sign: 'Enact',
    amend_exemptions: 'Amend',
    veto_or_stall: 'Stall',
  };
  return map[code] || outcomeLabel(code, rate);
}

function computeStepTargets(stepItem, entry, c, resolvedSteps) {
  const payload = entry?.payload || {};
  const actors = c.actors || [];
  const committee = actors.find(a => a.sub_role === 'review_committee');
  const authority = actors.find(a => a.policy_update_authority) || actors.find(a => a.camp === 'gov_decision');
  const srcId = stepItem.actor_id;
  const skill = stepItem.skill_code;

  if (Array.isArray(payload.receivers) && payload.receivers.length) {
    return payload.receivers.filter(id => id !== srcId);
  }
  if (skill === 'submit_comment' || skill === 'hearing_response') {
    const t = committee || authority;
    return t && t.id !== srcId ? [t.id] : [];
  }
  if (skill === 'request_exemption') {
    return authority && authority.id !== srcId ? [authority.id] : [];
  }
  if (skill === 'review_question') {
    const nextSpec = resolvedSteps[stepItem.step];
    if (nextSpec && nextSpec.actor_id && nextSpec.actor_id !== srcId) return [nextSpec.actor_id];
    return actors.filter(a => a.camp === 'interest_group').slice(0, 2).map(a => a.id);
  }
  if (skill === 'review_recommendation') {
    return authority && authority.id !== srcId ? [authority.id] : [];
  }
  if (skill === 'targeted_retaliation') {
    const targets = actors
      .filter(a => a.group_type === 'export_dependent' || a.congress_type === 'export_market')
      .map(a => a.id);
    if (authority && !targets.includes(authority.id)) targets.push(authority.id);
    return targets;
  }
  if (skill === 'public_rebuttal' || skill === 'bilateral_consult' || skill === 'legislative_action') {
    return authority && authority.id !== srcId ? [authority.id] : [];
  }
  return [];
}

const GRAPH_W = 1280;
const GRAPH_H = 800;

function computeInitialGraphPositions(nodes, edges) {
  const CX = GRAPH_W / 2;
  const CY = GRAPH_H / 2;
  const pos = new Map();

  const govs = nodes.filter(n => n.type === 'gov');
  const products = nodes.filter(n => n.type === 'product');
  const foreigns = nodes.filter(n => n.type === 'foreign');
  const congresses = nodes.filter(n => n.isCongress);
  const hawks = nodes.filter(n => !n.isCongress && n.type === 'hawk');
  const doves = nodes.filter(n => !n.isCongress && n.type === 'dove');

  // 1. 顶部居中：目标国政府
  foreigns.forEach((n, i) => {
    const spread = foreigns.length === 1 ? 0 : (i - (foreigns.length - 1) / 2) * 260;
    pos.set(n.id, { x: CX + spread, y: 104 });
  });

  // 2. 中上部核心：审查中枢（左）与 最终拍板端（右）按职责稳定排序并拉开 280px 宽距
  const orderedGovs = [...govs].sort((a, b) => {
    const rank = n => (n.raw?.policy_update_authority ? 1 : (n.raw?.sub_role === 'review_committee' ? -1 : 0));
    return rank(a) - rank(b);
  });
  orderedGovs.forEach((n, i) => {
    const spread = orderedGovs.length === 1 ? 0 : (i - (orderedGovs.length - 1) / 2) * 280;
    pos.set(n.id, { x: CX + spread, y: 256 });
  });

  // 3. 中部宽弧：按支持从严(左) → 焦灼(中) → 呼吁豁免(右) 的通用关联重心排序标的物，兼容所有案例
  const isHawkSide = n => n.raw?.stance === 'support_protection' || n.raw?.congress_type === 'import_competing';
  const nonGovActors = nodes.filter(n => n.kind === 'actor' && n.type !== 'gov' && n.type !== 'foreign');
  const prodOrigIdx = new Map(products.map((p, idx) => [p.id, idx]));
  const orderedProds = [...products].sort((a, b) => {
    const score = p => {
      let hawkCnt = 0;
      let doveCnt = 0;
      nonGovActors.forEach(act => {
        const sc = act.raw?.product_scope || [];
        if (!sc.includes(p.hts)) return;
        if (isHawkSide(act)) hawkCnt += 1;
        else doveCnt += 1;
      });
      return (doveCnt - hawkCnt) + (prodOrigIdx.get(p.id) || 0) * 0.001;
    };
    return score(a) - score(b);
  });

  const prodCount = orderedProds.length;
  const prodMeta = new Map();
  orderedProds.forEach((n, i) => {
    const t = prodCount === 1 ? 0.5 : i / (prodCount - 1);
    let x = CX;
    let y = 468;
    if (prodCount === 2) {
      x = CX - 200 + i * 400;
      y = 468;
    } else if (prodCount === 3) {
      x = 340 + i * 300;
      // 略微上拱，给下方横向连线与中间节点留出充足垂直净空，避免三点共线穿心
      y = i === 1 ? 446 : 478;
    } else if (prodCount === 4) {
      x = 285 + i * 236;
      y = i % 2 === 0 ? 448 : 508;
    } else if (prodCount >= 5) {
      const span = Math.min(760, (prodCount - 1) * 190);
      x = CX - span / 2 + t * span;
      y = i % 2 === 0 ? 446 : 514;
    }
    pos.set(n.id, { x, y });
    prodMeta.set(n.hts, { x, t });
  });

  // 4. 按角色阵营与 product_scope 几何重心分翼落位（覆盖多/全标的物或居中标的物的角色自动落到底部对应重心下方）
  const leftWing = [];
  const rightUpper = [];
  const rightLower = [];
  const bottomBand = [];

  function scopeStats(n) {
    const sc = (n.raw?.product_scope || []).map(hts => prodMeta.get(hts)).filter(Boolean);
    if (!sc.length) return { count: 0, avgT: null, avgX: null, spansAcross: false };
    const ts = sc.map(s => s.t);
    const avgT = ts.reduce((a, b) => a + b, 0) / sc.length;
    const avgX = sc.reduce((a, b) => a + b.x, 0) / sc.length;
    const spansAcross = sc.length >= 2 && (Math.max(...ts) - Math.min(...ts)) >= 0.45;
    return { count: sc.length, avgT, avgX, spansAcross };
  }

  congresses.forEach(n => {
    const raw = n.raw || {};
    const st = scopeStats(n);
    if (isHawkSide(n)) leftWing.unshift(n);
    else if (raw.congress_type === 'export_market') rightUpper.push(n);
    else if (st.count && !st.spansAcross && st.avgT < 0.35) bottomBand.push({ node: n, targetX: st.avgX });
    else rightLower.unshift(n);
  });
  hawks.forEach(n => leftWing.push(n));
  doves.forEach(n => {
    const raw = n.raw || {};
    const st = scopeStats(n);
    if (raw.group_type === 'export_dependent' && !st.count) rightUpper.push(n);
    else if (st.count && (st.spansAcross || st.avgT <= 0.78)) bottomBand.push({ node: n, targetX: st.avgX });
    else rightLower.push(n);
  });

  function placeVertical(list, xBase, yStart, yEnd, curveDir, singleY) {
    if (!list.length) return;
    if (list.length === 1) {
      pos.set(list[0].id, { x: xBase, y: singleY ?? (yStart + yEnd) / 2 });
      return;
    }
    list.forEach((n, i) => {
      const t = i / (list.length - 1);
      const y = yStart + t * (yEnd - yStart);
      const arch = Math.sin(t * Math.PI) * 30 * curveDir;
      pos.set(n.id, { x: xBase + arch, y });
    });
  }

  placeVertical(leftWing, 128, 200, 565, -1, 360);
  placeVertical(rightUpper, 1025, 160, 305, 1, 225);
  placeVertical(rightLower, 1020, 445, 660, 1, 515);

  if (bottomBand.length) {
    bottomBand.sort((a, b) => a.targetX - b.targetX);
    const xs = bottomBand.map(b => Math.max(200, Math.min(930, b.targetX)));
    const minGap = 235;
    for (let i = 1; i < xs.length; i++) {
      if (xs[i] - xs[i - 1] < minGap) xs[i] = xs[i - 1] + minGap;
    }
    const overflow = xs[xs.length - 1] - 950;
    if (overflow > 0) {
      for (let i = 0; i < xs.length; i++) xs[i] -= overflow;
    }
    if (xs[0] < 165) {
      const span = Math.min(780, (xs.length - 1) * minGap);
      const start = CX - span / 2;
      for (let i = 0; i < xs.length; i++) {
        xs[i] = xs.length === 1 ? CX : start + (i / (xs.length - 1)) * span;
      }
    }
    bottomBand.forEach((b, i) => {
      pos.set(b.node.id, { x: xs[i], y: 684 });
    });
  }

  nodes.forEach((n, i) => {
    if (!pos.has(n.id)) {
      const a = (i / Math.max(1, nodes.length)) * Math.PI * 2;
      pos.set(n.id, { x: CX + Math.cos(a) * 360, y: CY + Math.sin(a) * 240 });
    }
  });

  // 40 次温和防重叠松弛（水平间距保底 215px、垂直间距保底 112px，确保中文标签清清爽爽绝不贴脸）
  const ids = nodes.map(n => n.id);
  for (let iter = 0; iter < 40; iter++) {
    for (let i = 0; i < ids.length; i++) {
      for (let j = i + 1; j < ids.length; j++) {
        const a = pos.get(ids[i]);
        const b = pos.get(ids[j]);
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const rx = dx / 215;
        const ry = dy / 112;
        const nd = Math.hypot(rx, ry) || 0.01;
        if (nd < 1.0) {
          const push = (1.0 - nd) * 0.35;
          const ux = (rx / nd) * 215 * push;
          const uy = (ry / nd) * 112 * push;
          a.x = Math.max(88, Math.min(GRAPH_W - 185, a.x - ux));
          a.y = Math.max(88, Math.min(GRAPH_H - 76, a.y - uy));
          b.x = Math.max(88, Math.min(GRAPH_W - 185, b.x + ux));
          b.y = Math.max(88, Math.min(GRAPH_H - 76, b.y + uy));
        }
      }
    }
  }
  return pos;
}

// 加码改变的是后续税率，早先的审查建议和裁决仍按各自当时的税率展示。
function productStatus(product, hts, rates) {
  const rec = product.committee_recommendation;
  const dec = product.final_decision;
  const adjustment = product.adjustment_action;
  const currentRate = rates ? tariffRate(product.additional_rate_pct) : null;
  const escalated = adjustment === 'escalate';
  const proposedRate = rates?.get(hts) ?? (dec === 'delete' || escalated ? null : currentRate);
  const decisionRate = dec === 'retain' && !escalated ? currentRate ?? proposedRate : proposedRate;
  const recommendationText = rec ? outcomeLabel(rec, proposedRate) : '';
  const decisionText = dec ? outcomeLabel(dec, decisionRate) : '';
  let adjustmentText = adjustment ? adjLabel(adjustment) : '';
  let statusText = decisionText;
  const previousRate = dec === 'delete' ? 0 : proposedRate ?? 0;
  if (escalated && currentRate != null && currentRate > previousRate) {
    adjustmentText = raisedRateLabel(currentRate);
    statusText = adjustmentText;
  } else if (!dec && proposedRate != null) {
    statusText = isEn() ? `Proposed ${rateText(proposedRate)}` : `拟议 ${rateText(proposedRate)}`;
  } else if (!dec) {
    statusText = isEn() ? 'Under Review' : '审查中';
  }
  return { proposedRate, decisionRate, rec, dec, recommendationText, decisionText, adjustmentText, statusText };
}

function productStatusesAtStep(d, payloadsByStep, effectiveStep) {
  const rates = proposedTariffRates(d.case);
  const products = d.state.products || {};
  const visible = new Map(Object.keys(products).map(hts => [hts, {}]));
  for (const item of list(d.state.action_log).slice(0, effectiveStep)) {
    const payload = payloadsByStep.get(item.step)?.payload || {};
    for (const row of objectRows(payload.product_recommendations)) {
      const product = visible.get(row.hts);
      if (product && row.recommendation) product.committee_recommendation = row.recommendation;
    }
    for (const row of objectRows(payload.product_decisions)) {
      const product = visible.get(row.hts);
      if (product && row.outcome) product.final_decision = row.outcome;
    }
    for (const row of objectRows(payload.product_adjustments)) {
      const product = visible.get(row.hts);
      if (!product) continue;
      product.adjustment_action = payload.adjustment_action;
      product.additional_rate_pct = row.new_additional_rate_pct;
    }
  }

  // 旧存档可能只有最终快照。回放早期步骤时只能使用已出现的记录。
  const statuses = new Map();
  for (const [hts, product] of visible) {
    const snapshot = products[hts];
    if (effectiveStep === d.state.next_index) {
      product.committee_recommendation ??= snapshot.committee_recommendation;
      product.final_decision ??= snapshot.final_decision;
      product.adjustment_action ??= snapshot.adjustment_action;
      product.additional_rate_pct ??= snapshot.additional_rate_pct;
    }
    statuses.set(hts, productStatus(product, hts, rates));
  }
  return statuses;
}

function buildGraphModel(d, payloadsByStep, effectiveStep, statuses) {
  const st = d.state;
  const c = d.case;
  const actors = c.actors || [];
  const products = st.products || {};
  const resolvedSteps = d.resolved_steps || c.workflow_plan || [];
  const visibleLog = (st.action_log || []).slice(0, effectiveStep);
  const actorsById = new Map(actors.map(a => [a.id, a]));

  const nodes = [];
  actors.forEach(a => {
    const type = actorTone(a);
    const radius = a.policy_update_authority ? 17 : (a.sub_role === 'review_committee' || a.camp === 'target_gov' ? 15 : (a.camp === 'congress' ? 13.5 : 12));
    nodes.push({
      id: a.id,
      kind: 'actor',
      type,
      isCongress: a.camp === 'congress',
      raw: a,
      label: shortNodeLabel(a.label),
      fullLabel: a.label,
      sub: a.policy_update_authority
        ? (isEn() ? 'Final Authority' : '最终拍板端')
        : (a.sub_role === 'review_committee' ? (isEn() ? 'Review Hub' : '审查中枢') : ''),
      r: radius,
    });
  });
  Object.entries(products).forEach(([hts, p]) => {
    nodes.push({
      id: `prod:${hts}`,
      hts,
      kind: 'product',
      type: 'product',
      label: shortNodeLabel(p.label),
      fullLabel: `${p.label} (${hts})`,
      sub: statuses.get(hts).statusText,
      r: 15,
    });
  });

  // 生成所有有向关系边（主体→主体 + 主体→标的物）
  const edges = [];
  const lastStepNum = visibleLog.length ? visibleLog[visibleLog.length - 1].step : -1;

  // 若还没推进任何步骤，只画极淡的背景关联细线（不贴重复标签，保持开场绝对清爽）
  if (!visibleLog.length) {
    actors.forEach(a => {
      if (a.camp === 'gov_decision') return; // 政府中枢与商品的审查线等正式立案后再出现
      (a.product_scope || []).forEach(hts => {
        if (products[hts]) {
          edges.push({
            id: `init_${a.id}_${hts}`,
            source: a.id,
            target: `prod:${hts}`,
            label: '',
            tone: actorTone(a),
            step: 0,
            initEdge: true,
            active: false,
            dashed: true,
          });
        }
      });
    });
  }

  visibleLog.forEach(item => {
    const entry = payloadsByStep.get(item.step);
    const payload = entry?.payload || {};
    const tone = actorTone(actorsById.get(item.actor_id), item.skill_code);
    const isActive = item.step === lastStepNum;
    const isPrivate = entry?._drawer === '03_lobby_and_pressure' && item.skill_code === 'targeted_lobby';
    const isDashed = isPrivate || item.skill_code === 'targeted_retaliation';

    const hasProdReqs = Array.isArray(payload.product_requests) && payload.product_requests.some(req => products[req.hts]);
    const isCommentWithProd = ['submit_comment', 'hearing_response', 'request_exemption'].includes(item.skill_code) && hasProdReqs;

    // 1. 主体 → 主体（精简去重：如果企业已有明确产品诉求，直接连向对应商品节点，不再叠画一条穿过商品的冗余线）
    let targets = isCommentWithProd ? [] : computeStepTargets(item, entry, c, resolvedSteps);
    // 国会联名信只保留发往政府决策端的施压主线，避免回射一串抄送线把画面拉乱
    if (item.skill_code === 'congressional_letter' && targets.length > 1) {
      const govTargets = targets.filter(tid => actorsById.get(tid)?.camp === 'gov_decision');
      if (govTargets.length) targets = [govTargets[0]];
    }
    const edgeLabel = isPrivate
      ? (isEn() ? 'Private Lobby' : '🔒私密游说')
      : item.skill_code === 'targeted_retaliation'
        ? (isEn() ? 'Retaliation' : '⚡精准反制')
        : item.skill_code === 'congressional_letter'
          ? (isEn() ? 'Hill Letter' : '📨联名施压')
          : item.skill_code === 'review_recommendation'
            ? (isEn() ? 'Interagency Rec' : '⚖️综合建议')
            : skillPlain(item.skill_code);
    targets.forEach((tid, idx) => {
      edges.push({
        id: `e_${item.step}_a_${idx}`,
        source: item.actor_id,
        target: tid,
        label: edgeLabel,
        tone,
        step: item.step,
        active: isActive,
        dashed: isDashed,
      });
    });

    // 2. 主体 → 标的物（诉求 / 审查建议 / 最终拍板；私密游说仅画向议员的暗线，避免同一步双线交叉）
    if (!isPrivate) {
      objectRows(payload.product_requests).forEach((req, idx) => {
        if (!products[req.hts]) return;
        edges.push({
          id: `e_${item.step}_r_${idx}`,
          source: item.actor_id,
          target: `prod:${req.hts}`,
          label: requestLabel(req.request),
          tone,
          step: item.step,
          active: isActive,
          dashed: false,
        });
      });
    }
    objectRows(payload.product_recommendations).forEach((rec, idx) => {
      if (!products[rec.hts]) return;
      edges.push({
        id: `e_${item.step}_rec_${idx}`,
        source: item.actor_id,
        target: `prod:${rec.hts}`,
        label: `${isEn() ? 'Rec: ' : '建议:'}${compactEdgeOutcome(rec.recommendation, statuses.get(rec.hts).proposedRate)}`,
        tone: 'gov',
        step: item.step,
        active: isActive,
        dashed: false,
      });
    });
    objectRows(payload.product_decisions).forEach((dec, idx) => {
      if (!products[dec.hts]) return;
      edges.push({
        id: `e_${item.step}_dec_${idx}`,
        source: item.actor_id,
        target: `prod:${dec.hts}`,
        label: `${isEn() ? 'Final: ' : '拍板:'}${compactEdgeOutcome(dec.outcome, statuses.get(dec.hts).decisionRate)}`,
        tone: 'gov',
        step: item.step,
        active: isActive,
        dashed: false,
      });
    });
  });

  // 合并同一对节点之间完全同向、同标签的重复历史边，避免重复拱线堆叠
  const dedupedEdges = [];
  const edgeSigMap = new Map();
  edges.forEach(e => {
    const sig = `${e.source}|${e.target}|${e.label}|${e.dashed ? 1 : 0}|${e.initEdge ? 1 : 0}`;
    const prev = edgeSigMap.get(sig);
    if (prev) {
      prev.step = Math.max(prev.step, e.step);
      prev.active = prev.active || e.active;
      return;
    }
    edgeSigMap.set(sig, e);
    dedupedEdges.push(e);
  });

  return { nodes, edges: dedupedEdges, lastItem: visibleLog[visibleLog.length - 1] || null };
}

function renderArena(d, payloadsByStep, effectiveStep, statuses = productStatusesAtStep(d, payloadsByStep, effectiveStep)) {
  const st = d.state;
  const c = d.case;
  const totalDone = st.next_index || 0;
  const actorsById = new Map((c.actors || []).map(a => [a.id, a]));
  const resolvedSteps = d.resolved_steps || c.workflow_plan || [];

  // 回放条状态
  const replayGroup = $('#arena-replay-group');
  const playBtn = $('#replay-play-btn');
  const prevBtn = $('#replay-prev-btn');
  const nextBtn = $('#replay-next-btn');
  const liveBtn = $('#replay-live-btn');
  const stepLbl = $('#replay-step-label');
  if (replayGroup) {
    replayGroup.hidden = totalDone < 2;
    if (playBtn) {
      playBtn.textContent = replayTimer
        ? (isEn() ? '⏸ Pause' : '⏸ 暂停')
        : (effectiveStep < totalDone ? (isEn() ? '▶ Resume' : '▶ 继续回放') : (isEn() ? '▶ Replay' : '▶ 演示回放'));
      playBtn.classList.toggle('playing', Boolean(replayTimer));
    }
    if (prevBtn) prevBtn.disabled = effectiveStep <= 1;
    if (nextBtn) nextBtn.disabled = effectiveStep >= totalDone;
    if (liveBtn) {
      liveBtn.hidden = viewStep == null || effectiveStep >= totalDone;
      liveBtn.textContent = isEn() ? 'Latest' : '回到最新';
    }
    if (stepLbl) stepLbl.textContent = isEn() ? `Step ${effectiveStep} / ${totalDone}` : `第 ${effectiveStep} / ${totalDone} 步`;
  }

  const { nodes, edges, lastItem } = buildGraphModel(d, payloadsByStep, effectiveStep, statuses);

  // 初始化或复用位置（切换案例时重置布局并自动居中填满画布）
  graphNodesCache = nodes;
  const caseKey = `${c.case_id}:${nodes.map(n => n.id).join(',')}`;
  if (graphCaseKey !== caseKey || !graphPositions.size) {
    graphCaseKey = caseKey;
    graphPositions = computeInitialGraphPositions(nodes, edges);
    fitGraphToNodes(nodes);
  }

  // 顶部字幕
  const captionEl = $('#arena-live-caption');
  if (captionEl) {
    if (!lastItem) {
      captionEl.textContent = isEn() ? 'Ready · Click Next to run Step 1' : '已载入全部主体与标的物 · 点击右下角按钮推进第 1 步';
    } else {
      const lastEntry = payloadsByStep.get(lastItem.step);
      const targets = computeStepTargets(lastItem, lastEntry, c, resolvedSteps);
      const srcName = shortNodeLabel(actorsById.get(lastItem.actor_id)?.label || lastItem.actor_id);
      const skillText = skillPlain(lastItem.skill_code);
      const targetStr = targets.length
        ? ` ➔ ${targets.slice(0, 2).map(id => shortNodeLabel(actorsById.get(id)?.label || id)).join(isEn() ? ', ' : '、')}${targets.length > 2 ? (isEn() ? '…' : '等') : ''}`
        : '';
      const modeTag = viewStep != null && effectiveStep < totalDone
        ? (isEn() ? `[Replay ${effectiveStep}/${totalDone}] ` : `【回放 ${effectiveStep}/${totalDone}】`)
        : (isEn() ? `Step ${lastItem.step}: ` : `第 ${lastItem.step} 步：`);
      captionEl.textContent = `${modeTag}${srcName} · ${skillText}${targetStr}`;
    }
  }

  // 节点聚焦浮条
  const filterBar = $('#arena-filter-bar');
  const nodeMap = new Map(nodes.map(n => [n.id, n]));
  if (filterBar) {
    if (focusedNodeId && nodeMap.has(focusedNodeId)) {
      const fn = nodeMap.get(focusedNodeId);
      filterBar.hidden = false;
      filterBar.innerHTML = `
        <span>${isEn() ? 'Focused:' : '聚焦节点：'} <strong>${esc(fn.fullLabel)}</strong></span>
        <div class="arena-filter-actions">
          ${fn.kind === 'actor' ? `<button type="button" class="arena-mini-btn" data-actor-info="${esc(fn.id)}">${isEn() ? 'Inspect Drawers' : '查看档案'}</button>` : ''}
          <button type="button" class="arena-mini-btn" id="arena-clear-focus-btn">${isEn() ? '✕ Clear Focus' : '✕ 取消聚焦'}</button>
        </div>
      `;
    } else {
      filterBar.hidden = true;
      filterBar.innerHTML = '';
    }
  }

  // 计算聚焦邻接集合
  const neighborSet = new Set();
  if (focusedNodeId) {
    neighborSet.add(focusedNodeId);
    edges.forEach(e => {
      if (e.source === focusedNodeId) neighborSet.add(e.target);
      if (e.target === focusedNodeId) neighborSet.add(e.source);
    });
  }

  // 统计每对节点间的多重边，自动分配宽弯曲弧度 + 错位标签位置，并运行 2D 碰撞检测彻底消除重合
  const pairTotals = new Map();
  edges.forEach(e => {
    const key = [e.source, e.target].sort().join('|');
    pairTotals.set(key, (pairTotals.get(key) || 0) + 1);
  });
  const pairSeen = new Map();

  // 预先建立所有节点（圆点+文字区）的避让矩形与几何信息，防止连线穿节点或标签遮挡
  const placedBoxes = [];
  const nodeObstacles = [];
  nodes.forEach(n => {
    const p = graphPositions.get(n.id);
    if (!p) return;
    const labelW = Math.min(185, Math.max(60, visualTextWidth(n.label, 14) + 10, visualTextWidth(n.sub, 11.5) + 10));
    const box = {
      x1: p.x - n.r - 6,
      y1: p.y - n.r - 6,
      x2: p.x + n.r + 12 + labelW,
      y2: p.y + (n.sub ? 24 : n.r + 6),
    };
    placedBoxes.push(box);
    nodeObstacles.push({
      id: n.id,
      x: p.x,
      y: p.y,
      r: n.r + (n.isCongress ? 5 : 0),
      lx1: p.x + n.r + 6,
      ly1: p.y - 12,
      lx2: p.x + n.r + 12 + labelW,
      ly2: p.y + (n.sub ? 22 : 10),
    });
  });

  function boxOverlaps(a, b) {
    return !(a.x2 < b.x1 || a.x1 > b.x2 || a.y2 < b.y1 || a.y1 > b.y2);
  }
  function quadPoint(x1, y1, cx, cy, x2, y2, t) {
    const mt = 1 - t;
    return {
      x: mt * mt * x1 + 2 * mt * t * cx + t * t * x2,
      y: mt * mt * y1 + 2 * mt * t * cy + t * t * y2,
    };
  }
  function segmentsCross(ax, ay, bx, by, cx, cy, dx, dy) {
    const rX = bx - ax;
    const rY = by - ay;
    const sX = dx - cx;
    const sY = dy - cy;
    const denom = rX * sY - rY * sX;
    if (Math.abs(denom) < 1e-6) return false;
    const qpX = cx - ax;
    const qpY = cy - ay;
    const t = (qpX * sY - qpY * sX) / denom;
    const u = (qpX * rY - qpY * rX) / denom;
    return t > 0.03 && t < 0.97 && u > 0.03 && u < 0.97;
  }
  function sampleQuad(x1, y1, cx, cy, x2, y2, segs = 6) {
    const pts = [];
    for (let i = 0; i <= segs; i++) {
      pts.push(quadPoint(x1, y1, cx, cy, x2, y2, i / segs));
    }
    return pts;
  }
  function polylinesCross(ptsA, ptsB) {
    for (let i = 0; i < ptsA.length - 1; i++) {
      const a1 = ptsA[i];
      const a2 = ptsA[i + 1];
      for (let j = 0; j < ptsB.length - 1; j++) {
        const b1 = ptsB[j];
        const b2 = ptsB[j + 1];
        if (segmentsCross(a1.x, a1.y, a2.x, a2.y, b1.x, b1.y, b2.x, b2.y)) return true;
      }
    }
    return false;
  }
  function buildCurveEndpoints(p1, p2, r1, r2, cnx, cny, offset) {
    const mx = (p1.x + p2.x) / 2 + cnx * offset;
    const my = (p1.y + p2.y) / 2 + cny * offset;
    const sdx = mx - p1.x;
    const sdy = my - p1.y;
    const sd = Math.hypot(sdx, sdy) || 1;
    const edx = p2.x - mx;
    const edy = p2.y - my;
    const ed = Math.hypot(edx, edy) || 1;
    const x1 = p1.x + (sdx / sd) * r1;
    const y1 = p1.y + (sdy / sd) * r1;
    const x2 = p2.x - (edx / ed) * r2;
    const y2 = p2.y - (edy / ed) * r2;
    const cx = (x1 + x2) / 2 + cnx * offset;
    const cy = (y1 + y2) / 2 + cny * offset;
    return { x1, y1, cx, cy, x2, y2 };
  }

  let edgesSvg = '';
  let labelsSvg = '';

  const edgeGeoms = [];
  const placedCurves = [];

  // 先布多重平行边，再按连线长度从短到长布单边：短边优先直连，长边自动整段绕开中间节点并避免与同源边交叉
  const routingOrder = [...edges].sort((a, b) => {
    const ka = [a.source, a.target].sort().join('|');
    const kb = [b.source, b.target].sort().join('|');
    const ma = (pairTotals.get(ka) || 1) > 1 ? 0 : 1;
    const mb = (pairTotals.get(kb) || 1) > 1 ? 0 : 1;
    if (ma !== mb) return ma - mb;
    const pa1 = graphPositions.get(a.source);
    const pa2 = graphPositions.get(a.target);
    const pb1 = graphPositions.get(b.source);
    const pb2 = graphPositions.get(b.target);
    const da = pa1 && pa2 ? Math.hypot(pa2.x - pa1.x, pa2.y - pa1.y) : 0;
    const db = pb1 && pb2 ? Math.hypot(pb2.x - pb1.x, pb2.y - pb1.y) : 0;
    return da - db;
  });

  routingOrder.forEach(e => {
    const p1 = graphPositions.get(e.source);
    const p2 = graphPositions.get(e.target);
    if (!p1 || !p2) return;
    const n1 = nodeMap.get(e.source);
    const n2 = nodeMap.get(e.target);
    const r1 = (n1?.r || 12) + (n1?.isCongress ? 7 : 3);
    const r2 = (n2?.r || 12) + (n2?.isCongress ? 11 : 7);

    const dx = p2.x - p1.x;
    const dy = p2.y - p1.y;
    const dist = Math.hypot(dx, dy) || 1;
    const ux = dx / dist;
    const uy = dy / dist;

    const key = [e.source, e.target].sort().join('|');
    const totalSame = pairTotals.get(key) || 1;
    const idxSame = pairSeen.get(key) || 0;
    pairSeen.set(key, idxSame + 1);

    const nx = -uy;
    const ny = ux;
    // 统一法向量朝向，确保双向平行边对称分向两侧而不会叠在同一侧
    const canonSign = e.source < e.target ? 1 : -1;
    const cnx = nx * canonSign;
    const cny = ny * canonSign;

    let chosenGeom = null;
    let chosenPts = null;

    if (totalSame > 1) {
      const curveOffset = (idxSame - (totalSame - 1) / 2) * 78;
      chosenGeom = buildCurveEndpoints(p1, p2, r1, r2, cnx, cny, curveOffset);
      chosenPts = sampleQuad(chosenGeom.x1, chosenGeom.y1, chosenGeom.cx, chosenGeom.cy, chosenGeom.x2, chosenGeom.y2, 6);
    } else {
      const candidates = [0, 28, -28, 64, -64, 102, -102, 144, -144];
      let bestScore = Infinity;
      candidates.forEach(offset => {
        const g = buildCurveEndpoints(p1, p2, r1, r2, cnx, cny, offset);
        const pts = sampleQuad(g.x1, g.y1, g.cx, g.cy, g.x2, g.y2, 8);
        let score = Math.abs(offset) * 0.45;

        // 整段多点采样避障（而非只查中点 t=0.5），彻底避免曲线穿过第三方节点或压住其文字
        for (let k = 1; k < pts.length - 1; k++) {
          const pt = pts[k];
          if (pt.x < 36 || pt.x > GRAPH_W - 36 || pt.y < 36 || pt.y > GRAPH_H - 36) {
            score += 600;
          }
          for (const ob of nodeObstacles) {
            if (ob.id === e.source || ob.id === e.target) continue;
            const dNode = Math.hypot(pt.x - ob.x, pt.y - ob.y);
            const safeR = ob.r + 32;
            if (dNode < safeR) {
              score += 5000 + (safeR - dNode) * 45;
            }
            if (pt.x >= ob.lx1 && pt.x <= ob.lx2 && pt.y >= ob.ly1 && pt.y <= ob.ly2) {
              score += 150;
            }
          }
        }

        // 避免与同源/同目标的兄弟边在中途相交，并尽量少与已放置的边交叉
        for (const prev of placedCurves) {
          const sharesEndpoint = prev.source === e.source || prev.target === e.target || prev.source === e.target || prev.target === e.source;
          if (polylinesCross(pts, prev.pts)) {
            score += sharesEndpoint ? 1800 : 120;
          }
        }

        if (score < bestScore) {
          bestScore = score;
          chosenGeom = g;
          chosenPts = pts;
        }
      });
    }

    placedCurves.push({ source: e.source, target: e.target, pts: chosenPts });
    const { x1, y1, cx, cy, x2, y2 } = chosenGeom;

    const isFocusEdge = !focusedNodeId || e.source === focusedNodeId || e.target === focusedNodeId;
    const isFocusHit = Boolean(focusedNodeId && isFocusEdge);
    const edgeCls = [
      'g-edge',
      `tone-${e.tone}`,
      e.initEdge ? 'init-edge' : '',
      e.active ? 'active' : '',
      isFocusHit ? 'focus-hit' : '',
      e.dashed ? 'dashed' : '',
      !isFocusEdge ? 'dimmed' : '',
    ].filter(Boolean).join(' ');
    const marker = e.initEdge ? '' : ((e.active || isFocusHit) ? `url(#garrow-${e.tone})` : 'url(#garrow-muted)');
    edgesSvg += `<path class="${edgeCls}" data-source="${esc(e.source)}" data-target="${esc(e.target)}" data-tone="${esc(e.tone)}" d="M ${x1.toFixed(1)} ${y1.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${x2.toFixed(1)} ${y2.toFixed(1)}" ${marker ? `marker-end="${marker}"` : ''} />`;

    edgeGeoms.push({ e, x1, y1, cx, cy, x2, y2, nx, ny, totalSame, idxSame, isFocusEdge });
  });

  // 焦点优先放置标签：默认只显示「当前步」与「点击聚焦节点」的边标签；开启全部标签时若无不重叠空位则跳过历史边，绝不遮盖节点
  edgeGeoms
    .sort((a, b) => (b.e.active ? 1 : 0) - (a.e.active ? 1 : 0))
    .forEach(g => {
      const { e, x1, y1, cx, cy, x2, y2, nx, ny, totalSame, idxSame, isFocusEdge } = g;
      const isFocusedEdge = Boolean(focusedNodeId && isFocusEdge && !e.initEdge);
      const shouldLabel = Boolean(e.label && !e.initEdge && (e.active || isFocusedEdge || showEdgeLabels));
      if (!shouldLabel) return;

      const text = e.label || '';
      const w = Math.max(46, visualTextWidth(text, 11.2) + 14);
      const h = 19;
      const pad = 4;

      // 多重平行边默认错开 t 位置（如 0.34 与 0.66），单边默认居中 0.50
      const baseT = totalSame === 1
        ? 0.5
        : (0.32 + (idxSame / Math.max(1, totalSame - 1)) * 0.36);

      const tCandidates = [baseT, 0.5, 0.36, 0.64, 0.28, 0.72, 0.42, 0.58];
      const perpCandidates = [0, 22, -22, 42, -42];
      let chosen = null;

      outer:
      for (const perp of perpCandidates) {
        for (const t of tCandidates) {
          const pt = quadPoint(x1, y1, cx, cy, x2, y2, t);
          const lx = pt.x + nx * perp;
          const ly = pt.y + ny * perp;
          const box = {
            x1: lx - w / 2 - pad,
            y1: ly - h / 2 - pad,
            x2: lx + w / 2 + pad,
            y2: ly + h / 2 + pad,
          };
          if (!placedBoxes.some(b => boxOverlaps(box, b))) {
            chosen = { lx, ly, box };
            break outer;
          }
        }
      }
      if (!chosen) {
        if (!e.active && !isFocusedEdge) return;
        const pt = quadPoint(x1, y1, cx, cy, x2, y2, baseT);
        chosen = {
          lx: pt.x,
          ly: pt.y,
          box: { x1: pt.x - w / 2, y1: pt.y - h / 2, x2: pt.x + w / 2, y2: pt.y + h / 2 },
        };
      }
      placedBoxes.push(chosen.box);

      labelsSvg += `
        <g class="g-edge-label ${!isFocusEdge ? 'dimmed' : ''}" data-source="${esc(e.source)}" data-target="${esc(e.target)}" transform="translate(${chosen.lx.toFixed(1)}, ${chosen.ly.toFixed(1)})">
          <rect class="g-edge-label-bg ${e.active ? 'active' : ''}" x="${(-w / 2).toFixed(1)}" y="-9.5" width="${w.toFixed(1)}" height="19" rx="4" />
          <text class="g-edge-label-text ${e.active ? 'active' : ''}" x="0" y="3.5" text-anchor="middle">${esc(text)}</text>
        </g>
      `;
    });

  // 渲染节点（4色学术盘 + 形状区分：政府/企业实心圆、国会两院双环圆、标的物圆角方块）
  let nodesSvg = '';
  nodes.forEach(n => {
    const p = graphPositions.get(n.id);
    if (!p) return;
    const isSpeaker = lastItem && lastItem.actor_id === n.id;
    const isFocused = focusedNodeId === n.id;
    const dimmed = focusedNodeId && !neighborSet.has(n.id);
    const cls = [
      'g-node',
      `type-${n.type}`,
      isSpeaker ? 'speaking' : '',
      isFocused ? 'focused' : '',
      dimmed ? 'dimmed' : '',
    ].filter(Boolean).join(' ');

    const shapeSvg = n.kind === 'product'
      ? `<rect class="g-node-rect" x="${(-n.r).toFixed(1)}" y="${(-n.r).toFixed(1)}" width="${(n.r * 2).toFixed(1)}" height="${(n.r * 2).toFixed(1)}" rx="5" />`
      : `${n.isCongress ? `<circle class="g-node-ring" r="${n.r + 5}" />` : ''}<circle class="g-node-circle" r="${n.r}" />`;
    const labelOffset = n.r + (n.isCongress ? 11 : 8);

    nodesSvg += `
      <g class="${cls}" data-graph-node="${esc(n.id)}" transform="translate(${p.x.toFixed(1)}, ${p.y.toFixed(1)})">
        ${isSpeaker ? `<circle class="g-node-halo" r="${n.r + 4}" />` : ''}
        ${shapeSvg}
        <text class="g-node-label" x="${labelOffset}" y="5">${esc(n.label)}</text>
        ${n.sub ? `<text class="g-node-sub" x="${labelOffset}" y="20">${esc(n.sub)}</text>` : ''}
      </g>
    `;
  });

  $('#stage-arena-svg').innerHTML = `
    <svg class="graph-svg" id="graph-svg-root" viewBox="0 0 ${GRAPH_W} ${GRAPH_H}" preserveAspectRatio="xMidYMid meet">
      <defs>
        <marker id="garrow-hawk" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#b8423e" />
        </marker>
        <marker id="garrow-dove" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#167a70" />
        </marker>
        <marker id="garrow-foreign" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#bd7418" />
        </marker>
        <marker id="garrow-gov" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#234768" />
        </marker>
        <marker id="garrow-muted" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
          <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#9eb0c2" />
        </marker>
      </defs>
      <rect class="graph-hit-bg" x="-4000" y="-4000" width="9000" height="9000" />
      <g id="graph-viewport" transform="translate(${graphTransform.x.toFixed(1)}, ${graphTransform.y.toFixed(1)}) scale(${graphTransform.scale.toFixed(3)})">
        <g class="g-edges-layer">${edgesSvg}</g>
        <g class="g-labels-layer">${labelsSvg}</g>
        <g class="g-nodes-layer">${nodesSvg}</g>
      </g>
    </svg>
  `;
}

function renderActors(actors, activeActorId) {
  $('#stage-actor-count').textContent = isEn() ? `${actors.length}` : `${actors.length} 位`;
  const groups = new Map();
  actors.forEach(a => {
    const camp = a.camp || 'other';
    if (!groups.has(camp)) groups.set(camp, []);
    groups.get(camp).push(a);
  });
  let html = '';
  for (const [camp, items] of groups.entries()) {
    html += `<div class="camp-title">${esc(campName(camp))}</div>`;
    items.forEach(a => {
      const isActive = a.id === activeActorId;
      const roleNote = a.policy_update_authority
        ? (isEn() ? 'Final Decision Authority' : '最终拍板端')
        : (a.sub_role === 'review_committee' ? (isEn() ? 'Interagency Review Body' : '审查建议端') : campName(camp));
      html += `
        <button type="button" class="actor-item ${isActive ? 'active' : ''}" data-actor-info="${esc(a.id)}">
          <span class="avatar">${esc(initials(a.label))}</span>
          <span><strong>${esc(a.label)}</strong><small>${esc(roleNote)}</small></span>
          ${isActive ? '<span class="active-dot" aria-hidden="true"></span>' : ''}
        </button>
      `;
    });
  }
  $('#stage-actor-list').innerHTML = html;
}

function renderProducts(d, payloadsByStep, effectiveStep, totalSteps, statuses) {
  const st = d.state;
  const c = d.case;
  const products = st.products || {};
  const actorsById = new Map((c.actors || []).map(a => [a.id, a]));
  const visibleLog = (st.action_log || []).slice(0, effectiveStep);

  $('#products-sub').textContent = effectiveStep === 0
    ? (isEn() ? 'Initial state before Step 1' : '推演开始前的初始状态')
    : (viewStep != null && effectiveStep < st.next_index)
      ? (isEn() ? `Replaying Step ${effectiveStep} / ${st.next_index}` : `回放至第 ${effectiveStep} / ${st.next_index} 步`)
      : effectiveStep >= totalSteps
        ? (isEn() ? 'Final state at simulation completion' : '本轮推演结束时状态')
        : (isEn() ? `Stakeholder balance through Step ${effectiveStep}` : `截至第 ${effectiveStep} 步的拉锯态势`);

  // 基于真实已发生的步骤统计每个标的物的「支持保留/从严」vs「呼吁删除/豁免」参与方
  const tally = new Map();
  Object.keys(products).forEach(hts => tally.set(hts, {
    pro: new Map(),
    con: new Map(),
  }));

  visibleLog.forEach(item => {
    const entry = payloadsByStep.get(item.step);
    const payload = entry?.payload || {};
    const actor = actorsById.get(item.actor_id);
    const aShort = shortNodeLabel(actor?.label || item.actor_id);

    // 1. 显式 product_requests
    const touched = new Set();
    objectRows(payload.product_requests).forEach(req => {
      const bucket = tally.get(req.hts);
      if (!bucket) return;
      touched.add(req.hts);
      if (req.request === 'retain' || req.request === 'support_control') {
        bucket.pro.set(item.actor_id, aShort);
      } else {
        bucket.con.set(item.actor_id, aShort);
      }
    });

    // 2. 两院联名信 / 游说 / 立法提案按其关注商品范围计入（不重复计数）
    if (actor && ['congressional_letter', 'targeted_lobby', 'legislative_action', 'submit_comment'].includes(item.skill_code)) {
      (actor.product_scope || []).forEach(hts => {
        if (touched.has(hts)) return;
        const bucket = tally.get(hts);
        if (!bucket) return;
        if (actor.stance === 'support_protection') bucket.pro.set(item.actor_id, aShort);
        else if (actor.stance === 'oppose_tariff') bucket.con.set(item.actor_id, aShort);
      });
    }
  });

  const prodEntries = Object.entries(products);
  const countBadge = $('#products-count-badge');
  if (countBadge) countBadge.textContent = `${prodEntries.length}`;

  // 顶部迷你标的物速览条（始终可见，点击聚焦图谱中的对应标的物节点）
  const strip = $('#intel-products-strip');
  if (strip) {
    strip.innerHTML = prodEntries.map(([hts, p]) => {
      const { dec, statusText } = statuses.get(hts);
      return `
        <button type="button" class="mini-prod-pill" data-focus-node="prod:${esc(hts)}">
          <span class="mini-prod-name">${esc(shortNodeLabel(p.label))}</span>
          <span class="mini-prod-st ${outcomeClass(dec)}">${esc(statusText)}</span>
        </button>
      `;
    }).join('');
  }

  $('#stage-products').innerHTML = prodEntries.map(([hts, p]) => {
    const t = tally.get(hts);
    const { dec, rec, recommendationText, statusText, decisionText, adjustmentText } = statuses.get(hts);

    const proArr = Array.from(t.pro.values());
    const conArr = Array.from(t.con.values());
    const totalVoices = proArr.length + conArr.length;
    const proPct = totalVoices ? Math.round((proArr.length / totalVoices) * 100) : 50;
    const conPct = totalVoices ? 100 - proPct : 50;

    const tugHtml = totalVoices
      ? `
        <div class="tug-box">
          <div class="tug-labels">
            <span class="tug-hawk">${isEn() ? '▲ Pro-Sanction' : '▲ 主张加税/从严'} <strong>${proArr.length}</strong></span>
            <span class="tug-dove"><strong>${conArr.length}</strong> ${isEn() ? 'Seek Relief ▼' : '呼吁删减/豁免 ▼'}</span>
          </div>
          <progress class="tug-progress" value="${proArr.length}" max="${totalVoices}" aria-label="Stakeholder balance"></progress>
          <div class="tug-actors">
            ${proArr.map(n => `<span class="tug-tag hawk">${esc(n)}</span>`).join('')}
            ${conArr.map(n => `<span class="tug-tag dove">${esc(n)}</span>`).join('')}
          </div>
        </div>
      `
      : `<div class="tug-empty">${isEn() ? 'Awaiting stakeholder submissions…' : '等待各方就该标的物表态…'}</div>`;

    return `
      <div class="product-card ${dec ? 'decided ' + outcomeClass(dec) : ''}">
        <div class="prod-top">
          <div>
            <h3>${esc(p.label)}</h3>
            <span class="product-code">${esc(hts)}</span>
          </div>
          <span class="prod-pill ${outcomeClass(dec)}">${esc(statusText)}</span>
        </div>
        ${tugHtml}
        <div class="prod-detail">
          <div><span>${isEn() ? 'Review Rec.' : '审查建议'}</span><strong class="${rec ? 'verdict-' + outcomeClass(rec) : ''}">${esc(recommendationText || (isEn() ? 'Pending' : '待审查'))}</strong></div>
          <div><span>${isEn() ? 'Final Decision' : '最终拍板'}</span><strong class="${dec ? 'verdict-' + outcomeClass(dec) : ''}">${esc(decisionText || (isEn() ? 'Pending' : '待拍板'))}</strong></div>
          ${adjustmentText ? `<div><span>${isEn() ? 'Post-Adj.' : '后续调整'}</span><strong>${esc(adjustmentText)}</strong></div>` : ''}
        </div>
      </div>
    `;
  }).join('');
}

function renderFeed(d, payloadsByStep, effectiveStep, statuses) {
  const st = d.state;
  const c = d.case;
  const steps = d.resolved_steps || c.workflow_plan;
  const actorsById = new Map(c.actors.map(a => [a.id, a]));
  const foldersByStep = new Map();
  (d.step_folders || []).forEach(name => {
    const m = name.match(/^step_(\d+)_/);
    if (m) foldersByStep.set(Number(m[1]), name);
  });

  const contextHtml = `
    <div class="context-card">
      <strong>${isEn() ? `Initial Case Context (Cutoff ${(c.initial_cutoff || '').slice(0, 10)})` : `初始提案背景（截点 ${esc((c.initial_cutoff || '').slice(0, 10))}）`}</strong>
      ${esc(c.cutoff_note || '')}
      <div><button type="button" class="context-link" id="open-facts-btn">${isEn() ? `Inspect Official Pre-Cutoff Facts (${(c.facts || []).length}) ↗` : `查看全部官方公开事实（${(c.facts || []).length} 条） ↗`}</button></div>
    </div>
  `;

  const completed = (st.action_log || []).slice(0, effectiveStep);
  const bStep = d.branch_step_index ?? c.branch_after_index ?? 0;
  let cardsHtml = '';
  if (!completed.length && !busy) {
    cardsHtml = `<p class="empty-guide">${isEn() ? 'No steps executed yet. Click the blue button below to advance Step 1.' : '各方尚未开始发言。点击下方蓝色按钮，推进第 1 步。'}</p>`;
  } else {
    cardsHtml = completed.map((item, idx) => {
      const actor = actorsById.get(item.actor_id) || { label: item.actor_id };
      const entry = payloadsByStep.get(item.step);
      const payload = entry?.payload || {};
      const drawer = entry?._drawer || '';
      const folder = foldersByStep.get(item.step);
      const isLatest = idx === completed.length - 1 && !busy;
      const skillName = skillPlain(item.skill_code);
      const isExpanded = expandedSteps.has(item.step);
      const tone = actorTone(actor, item.skill_code);
      const isRetaliation = item.skill_code === 'targeted_retaliation';
      const isVerdict = item.skill_code === 'final_decision' || item.skill_code === 'review_recommendation';
      const targets = computeStepTargets(item, entry, c, steps);

      // 聚焦过滤（支持聚焦角色节点或 prod:<hts> 标的物节点）
      let isFocusMatch = true;
      if (focusedNodeId) {
        if (focusedNodeId.startsWith('prod:')) {
          const targetHts = focusedNodeId.slice(5);
          const touchedHts = new Set([
            ...objectRows(payload.product_requests).map(r => r.hts),
            ...objectRows(payload.product_recommendations).map(r => r.hts),
            ...objectRows(payload.product_decisions).map(r => r.hts),
            ...(actor.product_scope || []),
          ]);
          isFocusMatch = touchedHts.has(targetHts);
        } else {
          isFocusMatch = item.actor_id === focusedNodeId || targets.includes(focusedNodeId);
        }
      }

      // 阵营立场标 + 渠道保密标（4色学术口径，国会两院附加明确身份说明）
      const isCong = actor.camp === 'congress';
      const stanceBadge = tone === 'hawk'
        ? `<span class="stance-pill hawk">${isEn() ? (isCong ? '▲ Congress · Hawk' : '▲ Hawk / Pro-Sanction') : (isCong ? '▲ 国会 · 保护派' : '▲ 保护/强硬派')}</span>`
        : tone === 'dove'
          ? `<span class="stance-pill dove">${isEn() ? (isCong ? '▼ Congress · Relief' : '▼ Dove / Relief') : (isCong ? '▼ 国会 · 豁免/出口派' : '▼ 反对/豁免派')}</span>`
          : tone === 'foreign'
            ? `<span class="stance-pill foreign">${isEn() ? (isRetaliation ? '⚡ Targeted Retaliation' : 'Foreign Actor') : (isRetaliation ? '⚡ 精准反制冲击' : '外方博弈')}</span>`
            : `<span class="stance-pill gov">${isEn() ? (item.skill_code === 'final_decision' ? 'Final Authority' : 'Official Procedure') : (item.skill_code === 'final_decision' ? '最终拍板' : '官方程序')}</span>`;

      let channelBadge = '';
      if (drawer === '03_lobby_and_pressure' && item.skill_code === 'targeted_lobby') {
        channelBadge = `<span class="channel-pill secret" title="Drawer 3 RBAC: hidden from target government">${isEn() ? '🔒 Private Lobby · Hidden from Target Gov' : '🔒 私密游说 · 外方不可见'}</span>`;
      } else if (drawer === '03_lobby_and_pressure' && item.skill_code === 'congressional_letter') {
        channelBadge = `<span class="channel-pill pressure">${isEn() ? '📨 Congressional Pressure' : '📨 两院施压'}</span>`;
      } else if (drawer === '05_gov_internal' && item.skill_code === 'review_recommendation') {
        channelBadge = `<span class="channel-pill internal">${isEn() ? '🏛️ Gov Internal (Drawer 5)' : '🏛️ 政府内部审查'}</span>`;
      } else if (drawer === '02_public_record') {
        channelBadge = `<span class="channel-pill public">${isEn() ? '📢 Public Record (Drawer 2)' : '📢 公开听证'}</span>`;
      }

      // 指向性箭头条（谁对谁施压 / 游说 / 反制）
      let routeLineHtml = '';
      if (targets.length && !['initiate_action', 'final_decision', 'post_adjustment'].includes(item.skill_code)) {
        const targetNames = targets.map(id => shortNodeLabel(actorsById.get(id)?.label || id)).join(isEn() ? ', ' : '、');
        routeLineHtml = `<div class="msg-route-line"><span>${esc(shortNodeLabel(actor.label))}</span><span class="route-arrow">── ${esc(skillName)} ──▶</span><strong>${esc(targetNames)}</strong></div>`;
      }

      // 一眼看懂的结构化关键标签
      const chips = [];
      objectRows(payload.product_requests).forEach(req => {
        const pName = st.products?.[req.hts]?.label || req.hts;
        const reqText = requestLabel(req.request);
        chips.push(`<span class="msg-chip ${outcomeClass(req.request)}">${esc(pName)} · ${esc(reqText)}</span>`);
      });
      if (payload.adjustment_action) {
        const adjText = adjLabel(payload.adjustment_action);
        chips.push(`<span class="msg-chip retain">${isEn() ? 'Adjustment: ' : '调整：'}${esc(adjText)}</span>`);
        if (c.tool_id === 'tariff_301' && payload.adjustment_action === 'escalate') {
          for (const row of objectRows(payload.product_adjustments)) {
            const rate = tariffRate(row.new_additional_rate_pct);
            if (rate == null) continue;
            const name = st.products?.[row.hts]?.label || row.hts;
            chips.push(`<span class="msg-chip retain">${esc(name)} · ${raisedRateLabel(rate)}</span>`);
          }
        }
      }
      if (list(payload.retaliation_targets).length) {
        chips.push(`<span class="msg-chip warn">${isEn() ? '⚡ Retaliation Targets: ' : '⚡ 瞄准反制产业：'}${esc(payload.retaliation_targets.join(isEn() ? ', ' : '、'))}</span>`);
      }
      const chipsHtml = chips.length ? `<div class="msg-chips">${chips.join('')}</div>` : '';

      // 逐产品裁决 / 建议
      const prodRows = objectRows(payload.product_recommendations || payload.product_decisions);
      let prodCompactHtml = '';
      let prodDetailHtml = '';
      if (prodRows.length) {
        const outcomeBadge = row => {
          const code = row.recommendation || row.outcome;
          const status = statuses.get(row.hts);
          const rate = row.recommendation ? status?.proposedRate : status?.decisionRate;
          return `<span class="outcome-badge ${outcomeClass(code)}">${esc(outcomeLabel(code, rate))}</span>`;
        };
        prodCompactHtml = `<div class="outcome-compact-list">` + prodRows.map(r => {
          const pName = st.products?.[r.hts]?.label || r.hts;
          return `
            <span class="outcome-compact-item">
              <span class="outcome-compact-name">${esc(pName)}</span>
              ${outcomeBadge(r)}
            </span>
          `;
        }).join('') + `</div>`;

        prodDetailHtml = `<div class="outcome-grid">` + prodRows.map(r => {
          const pName = st.products?.[r.hts]?.label || r.hts;
          const subPoints = [
            r.rationale ? `<div><strong>${isEn() ? 'Rationale:' : '核心理由：'}</strong> ${esc(r.rationale)}</div>` : '',
            r.policy_effectiveness ? `<div><strong>${isEn() ? 'Policy Link:' : '政策关联：'}</strong> ${esc(r.policy_effectiveness)}</div>` : '',
            r.domestic_costs ? `<div><strong>${isEn() ? 'Domestic Costs:' : '国内成本：'}</strong> ${esc(r.domestic_costs)}</div>` : '',
          ].filter(Boolean).join('');
          return `
            <div class="outcome-row">
              <div class="outcome-row-head">
                <strong>${esc(pName)}</strong>
                ${outcomeBadge(r)}
              </div>
              ${subPoints ? `<div class="outcome-row-body">${subPoints}</div>` : ''}
            </div>
          `;
        }).join('') + `</div>`;
      }

      const hasDetail = Boolean(payload.rationale || prodDetailHtml);
      const evIds = Array.isArray(payload.evidence_ids) ? payload.evidence_ids : [];
      const evPreview = evIds.length
        ? `<span class="msg-ev-hint"><span class="msg-ev-label">${isEn() ? 'Evidence' : '依据'}</span>${evIds.slice(0, 3).map(id => `<code>${esc(id)}</code>`).join('')}${evIds.length > 3 ? `<span class="muted">${isEn() ? `+${evIds.length - 3}` : `等 ${evIds.length} 项`}</span>` : ''}</span>`
        : '';

      const detailBodyHtml = hasDetail
        ? `<div class="msg-detail-body" data-detail-step="${item.step}" ${isExpanded ? '' : 'hidden'}>
             ${payload.rationale ? formatRationaleHtml(payload.rationale) : ''}
             ${prodDetailHtml}
           </div>`
        : '';

      // 第 bStep 步后插入醒目的「关键博弈分叉拐点」导演卡
      let forkDividerHtml = '';
      if (d.has_branch_point && bStep > 0 && item.step === bStep) {
        const sibCount = (d.sibling_runs || []).length;
        forkDividerHtml = `
          <div class="fork-milestone-card">
            <div class="fork-milestone-left">
              <span class="fork-milestone-badge">${isEn() ? `🔀 SHA-256 Branch Point · Step ${bStep} Sealed` : `🔀 博弈分叉拐点 · 第 ${bStep} 步锚点已锁定`}</span>
              <p>${isEn() ? `First ${bStep} steps are immutably shared. Fork a counterfactual branch changing one policy variable.` : `前 ${bStep} 步事实与游说完全一致，可从此分叉改变单一变量（如中方反制或审查权重）观察平行结局。`}</p>
            </div>
            <div class="fork-milestone-actions">
              <button type="button" class="branch-add-btn" data-open-fork="1">${isEn() ? '+ Fork Branch' : '+ 分叉平行情景'}</button>
              ${sibCount >= 2 ? `<button type="button" class="branch-compare-btn" data-open-compare="1">${isEn() ? '⚖️ Compare & Drawer 6' : '⚖️ 对比路线与历史'}</button>` : ''}
            </div>
          </div>
        `;
      }

      return `
        <article class="msg-row tone-${tone} ${isLatest ? 'latest' : ''} ${isRetaliation ? 'shock' : ''} ${isVerdict ? 'verdict' : ''} ${!isFocusMatch ? 'dimmed' : ''}">
          <div class="msg-card tone-${tone} ${isRetaliation ? 'shock' : ''} ${isVerdict ? 'verdict' : ''}">
            <div class="msg-meta">
              <button type="button" class="msg-actor" data-actor-info="${esc(item.actor_id)}">${esc(actor.label)}</button>
              ${stanceBadge}
              ${channelBadge}
              <span class="msg-step-num">${isEn() ? `Step ${item.step}` : `第 ${item.step} 步`}</span>
            </div>
            ${routeLineHtml}
            <p class="msg-summary">${esc(item.summary)}</p>
            ${chipsHtml}
            ${prodCompactHtml}
            ${detailBodyHtml}
            <div class="msg-card-bar">
              <div class="msg-card-bar-left">
                ${hasDetail ? `<button type="button" class="msg-toggle-btn" data-toggle-step="${item.step}" aria-expanded="${isExpanded ? 'true' : 'false'}">${isExpanded ? (isEn() ? '▾ Hide Rationale' : '▾ 收起理由') : (isEn() ? '▸ Rationale' : '▸ 展开理由')}</button>` : ''}
                ${evPreview}
              </div>
              ${folder ? `<button type="button" class="msg-audit-btn" data-step-modal="${esc(folder)}">${isEn() ? 'Audit ↗' : '完整核查 ↗'}</button>` : ''}
            </div>
          </div>
        </article>
        ${forkDividerHtml}
      `;
    }).join('');
  }

  let waitingHtml = '';
  if (busy && st.next_index < steps.length) {
    const nextStep = steps[st.next_index];
    const nextActor = actorsById.get(nextStep.actor_id) || { label: nextStep.actor_id };
    const nextSkill = skillPlain(nextStep.resolved_skill || nextStep.skill_code);
    waitingHtml = `
      <div class="waiting-card" id="waiting-card">
        <strong>${isEn() ? `Waiting for "${esc(nextActor.label)}" — ${esc(nextSkill)}…` : `正在等待「${esc(nextActor.label)}」${esc(nextSkill)}…`}</strong>
        <p class="muted mt-4">${isEn() ? 'Output will appear here once validated; the simulation will not auto-advance.' : '完成后会显示在这里，不会自动跳到下一步。'}</p>
      </div>
    `;
  }

  $('#stage-feed').innerHTML = contextHtml + cardsHtml + waitingHtml;
  updateToggleAllBtn();
  if (viewStep == null && !replayTimer && !focusedNodeId) {
    const target = $('#waiting-card') || (busy ? null : $('#stage-feed .msg-row.latest'));
    if (target && completed.length > 1) target.scrollIntoView({ block: 'nearest' });
  }
}

function shortRouteLabel(caseObj, sib, idx) {
  if (sib.custom_variable_note) return `${isEn() ? 'Var: ' : '对照：'}${sib.custom_variable_note.slice(0, 14)}${sib.custom_variable_note.length > 14 ? '…' : ''}`;
  if (sib.condition === 'baseline') return isEn() ? 'Baseline' : '基线实验';
  const raw = caseObj.conditions?.[sib.condition]?.label || sib.condition;
  const paren = raw.match(/\(([^)]+)\)/);
  if (isEn() && paren) {
    const inner = paren[1].trim();
    return inner.length > 20 ? inner.slice(0, 19) + '…' : inner;
  }
  const head = raw.split(/[：:]/)[0].trim();
  if (head.length > 18) return head.slice(0, 17) + '…';
  return head || (isEn() ? `Branch ${idx + 1}` : `对照路线 ${idx + 1}`);
}

function renderBranchBar(d) {
  const bar = $('#stage-branch-bar');
  if (!d.has_branch_point) {
    bar.hidden = true;
    bar.innerHTML = '';
    return;
  }
  bar.hidden = false;
  const siblings = d.sibling_runs || [];
  const bStep = d.branch_step_index ?? d.case.branch_after_index ?? 0;

  if (d.fork_block_reason) {
    const reasonText = isEn()
      ? 'This run cannot be forked from the current branch point (start a fresh baseline run to fork a paired branch).'
      : d.fork_block_reason;
    bar.innerHTML = `<span class="branch-hint-text">${esc(reasonText)}</span>`;
    return;
  }

  if (siblings.length <= 1) {
    bar.innerHTML = `
      <div class="branch-bar-left">
        <span class="branch-hint-text">${isEn() ? `Shared SHA-256 branch point reached at Step ${bStep}. Fork a counterfactual branch changing a single variable.` : `已到达第 ${bStep} 步分叉点（前 ${bStep} 步已锁定保存），现在可以拆出第二条路线、只改一个变量做对照。`}</span>
      </div>
      <button type="button" id="open-fork-modal-btn" class="branch-add-btn">${isEn() ? '+ Fork Counterfactual Branch' : '+ 从这里拆出对照路线'}</button>
    `;
    return;
  }

  const tabsHtml = siblings.map((s, idx) => {
    const isCurrent = s.run_id === d.manifest.run_id;
    const label = shortRouteLabel(d.case, s, idx);
    const fullCond = d.case.conditions?.[s.condition]?.label || s.condition;
    const meta = s.locked ? (isEn() ? '✓' : '已锁') : `${s.step_count}/${s.total_steps}`;
    return `
      <button type="button" class="branch-tab ${isCurrent ? 'active' : ''}" data-switch-run="${esc(s.run_id)}" title="${esc(fullCond)}">
        <span>${isEn() ? `#${idx + 1} ` : `路线 ${idx + 1} · `}${esc(label)}</span>
        <span class="branch-tab-meta">${esc(meta)}</span>
      </button>
    `;
  }).join('');

  const lockedCount = siblings.filter(s => s.locked).length;
  bar.innerHTML = `
    <div class="branch-bar-left">
      <span class="branch-hint-text">${isEn() ? `Paired (Step ${bStep}):` : `同源路线（共享前 ${bStep} 步）：`}</span>
      ${tabsHtml}
    </div>
    <div class="branch-actions">
      <button type="button" id="open-compare-modal-btn" class="branch-compare-btn">${isEn() ? `⚖️ Compare & Drawer 6 (${lockedCount}/${siblings.length})` : `⚖️ 对比路线与历史结果（${lockedCount}/${siblings.length} 已锁）`}</button>
      <button type="button" id="open-fork-modal-btn" class="branch-add-btn">${isEn() ? '+ Fork' : '+ 再拆对照线'}</button>
    </div>
  `;
}

async function renderCompareResult(runAId, runBId) {
  const box = $('#cmp-result-box');
  if (!box) return;
  if (!runAId || !runBId || runAId === runBId) {
    box.innerHTML = `<p class="muted">${isEn() ? 'Please select two distinct locked branches to compare.' : '请选择两条不同的已锁定路线进行对照。'}</p>`;
    return;
  }
  box.innerHTML = `<p class="muted">${isEn() ? 'Verifying SHA-256 branch fingerprints and generating comparison…' : '正在核验双场指纹并生成对照…'}</p>`;
  try {
    const cmp = await api(`/api/v2/compare?run_a=${encodeURIComponent(runAId)}&run_b=${encodeURIComponent(runBId)}`);
    const fields = isEn()
      ? {
          committee_recommendation: 'Review Rec.',
          final_decision: 'Final Decision',
          additional_rate_pct: 'Additional Rate',
          adjustment_action: 'Post-Adjustment',
        }
      : {
          committee_recommendation: '审查建议',
          final_decision: '最终裁决',
          additional_rate_pct: '附加税率',
          adjustment_action: '后续调整',
        };
    const rates = proposedTariffRates(currentRun.case);
    const renderOutcome = (hts, result) => {
      const { recommendationText, decisionText, adjustmentText } = productStatus(result, hts, rates);
      const rate = tariffRate(result.additional_rate_pct);
      return `
        <div>${fields.committee_recommendation}: ${esc(recommendationText || (isEn() ? 'N/A' : '无记录'))}</div>
        <div>${fields.final_decision}: ${esc(decisionText || (isEn() ? 'Pending' : '未拍板'))}</div>
        ${rates ? `<div>${fields.additional_rate_pct}: ${rate == null ? (isEn() ? 'N/A' : '无记录') : rate + '%'}</div>` : ''}
        <div>${fields.adjustment_action}: ${esc(adjustmentText || (isEn() ? 'None' : '无记录'))}</div>
      `;
    };
    const prodRows = (cmp.product_comparison || []).map(p => `
      <tr>
        <td><strong>${esc(p.label)}</strong><br><span class="muted">${esc(p.hts)}</span></td>
        <td>${renderOutcome(p.hts, p.run_a)}</td>
        <td>${renderOutcome(p.hts, p.run_b)}</td>
        <td>${p.diverged
          ? `<span class="outcome-badge pending">${isEn() ? 'Diverged' : '存在差异'}</span><div class="muted">${esc(p.differences.map(field => fields[field]).join(isEn() ? ', ' : '、'))}</div>`
          : `<span class="outcome-badge delete">${isEn() ? 'Aligned' : '结论一致'}</span>`}</td>
      </tr>
    `).join('');

    const hist = cmp.held_out_history;
    let histHtml = cmp.scenarios_differ
      ? `<p class="muted mt-10">${isEn() ? 'No Drawer 6 held-out history configured for this case.' : '当前案例没有可用的抽屉 6 留出历史。'}</p>`
      : `<p class="muted mt-10">${isEn() ? 'Both branches share identical scenario parameters; Drawer 6 remains locked.' : '这两条路线使用相同的实验条件。可查看复跑结果，抽屉 6 仍锁定。'}</p>`;
    if (hist && hist.products) {
      const hRows = Object.entries(hist.products).map(([hts, item]) => {
        const rate = rates ? tariffRate(item.additional_rate_pct) : null;
        return `
          <div class="modal-card">
            <strong>${esc(hts)}</strong>: ${esc(item.result || '')}
            ${rate != null ? ` (${rateText(rate)}, ${isEn() ? 'effective' : '生效日期'} ${esc(item.effective_date || '—')})` : ''}
            <div class="muted">${esc(item.source_locator || '')}</div>
          </div>
        `;
      }).join('');
      histHtml = `
        <div class="cmp-hist-box">
          <strong>${isEn() ? 'Drawer 6 · Held-Out Historical Ground Truth (Unlocked After Paired Lock)' : '抽屉 6 · 留出真实历史结果（双场锁定后已解锁）'}</strong>
          <p class="muted mt-4">${isEn() ? 'Source: ' : '来源：'}${esc(hist.source || '')}</p>
          ${hRows}
          <p class="muted mt-4">${esc(isEn() ? 'For human evaluation only; Drawer 6 held-out outcomes never entered any agent prompt.' : (cmp.disclaimer || ''))}</p>
        </div>
      `;
    }

    const actorsById = new Map((currentRun?.case?.actors || []).map(a => [a.id, a.label]));
    const postA = (cmp.run_a?.post_branch_actions || []).map(a => `<li>${isEn() ? `Step ${a.step}` : `第 ${a.step} 步`} ${esc(actorsById.get(a.actor_id) || a.actor_id)}: ${esc(a.summary)}</li>`).join('');
    const postB = (cmp.run_b?.post_branch_actions || []).map(a => `<li>${isEn() ? `Step ${a.step}` : `第 ${a.step} 步`} ${esc(actorsById.get(a.actor_id) || a.actor_id)}: ${esc(a.summary)}</li>`).join('');

    box.innerHTML = `
      <div class="modal-card">
        <strong>${isEn() ? 'Item-Level Counterfactual Comparison' : '逐标的物结果对照'}</strong>
        <table class="cmp-table">
          <thead><tr><th>${isEn() ? 'Target Item' : '标的物'}</th><th>${isEn() ? 'Branch A' : '路线 A'}</th><th>${isEn() ? 'Branch B' : '路线 B'}</th><th>${isEn() ? 'Diff' : '对比'}</th></tr></thead>
          <tbody>${prodRows}</tbody>
        </table>
      </div>
      ${histHtml}
      <div class="modal-card">
        <strong>${isEn() ? `Post-Branch Action Summary (from Step ${cmp.branch_step_index + 1})` : `分叉后关键过程摘要（第 ${cmp.branch_step_index + 1} 步起）`}</strong>
        <p class="muted mt-4">${isEn() ? 'Branch A' : '路线 A'} (${esc(cmp.run_a?.condition)}):</p>
        <ul>${postA}</ul>
        <p class="muted mt-4">${isEn() ? 'Branch B' : '路线 B'} (${esc(cmp.run_b?.condition)}):</p>
        <ul>${postB}</ul>
      </div>
    `;
  } catch (err) {
    box.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}

async function openCompareModal() {
  const siblings = currentRun.sibling_runs || [];
  const locked = siblings.filter(s => s.locked);
  if (locked.length < 2) {
    const pendingList = siblings.filter(s => !s.locked).map((s, idx) => `<li>${esc(shortRouteLabel(currentRun.case, s, idx))} (${s.step_count}/${s.total_steps}, ${isEn() ? 'unlocked' : '未锁定'})</li>`).join('');
    openModal(
      isEn() ? 'Paired Comparison & Drawer 6 Unlock' : '同源情景对照与历史解锁',
      isEn() ? 'Complete and Lock at Least Two Paired Branches' : '需先完成并锁定至少两条路线',
      `
      <p class="mb-12">${isEn() ? 'Complete and lock two paired branches sharing the same SHA-256 branch point to compare outcomes. Unlocking Drawer 6 also requires differing post-branch conditions.' : '完成并锁定两条同源路线后可对比结果。抽屉 6 还要求所选路线采用不同的实验条件。'}</p>
      <div class="modal-card">
        <strong>${isEn() ? 'Pending Branches:' : '尚未锁定的路线：'}</strong>
        <ul>${pendingList || `<li>${isEn() ? 'None' : '暂无'}</li>`}</ul>
      </div>
    `);
    return;
  }

  const curId = currentRun.manifest.run_id;
  const defA = locked.find(s => s.run_id === curId)?.run_id || locked[0].run_id;
  const signatureA = locked.find(s => s.run_id === defA).scenario_signature;
  const defB = (locked.find(s => s.scenario_signature !== signatureA) || locked.find(s => s.run_id !== defA)).run_id;
  const optsFor = selectedId => locked.map((s, idx) => `
    <option value="${esc(s.run_id)}" ${s.run_id === selectedId ? 'selected' : ''}>${esc(shortRouteLabel(currentRun.case, s, idx))}${isEn() ? ` (${esc(s.condition)})` : `（${esc(s.condition)}）`}</option>
  `).join('');

  openModal(
    isEn() ? 'Paired Counterfactual Comparison & Drawer 6' : '同源情景对照与历史解锁',
    `${currentRun.case.title} · ${isEn() ? 'Comparison' : '对比分析'}`,
    `
    <div class="cmp-select-row">
      <label>
        <span class="muted">${isEn() ? 'Branch A' : '路线 A'}</span>
        <select id="cmp-select-a">${optsFor(defA)}</select>
      </label>
      <label>
        <span class="muted">${isEn() ? 'Branch B' : '路线 B'}</span>
        <select id="cmp-select-b">${optsFor(defB)}</select>
      </label>
    </div>
    <div id="cmp-result-box"></div>
  `);
  await renderCompareResult(defA, defB);
}

function openForkModal() {
  const c = currentRun.case;
  const bStep = currentRun.branch_step_index ?? c.branch_after_index ?? 0;
  const conds = c.conditions || {};
  const compKeys = c.comparison_options || Object.keys(conds).filter(k => k !== 'baseline');
  const options = compKeys
    .filter(k => k !== 'baseline' && conds[k])
    .map(k => ({ key: k, label: conds[k].label }));
  const hasBaseline = (currentRun.sibling_runs || []).some(run => run.condition === 'baseline' && !run.custom_variable_note);
  if (conds.baseline && !hasBaseline) {
    options.unshift({ key: 'baseline', label: isEn() ? 'Baseline: Continue with original scenario' : '基线实验：按原案例条件继续' });
  }

  const optionsHtml = options.map((o, idx) => `
    <label class="fork-option ${idx === 0 ? 'selected' : ''}">
      <input type="radio" name="stage-fork-var" value="${esc(o.key)}" ${idx === 0 ? 'checked' : ''}>
      <span>${esc(o.label)}</span>
    </label>
  `).join('') + `
    <label class="fork-option ${options.length === 0 ? 'selected' : ''}">
      <input type="radio" name="stage-fork-var" value="__custom__" ${options.length === 0 ? 'checked' : ''}>
      <span>${isEn() ? `Custom: specify single variable to change from Step ${bStep + 1}` : `自定义：自己填写从第 ${bStep + 1} 步起要改变的那一个条件`}</span>
    </label>
  `;

  openModal(
    isEn() ? 'SHA-256 Paired Counterfactual Branching' : '同源分叉对照实验',
    isEn() ? 'Fork New Branch from Shared Snapshot' : '从分叉点拆出新路线',
    `
    <p class="muted mb-12">${isEn() ? `The forked branch clones the exact immutable first ${bStep} steps in SQLite. The selected counterfactual condition takes effect from Step ${bStep + 1}.` : `新路线会原样保留分叉点前的 ${bStep} 步记录。从第 ${bStep + 1} 步起，所选对照条件生效。`}</p>
    <div class="cfg-form">
      <div class="fork-options">${optionsHtml}</div>
      <div id="stage-fork-custom-wrap" class="fork-custom-wrap" ${options.length > 0 ? 'hidden' : ''}>
        <textarea id="stage-fork-custom-text" class="fork-textarea" rows="3" placeholder="${isEn() ? 'e.g., Suppose the committee prioritizes clinical FDA switching delays...' : '例如：假设委员会将医院临床切换周期列为首要否决因素...'}"></textarea>
      </div>
      <div class="cfg-actions">
        <button type="button" id="stage-fork-confirm-btn" class="primary-btn">${isEn() ? 'Fork & Switch to Counterfactual Branch →' : '派生并切换到这条对照路线 →'}</button>
      </div>
    </div>
  `);
}

async function switchToRun(runId) {
  if (!runId || busy) return;
  showError('');
  stopReplay();
  viewStep = null;
  focusedNodeId = null;
  expandedSteps = new Set();
  currentRun = await api(`/api/v2/runs/${encodeURIComponent(runId)}`);
  window.history.replaceState(null, '', `/stage?run=${encodeURIComponent(runId)}`);
  renderStage();
}

function syncIntelTabs() {
  document.querySelectorAll('[data-intel-tab]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.intelTab === activeIntelTab);
  });
  const pFeed = $('#pane-feed');
  const pProd = $('#pane-products');
  const pAct = $('#pane-actors');
  if (pFeed) pFeed.hidden = activeIntelTab !== 'feed';
  if (pProd) pProd.hidden = activeIntelTab !== 'products';
  if (pAct) pAct.hidden = activeIntelTab !== 'actors';
}

function renderStage() {
  const d = currentRun;
  if (!d) return;
  const st = d.state;
  const man = d.manifest;
  const c = d.case;
  const steps = d.resolved_steps || c.workflow_plan;
  const total = steps.length;
  const doneCount = st.next_index;
  const effectiveStep = (viewStep != null && viewStep >= 1 && viewStep <= doneCount) ? viewStep : doneCount;
  const actorsById = new Map(c.actors.map(a => [a.id, a]));
  const payloadsByStep = collectStepPayloads(st.drawers);

  const backLink = document.querySelector('.wr-back-link');
  if (backLink) backLink.setAttribute('href', isEn() ? '/?lang=en' : '/?lang=zh');

  $('#stage-tool-label').textContent = toolShort(c.tool_id);
  $('#stage-title').textContent = c.title;

  const isBaseline = man.condition === 'baseline' && !st.custom_variable_note;
  const modeTag = isBaseline ? (isEn() ? 'Baseline' : '基线实验') : (isEn() ? 'Counterfactual' : '对照实验');
  const rawCondLabel = c.conditions?.[man.condition]?.label || man.condition || '';
  const cleanCondLabel = rawCondLabel.replace(/^(基线实验|基线|对照实验|对照|Baseline|Counterfactual)[：:\s]*/i, '').trim();
  let condLine = modeTag;
  if (man.condition === 'baseline' && st.custom_variable_note) {
    condLine = `${modeTag} · ${isEn() ? 'Custom Variable: ' : '自定义变量：'}${st.custom_variable_note}`;
  } else {
    const detail = cleanCondLabel && cleanCondLabel !== modeTag ? cleanCondLabel : '';
    const customNote = st.custom_variable_note ? (isEn() ? ` (Custom: ${st.custom_variable_note})` : `（自定义变量：${st.custom_variable_note}）`) : '';
    if (detail || customNote) condLine = `${modeTag} · ${detail}${customNote}`;
  }
  $('#stage-condition-line').textContent = condLine;

  const statusPill = $('#stage-status-pill');
  if (busy) {
    statusPill.textContent = isEn() ? 'Generating…' : '生成中…';
    statusPill.className = 'wr-status-text warn';
  } else if (man.locked) {
    statusPill.textContent = isEn() ? 'Completed · Locked' : '已完成 · 已锁定';
    statusPill.className = 'wr-status-text ok';
  } else if (st.runtime_status === 'failed') {
    statusPill.textContent = isEn() ? 'Guardrail Failed' : '未通过校验';
    statusPill.className = 'wr-status-text err';
  } else if (doneCount >= total) {
    statusPill.textContent = isEn() ? 'Completed' : '已完成';
    statusPill.className = 'wr-status-text ok';
  } else {
    statusPill.textContent = isEn() ? 'Auto-Saved' : '自动保存中';
    statusPill.className = 'wr-status-text';
  }

  const stageAtView = viewStep != null && effectiveStep > 0 ? (steps[effectiveStep - 1]?.stage || st.stage) : st.stage;
  const stageList = stagesPlain();
  const currentStageIdx = stageList.findIndex(s => s.id === stageAtView);
  $('#stage-phase-bar').innerHTML = stageList.map((s, i) => `
    <div class="phase-step ${i === currentStageIdx ? 'current' : i < currentStageIdx ? 'done' : ''}">
      <span class="phase-num">${i + 1}</span>
      <span>${esc(s.label)}</span>
    </div>
  `).join('');

  $('#feed-step-badge').textContent = `${effectiveStep}/${total}`;
  $('#footer-progress-label').textContent = isEn() ? `${doneCount} / ${total} steps` : `已完成 ${doneCount} / ${total} 步`;
  const prog = $('#footer-progress');
  if (prog) { prog.max = total || 1; prog.value = doneCount; }

  const upcomingStep = doneCount < total ? steps[doneCount] : null;
  const activeActorId = (viewStep != null && effectiveStep > 0)
    ? st.action_log?.[effectiveStep - 1]?.actor_id
    : (upcomingStep ? upcomingStep.actor_id : st.action_log?.[st.action_log.length - 1]?.actor_id);

  const statuses = productStatusesAtStep(d, payloadsByStep, effectiveStep);
  renderActors(c.actors, activeActorId);
  renderArena(d, payloadsByStep, effectiveStep, statuses);
  renderProducts(d, payloadsByStep, effectiveStep, total, statuses);
  renderBranchBar(d);
  renderFeed(d, payloadsByStep, effectiveStep, statuses);
  syncIntelTabs();

  const primaryBtn = $('#footer-primary-btn');
  const retryBtn = $('#footer-retry-btn');
  retryBtn.hidden = st.runtime_status !== 'failed';
  retryBtn.disabled = busy || !d.retry_allowed || man.locked;

  if (busy && upcomingStep) {
    const aName = actorsById.get(upcomingStep.actor_id)?.label || upcomingStep.actor_id;
    primaryBtn.textContent = isEn() ? `Waiting for ${aName}…` : `正在等待 ${aName}…`;
    primaryBtn.disabled = true;
    $('#footer-hint').textContent = isEn() ? 'Simulation pauses after each step for inspection.' : '模型生成完成后会停在此处等你继续';
  } else if (st.runtime_status === 'failed') {
    primaryBtn.hidden = true;
    const failedActor = actorsById.get(upcomingStep?.actor_id)?.label || 'Actor';
    retryBtn.textContent = isEn() ? `Retry Step (${failedActor}) →` : `重试这一步（${failedActor}） →`;
    $('#footer-hint').textContent = d.retry_allowed ? (isEn() ? 'Previous step triggered guardrail; click to retry' : '上一步未通过校验，点击重试') : (isEn() ? 'Retry limit reached' : '已达到重试次数限制');
  } else if (man.locked) {
    primaryBtn.hidden = false;
    primaryBtn.disabled = false;
    primaryBtn.textContent = isEn() ? 'Locked · Back to Library' : '已锁定 · 返回首页';
    primaryBtn.dataset.mode = 'home';
    $('#footer-hint').textContent = isEn() ? 'Run completed and immutably locked in SQLite.' : '本场推演已完整锁定保存';
  } else if (doneCount >= total) {
    primaryBtn.hidden = false;
    primaryBtn.disabled = false;
    primaryBtn.textContent = isEn() ? 'Completed · Lock Run' : '推演完成 · 锁定存档';
    primaryBtn.dataset.mode = 'lock';
    $('#footer-hint').textContent = isEn() ? 'All steps finished. Lock run to enable paired comparison & Drawer 6 unlock.' : '所有步骤已走完，锁定后可用于后续对照分析';
  } else {
    primaryBtn.hidden = false;
    primaryBtn.disabled = false;
    const aName = actorsById.get(upcomingStep.actor_id)?.label || upcomingStep.actor_id;
    const skillName = skillPlain(upcomingStep.resolved_skill || upcomingStep.skill_code);
    primaryBtn.textContent = isEn() ? `Next: ${aName} · ${skillName} →` : `下一步：请 ${aName} ${skillName} →`;
    primaryBtn.dataset.mode = 'advance';
    $('#footer-hint').textContent = isEn() ? 'Advances 1 step per click with automatic SQLite checkpointing.' : '每次点击推进一步，不会自动连续跑完';
  }

  const fsNextBtn = $('#fs-next-btn');
  if (fsNextBtn) {
    const showFsAction = !man.locked && !primaryBtn.hidden;
    fsNextBtn.hidden = !showFsAction;
    fsNextBtn.disabled = primaryBtn.disabled;
    if (showFsAction) {
      if (busy) fsNextBtn.textContent = isEn() ? 'Running…' : '推进中…';
      else if (doneCount >= total) fsNextBtn.textContent = isEn() ? 'Lock Run' : '锁定存档';
      else {
        const aShort = shortNodeLabel(actorsById.get(upcomingStep?.actor_id)?.label || upcomingStep?.actor_id || '');
        fsNextBtn.textContent = isEn() ? `Next (${doneCount + 1}/${total}): ${aShort} →` : `下一步 (${doneCount + 1}/${total})：${aShort} →`;
      }
    }
  }
}

async function openActorModal(actorId) {
  const actor = currentRun.case.actors.find(a => a.id === actorId);
  if (!actor) return;
  const view = await api(`/api/v2/runs/${encodeURIComponent(currentRun.manifest.run_id)}/drawer-view/${encodeURIComponent(actorId)}`);
  const settingsHtml = view.own_settings.length
    ? view.own_settings.map(s => `<div class="modal-card"><strong>${esc(s.label)}</strong><p>${esc(s.text)}</p></div>`).join('')
    : `<p class="muted">${isEn() ? 'No private role background; acts solely on visible official records under statutory rules.' : '该角色无额外私有背景设定，依据公开事实依法履职。'}</p>`;
  const skillsHtml = (actor.allowed_skills || []).map(s => skillPlain(s)).join(isEn() ? ', ' : '、');
  const dEntries = Object.entries(view.drawers || {}).map(([k, arr]) => {
    const lbl = (isEn() ? DRAWER_NAMES_EN[k] : DRAWER_NAMES[k]) || k;
    return `<span class="audit-drawer-pill ${(arr || []).length ? 'has' : ''}">${esc(lbl)}: ${(arr || []).length}</span>`;
  }).join('') + `<span class="audit-drawer-pill locked">${isEn() ? 'Drawer 6 Held-Out: Sealed' : '抽屉6 留出历史：物理隔离'}</span>`;
  openModal(campName(actor.camp), actor.label, `
    <p><strong>${isEn() ? 'Permitted Skill Cards:' : '可执行动作：'}</strong> ${esc(skillsHtml)}</p>
    <p><strong>${isEn() ? 'Policy Update Authority:' : '能否改写最终清单：'}</strong> ${actor.policy_update_authority ? (isEn() ? 'Yes (Sole Final Authority after review)' : '是（经审查后最终拍板）') : (isEn() ? 'No (Advocacy / Advisory only; ultra vires blocked)' : '否（仅提出意见、施压或建议）')}</p>
    <div class="modal-card"><strong>${isEn() ? 'Role Profile & Pre-Cutoff Background' : '核心立场与背景'}</strong>${settingsHtml}</div>
    <div class="modal-card"><strong>${isEn() ? '6-Drawer RBAC Visibility Snapshot' : '6 抽屉门禁可见范围'}</strong><div class="audit-drawer-pills mt-4">${dEntries}</div></div>
    <p class="muted mt-10">${isEn() ? 'Information isolation enforced: unauthorized private lobbying, confidential reviews, and Drawer 6 historical ground truth are physically inaccessible.' : '信息隔离说明：该角色无法偷看无权限的私下沟通，也无法看到未来真实历史结果。'}</p>
  `);
}

function openFactsAndAuditModal() {
  const c = currentRun.case;
  const factsHtml = (c.facts || []).map(f => `
    <div class="modal-card">
      <strong>${esc(f.id)} · ${esc(f.label)}</strong> <span class="muted">(${esc(f.public_date)})</span>
      <p>${esc(f.text)}</p>
    </div>
  `).join('');
  openModal(isEn() ? 'Pre-Cutoff Official Records' : '案例背景与事实核查', `${c.title} · ${isEn() ? 'Drawer 1 Official Facts' : '官方公开事实'}`, `
    <p class="muted mb-12">${isEn() ? `All materials sealed at temporal cutoff ${esc((c.initial_cutoff || '').slice(0, 10))} and shared in Drawer 1.` : `以下材料截于 ${esc((c.initial_cutoff || '').slice(0, 10))}，所有角色共享这些客观背景。`}</p>
    ${factsHtml}
  `);
}

const DRAWER_NAMES = {
  '01_official_facts': '抽屉1 官方事实',
  '02_public_record': '抽屉2 公开听证',
  '03_lobby_and_pressure': '抽屉3 游说施压',
  '04_foreign_signals': '抽屉4 外方信号',
  '05_gov_internal': '抽屉5 政府内部',
};
const DRAWER_NAMES_EN = {
  '01_official_facts': 'D1 Official Facts',
  '02_public_record': 'D2 Public Record',
  '03_lobby_and_pressure': 'D3 Lobby/Pressure',
  '04_foreign_signals': 'D4 Foreign Signals',
  '05_gov_internal': 'D5 Gov Internal',
};
const REDLINE_EN_LABELS = {
  '红线1_国别与受损主体不错位': 'R1 Subject-Country Attribution',
  '红线2_角色立场不精神分裂': 'R2 Role Stance Consistency',
  '红线3_严禁凭空编造具体数字': 'R3 Input Numeric Whitelist',
  '红线4_严禁剧透未来日期与结局': 'R4 Anti-Spoiler & Cutoff Date',
  '红线5_严禁非拍板角色越权宣布': 'R5 Ultra Vires Prevention',
  '红线6_事实与主张不混为一谈': 'R6 Evidence Provenance',
  '红线7_理由与结论前后自洽': 'R7 Rationale–Verdict Coherence',
};

function safeJsonParse(raw) {
  try { return typeof raw === 'string' ? JSON.parse(raw) : raw; } catch { return null; }
}

async function openStepModal(folder) {
  const detail = await api(`/api/v2/runs/${encodeURIComponent(currentRun.manifest.run_id)}/steps/${encodeURIComponent(folder)}`);
  const val = detail.validation || {};
  const resp = detail.response || {};
  const req = detail.request || {};
  const usage = resp.usage || {};

  const messages = Array.isArray(req.messages) ? req.messages : [];
  const userMsg = messages.find(m => m.role === 'user')?.content;
  const sysMsg = messages.find(m => m.role === 'system')?.content || '';
  const userPayload = safeJsonParse(userMsg) || {};
  const parsedOut = safeJsonParse(resp.content) || {};

  const stepNum = userPayload.step || (folder.match(/^step_(\d+)_/) ? Number(folder.match(/^step_(\d+)_/)[1]) : '');
  const actorId = parsedOut.actor_id || userPayload.actor_drawer_view?.actor_id || '';
  const actorObj = (currentRun.case?.actors || []).find(a => a.id === actorId);
  const actorLabel = actorObj?.label || actorId || (isEn() ? 'Actor' : '角色');
  const skillCode = parsedOut.skill_code || userPayload.skill_card?.code || '';
  const skillLabel = skillPlain(skillCode) || userPayload.skill_card?.label || skillCode;

  // 1. 顶部模型调用账单
  const totalTok = usage.total_tokens != null ? Number(usage.total_tokens).toLocaleString() : '-';
  const tokSub = (usage.prompt_tokens != null && usage.completion_tokens != null)
    ? (isEn() ? `In ${usage.prompt_tokens} / Out ${usage.completion_tokens}` : `输入 ${usage.prompt_tokens} / 输出 ${usage.completion_tokens}`)
    : '';
  const histIsolated = userPayload.actor_drawer_view?.held_out_history_accessible === false;
  const metricsHtml = `
    <div class="audit-metrics">
      <div class="audit-metric"><span>${isEn() ? 'LLM Model' : '调用模型'}</span><strong>${esc(resp.model || req.model || '-')}</strong></div>
      <div class="audit-metric"><span>${isEn() ? 'Latency' : '真实耗时'}</span><strong>${esc(resp.elapsed_seconds ?? '-')} ${isEn() ? 's' : '秒'}</strong></div>
      <div class="audit-metric"><span>${isEn() ? 'Tokens' : 'Token 消耗'}</span><strong>${esc(totalTok)}</strong>${tokSub ? `<small>${esc(tokSub)}</small>` : ''}</div>
      <div class="audit-metric"><span>${isEn() ? 'Drawer 6 History' : '历史结局(抽屉6)'}</span><strong class="${histIsolated ? 'audit-ok' : ''}">${histIsolated ? (isEn() ? '🔒 Sealed' : '🔒 物理隔离') : (isEn() ? 'Verified' : '已核验')}</strong></div>
    </div>
  `;

  // 2. 7 条防胡话红线安检清单
  const redlines = Array.isArray(val.redlines_checked) ? val.redlines_checked : [];
  const redlineBanner = val.passed
    ? `<div class="audit-banner ok">${isEn() ? `✓ Guardrail Audit Passed: All ${redlines.length || 7} Deterministic Redlines Satisfied` : `✓ 防胡话安检通过：全部 ${redlines.length || 7} 条规则未发现违规`}</div>`
    : `<div class="audit-banner err">${isEn() ? `✕ Guardrail Blocked: ${esc(val.error || 'Validation failed')}` : `✕ 触发红线拦截：${esc(val.error || '未通过规则检查')}`}</div>`;
  const redlineListHtml = redlines.length
    ? `<div class="audit-redline-grid">${redlines.map(r => {
        const clean = isEn() ? (REDLINE_EN_LABELS[r] || String(r)) : String(r).replace(/^红线\d+_/, '');
        return `<span class="audit-redline-item">✓ ${esc(clean)}</span>`;
      }).join('')}</div>`
    : '';

  // 3. 角色当时可见抽屉（门禁透视）
  const dView = userPayload.actor_drawer_view || {};
  const drawers = dView.drawers || {};
  const drawerLabelsMap = isEn() ? DRAWER_NAMES_EN : DRAWER_NAMES;
  const drawerPills = Object.entries(drawerLabelsMap).map(([k, label]) => {
    const cnt = Array.isArray(drawers[k]) ? drawers[k].length : 0;
    return `<span class="audit-drawer-pill ${cnt ? 'has' : ''}">${esc(label)}: ${cnt}</span>`;
  }).join('') + `<span class="audit-drawer-pill locked">${isEn() ? 'D6 Held-Out History: Denied' : '抽屉6 历史真相：禁止访问'}</span>`;

  // 4. 引用依据原文对照
  const lookup = new Map();
  (dView.own_settings || []).forEach(s => lookup.set(s.id, {
    id: s.id, label: s.label || s.id, tag: isEn() ? 'Role Profile' : '角色设定（单方）', text: s.text || '',
  }));
  Object.values(drawers).forEach(list => {
    (list || []).forEach(e => {
      if (e.id) {
        lookup.set(e.id, {
          id: e.id,
          label: e.label || e.speaker || e.id,
          tag: isEn() ? (e.category || 'Record') : (e.info_type || '公开记录'),
          text: e.text || e.summary || '',
        });
      }
    });
  });
  const citedSet = new Set();
  list(parsedOut.evidence_ids).forEach(id => citedSet.add(id));
  objectRows(parsedOut.product_recommendations || parsedOut.product_decisions).forEach(p => {
    list(p.evidence_ids).forEach(id => citedSet.add(id));
  });
  const citedItems = Array.from(citedSet).map(id => lookup.get(id) || { id, label: id, tag: 'ID', text: '' });
  const citedHtml = citedItems.length
    ? `<div class="audit-cited-list">${citedItems.map(it => `
        <div class="audit-cited-item">
          <div class="audit-cited-head"><code>${esc(it.id)}</code><strong>${esc(it.label)}</strong><span class="audit-cited-tag">${esc(it.tag)}</span></div>
          ${it.text ? `<p>${esc(it.text)}</p>` : ''}
        </div>
      `).join('')}</div>`
    : `<p class="muted">${isEn() ? 'No specific evidence IDs listed.' : '本步未列举具体证据编号。'}</p>`;

  // 5. 原始底稿折叠区
  const rawHtml = `
    <details class="audit-raw-box">
      <summary>${isEn() ? 'Inspect Full Prompt & RBAC Drawer Payload (request.json)' : '查看发给 AI 的完整指令与抽屉输入（request.json）'}</summary>
      <div class="audit-raw-sub">System Prompt</div>
      <pre>${esc(sysMsg)}</pre>
      <div class="audit-raw-sub">User Payload</div>
      <pre>${esc(JSON.stringify(userPayload, null, 2))}</pre>
    </details>
    <details class="audit-raw-box">
      <summary>${isEn() ? 'Inspect Raw Structured JSON Output (response.json)' : '查看 AI 返回的原始 JSON 数据（response.json）'}</summary>
      <pre>${esc(JSON.stringify(parsedOut && Object.keys(parsedOut).length ? parsedOut : resp, null, 2))}</pre>
    </details>
    <p class="audit-folder-foot">${isEn() ? 'Local Audit Trail:' : '本地审计留痕目录：'} <code>steps/${esc(folder)}</code></p>
  `;

  openModal(
    stepNum ? (isEn() ? `Step ${stepNum} · Guardrail & RBAC Audit` : `第 ${stepNum} 步 · 审计与防作弊核查`) : (isEn() ? 'Step Audit' : '单步审计核查'),
    `${actorLabel} · ${skillLabel}`,
    `
      ${metricsHtml}
      <div class="audit-sec">
        <div class="audit-sec-title">${isEn() ? '1. Seven Deterministic Guardrails Audit' : '1. 防胡话红线安检结果'}</div>
        ${redlineBanner}
        ${redlineListHtml}
      </div>
      <div class="audit-sec">
        <div class="audit-sec-title">${isEn() ? `2. Cited Evidence Provenance (${citedItems.length})` : `2. 本步引用的依据原文对照（${citedItems.length} 项）`}</div>
        ${citedHtml}
      </div>
      <div class="audit-sec">
        <div class="audit-sec-title">${isEn() ? '3. 6-Drawer RBAC Visibility (Anti-Leakage Check)' : '3. 本角色当时有权限读取的抽屉（信息隔离验证）'}</div>
        <div class="audit-drawer-pills">${drawerPills}</div>
      </div>
      <div class="audit-sec">
        <div class="audit-sec-title">${isEn() ? '4. Raw JSON Artifacts' : '4. 底层原始通信底稿（按需展开）'}</div>
        ${rawHtml}
      </div>
    `
  );
}

async function advanceStep(retry) {
  if (!currentRun || busy) return;
  showError('');
  stopReplay();
  viewStep = null;
  busy = true;
  renderStage();
  try {
    currentRun = await api(`/api/v2/runs/${encodeURIComponent(currentRun.manifest.run_id)}/advance`, {
      method: 'POST',
      body: JSON.stringify({ retry, expected_index: currentRun.state.next_index }),
    });
    if (currentRun?.quota && stageModelCfg) {
      stageModelCfg = { ...stageModelCfg, quota: currentRun.quota };
      updateStageModelButton();
    }
  } catch (e) {
    showError(e.message);
    handleStageQuotaError(e);
    currentRun = await api(`/api/v2/runs/${encodeURIComponent(currentRun.manifest.run_id)}`).catch(() => currentRun);
    if (currentRun?.quota && stageModelCfg) {
      stageModelCfg = { ...stageModelCfg, quota: currentRun.quota };
      updateStageModelButton();
    }
  } finally {
    busy = false;
    renderStage();
  }
}

async function lockRun() {
  if (!currentRun || busy) return;
  showError('');
  busy = true;
  renderStage();
  try {
    currentRun = await api(`/api/v2/runs/${encodeURIComponent(currentRun.manifest.run_id)}/lock`, { method: 'POST' });
  } catch (e) {
    showError(e.message);
  } finally {
    busy = false;
    renderStage();
  }
}

async function boot() {
  I18N?.applyStatic();
  I18N?.onChange(() => {
    renderStage();
    updateStageModelButton();
  });
  const params = new URLSearchParams(window.location.search);
  const runId = params.get('run');
  const cfgPromise = api('/api/v2/model-config').catch(() => null);
  if (runId) {
    currentRun = await api(`/api/v2/runs/${encodeURIComponent(runId)}`);
  } else {
    const runs = (await api('/api/v2/runs')).runs || [];
    if (!runs.length) {
      window.location.href = '/';
      return;
    }
    currentRun = await api(`/api/v2/runs/${encodeURIComponent(runs[0].run_id)}`);
  }
  stageModelCfg = await cfgPromise;
  if (currentRun?.quota && stageModelCfg) {
    stageModelCfg = { ...stageModelCfg, quota: currentRun.quota };
  }
  const runLang = currentRun?.case?.language === 'en' ? 'en' : 'zh';
  if (I18N && I18N.getLang() !== runLang) {
    I18N.setLang(runLang);
    return;
  }
  updateStageModelButton();
  renderStage();
}

function fitGraphToNodes(nodes = graphNodesCache) {
  if (!graphPositions.size) {
    graphTransform = { x: 0, y: 0, scale: 1 };
    return;
  }
  const nodeById = new Map((nodes || []).map(n => [n.id, n]));
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  graphPositions.forEach((p, id) => {
    const n = nodeById.get(id);
    const r = (n?.r || 14) + (n?.isCongress ? 6 : 0);
    const lblW = n ? Math.min(180, visualTextWidth(n.label || '', 14) + 14) : 110;
    minX = Math.min(minX, p.x - r - 12);
    maxX = Math.max(maxX, p.x + r + lblW);
    minY = Math.min(minY, p.y - r - 14);
    maxY = Math.max(maxY, p.y + (n?.sub ? 26 : r + 14));
  });
  if (!Number.isFinite(minX) || maxX <= minX || maxY <= minY) {
    graphTransform = { x: 0, y: 0, scale: 1 };
    return;
  }
  const isFs = Boolean(document.querySelector('.warroom-shell')?.classList.contains('graph-fullscreen'));
  const pad = isFs ? 26 : 36;
  const bw = maxX - minX;
  const bh = maxY - minY;
  const maxScale = isFs ? 1.24 : 1.12;
  const scale = Math.min(maxScale, (GRAPH_W - pad * 2) / bw, (GRAPH_H - pad * 2) / bh);
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  graphTransform = {
    scale,
    x: GRAPH_W / 2 - cx * scale,
    y: GRAPH_H / 2 - cy * scale,
  };
}

function setGraphFullscreen(enable) {
  const shell = document.querySelector('.warroom-shell');
  const btn = $('#graph-fullscreen-btn');
  if (!shell) return;
  const isFs = enable == null ? shell.classList.toggle('graph-fullscreen') : (shell.classList.toggle('graph-fullscreen', Boolean(enable)), Boolean(enable));
  if (btn) {
    btn.textContent = isFs
      ? (isEn() ? 'Exit Fullscreen (Esc)' : '退出全屏 (Esc)')
      : (isEn() ? 'Fullscreen' : '全屏');
  }
  fitGraphToNodes();
  syncGraphViewport();
}

function svgClientToGraph(clientX, clientY) {
  const svg = $('#graph-svg-root');
  if (!svg) return { x: 0, y: 0 };
  const rect = svg.getBoundingClientRect();
  const scaleFit = Math.min(rect.width / GRAPH_W, rect.height / GRAPH_H) || 1;
  const padX = (rect.width - GRAPH_W * scaleFit) / 2;
  const padY = (rect.height - GRAPH_H * scaleFit) / 2;
  const vbX = (clientX - rect.left - padX) / scaleFit;
  const vbY = (clientY - rect.top - padY) / scaleFit;
  return {
    x: (vbX - graphTransform.x) / graphTransform.scale,
    y: (vbY - graphTransform.y) / graphTransform.scale,
  };
}

function syncGraphViewport() {
  const vp = $('#graph-viewport');
  if (vp) {
    vp.setAttribute('transform', `translate(${graphTransform.x.toFixed(1)}, ${graphTransform.y.toFixed(1)}) scale(${graphTransform.scale.toFixed(3)})`);
  }
  const body = document.querySelector('.graph-canvas-body');
  if (body) {
    body.style.backgroundPosition = `${(graphTransform.x * 0.5).toFixed(1)}px ${(graphTransform.y * 0.5).toFixed(1)}px`;
  }
}

function applyGraphZoom(factor, pivotClientX, pivotClientY) {
  const nextScale = Math.max(0.45, Math.min(2.8, graphTransform.scale * factor));
  const ratio = nextScale / graphTransform.scale;
  let cx = GRAPH_W / 2;
  let cy = GRAPH_H / 2;
  if (pivotClientX != null && pivotClientY != null) {
    const svg = $('#graph-svg-root');
    if (svg) {
      const rect = svg.getBoundingClientRect();
      const scaleFit = Math.min(rect.width / GRAPH_W, rect.height / GRAPH_H) || 1;
      const padX = (rect.width - GRAPH_W * scaleFit) / 2;
      const padY = (rect.height - GRAPH_H * scaleFit) / 2;
      cx = (pivotClientX - rect.left - padX) / scaleFit;
      cy = (pivotClientY - rect.top - padY) / scaleFit;
    }
  }
  graphTransform.x = cx - (cx - graphTransform.x) * ratio;
  graphTransform.y = cy - (cy - graphTransform.y) * ratio;
  graphTransform.scale = nextScale;
  syncGraphViewport();
}

function panGraphBy(dxClient, dyClient) {
  const svg = $('#graph-svg-root');
  if (!svg) return;
  const rect = svg.getBoundingClientRect();
  const scaleFit = Math.min(rect.width / GRAPH_W, rect.height / GRAPH_H) || 1;
  graphTransform.x = Math.max(-GRAPH_W * 0.75, Math.min(GRAPH_W * 0.75, graphTransform.x + dxClient / scaleFit));
  graphTransform.y = Math.max(-GRAPH_H * 0.75, Math.min(GRAPH_H * 0.75, graphTransform.y + dyClient / scaleFit));
  syncGraphViewport();
}

function bindGraphInteractions() {
  const wrap = $('#stage-arena-svg');
  if (!wrap) return;

  // 触控板双指上下左右滑动 = 平移画布；双指捏合 / Ctrl+滚轮 = 围绕指针缩放
  wrap.addEventListener('wheel', e => {
    if (!$('#graph-svg-root')) return;
    e.preventDefault();
    if (e.ctrlKey || e.metaKey) {
      const factor = Math.exp(-e.deltaY * 0.008);
      applyGraphZoom(factor, e.clientX, e.clientY);
    } else {
      panGraphBy(-e.deltaX, -e.deltaY);
    }
  }, { passive: false });

  wrap.addEventListener('pointerdown', e => {
    if (e.button !== 0 || !$('#graph-svg-root')) return;
    const nodeEl = e.target.closest('[data-graph-node]');
    if (nodeEl) {
      const nodeId = nodeEl.dataset.graphNode;
      const pos = graphPositions.get(nodeId);
      if (!pos) return;
      graphDrag = {
        mode: 'node',
        nodeId,
        startClientX: e.clientX,
        startClientY: e.clientY,
        startPt: svgClientToGraph(e.clientX, e.clientY),
        origX: pos.x,
        origY: pos.y,
        moved: false,
      };
      wrap.setPointerCapture?.(e.pointerId);
      wrap.classList.add('dragging');
      return;
    }
    graphDrag = {
      mode: 'pan',
      startClientX: e.clientX,
      startClientY: e.clientY,
      origTx: graphTransform.x,
      origTy: graphTransform.y,
      moved: false,
    };
    wrap.setPointerCapture?.(e.pointerId);
    wrap.classList.add('dragging');
  });

  window.addEventListener('pointermove', e => {
    if (!graphDrag) return;
    const distPx = Math.hypot(e.clientX - graphDrag.startClientX, e.clientY - graphDrag.startClientY);
    if (distPx > 3) graphDrag.moved = true;
    if (!graphDrag.moved) return;

    if (graphDrag.mode === 'pan') {
      const svg = $('#graph-svg-root');
      if (!svg) return;
      const rect = svg.getBoundingClientRect();
      const scaleFit = Math.min(rect.width / GRAPH_W, rect.height / GRAPH_H) || 1;
      graphTransform.x = graphDrag.origTx + (e.clientX - graphDrag.startClientX) / scaleFit;
      graphTransform.y = graphDrag.origTy + (e.clientY - graphDrag.startClientY) / scaleFit;
      syncGraphViewport();
    } else if (graphDrag.mode === 'node') {
      const curPt = svgClientToGraph(e.clientX, e.clientY);
      graphPositions.set(graphDrag.nodeId, {
        x: graphDrag.origX + (curPt.x - graphDrag.startPt.x),
        y: graphDrag.origY + (curPt.y - graphDrag.startPt.y),
      });
      if (currentRun) {
        const done = currentRun.state.next_index;
        const eff = (viewStep != null && viewStep >= 1 && viewStep <= done) ? viewStep : done;
        renderArena(currentRun, collectStepPayloads(currentRun.state.drawers), eff);
      }
    }
  });

  function finishDrag(e) {
    if (!graphDrag) return;
    const ended = graphDrag;
    graphDrag = null;
    wrap.classList.remove('dragging');
    try { wrap.releasePointerCapture?.(e.pointerId); } catch {}
    if (!ended.moved && ended.mode === 'node') {
      focusedNodeId = focusedNodeId === ended.nodeId ? null : ended.nodeId;
      renderStage();
    } else if (!ended.moved && ended.mode === 'pan' && focusedNodeId) {
      focusedNodeId = null;
      renderStage();
    }
  }
  window.addEventListener('pointerup', finishDrag);
  window.addEventListener('pointercancel', finishDrag);

  // 悬停节点时轻量预高亮该节点关联连线并淡化无关连线（不影响已点击锁定的聚焦状态）
  let hoveredNodeId = null;
  function applyHoverFocus(nodeId) {
    const svg = $('#graph-svg-root');
    if (!svg) return;
    if (!nodeId) {
      svg.classList.remove('has-hover-focus');
      svg.querySelectorAll('.hover-hit, .hover-dim').forEach(el => el.classList.remove('hover-hit', 'hover-dim'));
      return;
    }
    const neighbors = new Set([nodeId]);
    svg.classList.add('has-hover-focus');
    svg.querySelectorAll('.g-edge').forEach(edgeEl => {
      const hit = edgeEl.dataset.source === nodeId || edgeEl.dataset.target === nodeId;
      edgeEl.classList.toggle('hover-hit', hit);
      edgeEl.classList.toggle('hover-dim', !hit);
      if (hit) {
        neighbors.add(edgeEl.dataset.source);
        neighbors.add(edgeEl.dataset.target);
      }
    });
    svg.querySelectorAll('.g-edge-label').forEach(lblEl => {
      const hit = lblEl.dataset.source === nodeId || lblEl.dataset.target === nodeId;
      lblEl.classList.toggle('hover-hit', hit);
      lblEl.classList.toggle('hover-dim', !hit);
    });
    svg.querySelectorAll('[data-graph-node]').forEach(nEl => {
      const hit = neighbors.has(nEl.dataset.graphNode);
      nEl.classList.toggle('hover-hit', hit);
      nEl.classList.toggle('hover-dim', !hit);
    });
  }

  wrap.addEventListener('pointerdown', () => {
    if (hoveredNodeId) {
      hoveredNodeId = null;
      applyHoverFocus(null);
    }
  }, true);

  wrap.addEventListener('pointerover', e => {
    if (graphDrag || focusedNodeId) return;
    const nodeEl = e.target.closest('[data-graph-node]');
    const nid = nodeEl?.dataset.graphNode || null;
    if (nid === hoveredNodeId) return;
    hoveredNodeId = nid;
    applyHoverFocus(hoveredNodeId);
  });
  wrap.addEventListener('pointerout', e => {
    if (!hoveredNodeId) return;
    const nextNode = e.relatedTarget?.closest?.('[data-graph-node]');
    const nextId = nextNode?.dataset.graphNode || null;
    if (nextId === hoveredNodeId) return;
    hoveredNodeId = (!graphDrag && !focusedNodeId) ? nextId : null;
    applyHoverFocus(hoveredNodeId);
  });
  wrap.addEventListener('pointerleave', () => {
    if (!hoveredNodeId) return;
    hoveredNodeId = null;
    applyHoverFocus(null);
  });

  // 键盘快捷键：Esc 退出沉浸全屏；方向键平移画布（不干扰输入框打字）
  window.addEventListener('keydown', e => {
    if (e.key === 'Escape' && document.querySelector('.warroom-shell.graph-fullscreen') && !document.querySelector('dialog[open]')) {
      e.preventDefault();
      setGraphFullscreen(false);
      return;
    }
    if (['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName)) return;
    if (!$('#graph-svg-root')) return;
    const step = 64;
    if (e.key === 'ArrowUp') { e.preventDefault(); panGraphBy(0, step); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); panGraphBy(0, -step); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); panGraphBy(step, 0); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); panGraphBy(-step, 0); }
  });
}

bindGraphInteractions();

document.addEventListener('click', async e => {
  // 右栏标签页切换
  const tabBtn = e.target.closest('[data-intel-tab]');
  if (tabBtn) {
    activeIntelTab = tabBtn.dataset.intelTab;
    syncIntelTabs();
    return;
  }

  // 点击顶部标的物速览标签：在图谱上聚焦该标的物
  const focusBtn = e.target.closest('[data-focus-node]');
  if (focusBtn) {
    const nid = focusBtn.dataset.focusNode;
    focusedNodeId = focusedNodeId === nid ? null : nid;
    renderStage();
    return;
  }

  if (e.target.id === 'arena-clear-focus-btn') {
    focusedNodeId = null;
    renderStage();
    return;
  }
  if (e.target.id === 'graph-zoom-in') { applyGraphZoom(1.2); return; }
  if (e.target.id === 'graph-zoom-out') { applyGraphZoom(0.83); return; }
  if (e.target.id === 'graph-reset-btn') {
    graphCaseKey = null;
    focusedNodeId = null;
    renderStage();
    return;
  }
  if (e.target.id === 'graph-fullscreen-btn') {
    setGraphFullscreen();
    return;
  }
  if (e.target.id === 'fs-next-btn') {
    $('#footer-primary-btn')?.click();
    return;
  }

  // 演示回放控制（◀ / ▶ 自动播放 / ▶ / 回到最新）
  if (e.target.id === 'replay-prev-btn' && currentRun) {
    stopReplay();
    const maxS = currentRun.state.next_index || 0;
    const cur = viewStep == null ? maxS : viewStep;
    viewStep = Math.max(1, cur - 1);
    renderStage();
    return;
  }
  if (e.target.id === 'replay-next-btn' && currentRun) {
    stopReplay();
    const maxS = currentRun.state.next_index || 0;
    const cur = viewStep == null ? maxS : viewStep;
    viewStep = cur + 1 >= maxS ? null : cur + 1;
    renderStage();
    return;
  }
  if (e.target.id === 'replay-live-btn') {
    stopReplay();
    viewStep = null;
    renderStage();
    return;
  }
  if (e.target.id === 'replay-play-btn' && currentRun) {
    const maxS = currentRun.state.next_index || 0;
    if (maxS < 2) return;
    if (replayTimer) {
      stopReplay();
      renderStage();
      return;
    }
    if (viewStep == null || viewStep >= maxS) viewStep = 1;
    else viewStep = Math.min(maxS, viewStep + 1);
    renderStage();
    replayTimer = setInterval(() => {
      if (!currentRun) { stopReplay(); return; }
      const limit = currentRun.state.next_index || 0;
      if (viewStep == null || viewStep >= limit) {
        stopReplay();
        viewStep = null;
        renderStage();
        return;
      }
      viewStep += 1;
      renderStage();
      if (viewStep >= limit) {
        stopReplay();
        viewStep = null;
        renderStage();
      }
    }, 1700);
    return;
  }

  if (e.target.closest('[data-open-fork]')) {
    openForkModal(); return;
  }
  if (e.target.closest('[data-open-compare]')) {
    openCompareModal().catch(err => showError(err.message)); return;
  }

  const toggleBtn = e.target.closest('[data-toggle-step]');
  if (toggleBtn) {
    const stepNum = Number(toggleBtn.dataset.toggleStep);
    const body = document.querySelector(`[data-detail-step="${stepNum}"]`);
    if (body) {
      const willOpen = body.hidden;
      body.hidden = !willOpen;
      if (willOpen) expandedSteps.add(stepNum);
      else expandedSteps.delete(stepNum);
      toggleBtn.textContent = willOpen ? (isEn() ? '▾ Hide Rationale' : '▾ 收起理由') : (isEn() ? '▸ Rationale' : '▸ 展开理由');
      toggleBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
      updateToggleAllBtn();
    }
    return;
  }

  if (e.target.id === 'feed-toggle-all-btn') {
    const collapseAll = e.target.dataset.allOpen === '1';
    document.querySelectorAll('[data-toggle-step]').forEach(btn => {
      const stepNum = Number(btn.dataset.toggleStep);
      const body = document.querySelector(`[data-detail-step="${stepNum}"]`);
      if (!body) return;
      body.hidden = collapseAll;
      if (collapseAll) expandedSteps.delete(stepNum);
      else expandedSteps.add(stepNum);
      btn.textContent = collapseAll ? (isEn() ? '▸ Rationale' : '▸ 展开理由') : (isEn() ? '▾ Hide Rationale' : '▾ 收起理由');
      btn.setAttribute('aria-expanded', collapseAll ? 'false' : 'true');
    });
    updateToggleAllBtn();
    return;
  }

  const actorBtn = e.target.closest('[data-actor-info]');
  if (actorBtn) { openActorModal(actorBtn.dataset.actorInfo).catch(err => showError(err.message)); return; }

  const stepBtn = e.target.closest('[data-step-modal]');
  if (stepBtn) { openStepModal(stepBtn.dataset.stepModal).catch(err => showError(err.message)); return; }

  const switchBtn = e.target.closest('[data-switch-run]');
  if (switchBtn) { switchToRun(switchBtn.dataset.switchRun).catch(err => showError(err.message)); return; }

  if (e.target.id === 'open-compare-modal-btn') {
    openCompareModal().catch(err => showError(err.message)); return;
  }
  if (e.target.id === 'open-fork-modal-btn') {
    openForkModal(); return;
  }
  if (e.target.id === 'stage-fork-confirm-btn') {
    const chosen = document.querySelector('input[name="stage-fork-var"]:checked')?.value;
    let condition = chosen;
    let customNote = '';
    if (chosen === '__custom__') {
      condition = 'baseline';
      customNote = ($('#stage-fork-custom-text')?.value || '').trim();
      if (!customNote) { showError(isEn() ? 'Please specify the single counterfactual variable to modify.' : '请先填写你要改变的这一个条件'); return; }
    }
    const btn = e.target;
    btn.disabled = true;
    btn.textContent = isEn() ? 'Forking counterfactual branch…' : '正在派生对照路线…';
    try {
      const forked = await api(`/api/v2/runs/${encodeURIComponent(currentRun.manifest.run_id)}/fork`, {
        method: 'POST',
        body: JSON.stringify({ condition, custom_variable_note: customNote }),
      });
      $('#stage-modal').close();
      stopReplay();
      viewStep = null;
      focusedNodeId = null;
      expandedSteps = new Set();
      currentRun = forked;
      if (forked?.quota && stageModelCfg) {
        stageModelCfg = { ...stageModelCfg, quota: forked.quota };
        updateStageModelButton();
      }
      window.history.replaceState(null, '', `/stage?run=${encodeURIComponent(forked.manifest.run_id)}`);
      renderStage();
    } catch (err) {
      showError(err.message);
      btn.disabled = false;
      btn.textContent = isEn() ? 'Fork & Switch to Counterfactual Branch →' : '派生并切换到这条对照路线 →';
      handleStageQuotaError(err);
    }
    return;
  }

  if (e.target.id === 'open-audit-btn' || e.target.id === 'open-facts-btn') {
    openFactsAndAuditModal(); return;
  }
  if (e.target.id === 'stage-cfg-btn') {
    openStageModelConfigModal().catch(err => showError(err.message));
    return;
  }
  if (e.target.id === 'st-byok-clear') {
    BYOK?.clear();
    $('#stage-modal').close();
    showError('');
    api('/api/v2/model-config').then(cfg => {
      stageModelCfg = cfg;
      updateStageModelButton();
    }).catch(() => updateStageModelButton());
    return;
  }
  if (e.target.id === 'st-byok-test') {
    setStageByokFeedback('');
    const saved = BYOK?.load();
    const candidate = {
      base_url: $('#st-byok-url').value.trim() || 'https://api.deepseek.com',
      model: $('#st-byok-model').value.trim(),
      api_key: $('#st-byok-key').value.trim() || saved?.api_key || '',
    };
    const btn = $('#st-byok-test');
    btn.disabled = true;
    btn.textContent = isEn() ? 'Testing…' : '测试中…';
    api('/api/v2/byok/validate', {
      method: 'POST',
      body: JSON.stringify({ test_connection: true }),
      byokOverride: candidate,
    }).then(res => {
      setStageByokFeedback(
        isEn() ? `Connection succeeded (${res.model}). Click Save to activate.` : `连接测试成功（${res.model}），点击上方保存即可启用。`,
        true,
      );
    }).catch(err => {
      setStageByokFeedback(err.message, false);
    }).finally(() => {
      btn.disabled = false;
      btn.textContent = isEn() ? 'Test Connection' : '测试连接';
    });
    return;
  }
  if (e.target.id === 'st-byok-save') {
    setStageByokFeedback('');
    const saved = BYOK?.load();
    const candidate = {
      base_url: $('#st-byok-url').value.trim() || 'https://api.deepseek.com',
      model: $('#st-byok-model').value.trim(),
      api_key: $('#st-byok-key').value.trim() || saved?.api_key || '',
      remember: Boolean($('#st-byok-remember')?.checked),
    };
    const btn = $('#st-byok-save');
    btn.disabled = true;
    api('/api/v2/byok/validate', {
      method: 'POST',
      body: JSON.stringify({ test_connection: false }),
      byokOverride: candidate,
    }).then(res => {
      BYOK?.save({
        api_key: candidate.api_key,
        model: res.model,
        base_url: res.base_url,
        remember: candidate.remember,
      });
      $('#stage-modal').close();
      showError('');
      updateStageModelButton();
    }).catch(err => {
      setStageByokFeedback(err.message, false);
    }).finally(() => {
      btn.disabled = false;
    });
    return;
  }
  if (e.target.id === 'st-cfg-save') {
    api('/api/v2/model-config', {
      method: 'POST',
      body: JSON.stringify({
        base_url: $('#st-cfg-url').value.trim(),
        model: $('#st-cfg-model').value.trim(),
        api_key: $('#st-cfg-key').value.trim(),
      }),
    }).then(res => {
      $('#stage-modal').close();
      showError('');
      $('#stage-cfg-btn').textContent = `⚙️ ${res.model}`;
    }).catch(err => showError(err.message));
    return;
  }
  if (e.target.id === 'modal-close') {
    $('#stage-modal').close(); return;
  }
  if (e.target.id === 'footer-retry-btn') {
    advanceStep(true); return;
  }
  if (e.target.id === 'footer-primary-btn') {
    const mode = e.target.dataset.mode;
    if (mode === 'advance') advanceStep(false);
    else if (mode === 'lock') lockRun();
    else if (mode === 'home') window.location.href = isEn() ? '/?lang=en' : '/?lang=zh';
  }
});

document.addEventListener('change', e => {
  if (e.target.id === 'toggle-edge-labels') {
    showEdgeLabels = Boolean(e.target.checked);
    renderStage();
    return;
  }
  if (e.target.id === 'cmp-select-a' || e.target.id === 'cmp-select-b') {
    renderCompareResult($('#cmp-select-a')?.value, $('#cmp-select-b')?.value).catch(err => showError(err.message));
  }
  if (e.target.name === 'stage-fork-var') {
    document.querySelectorAll('.fork-option').forEach(lbl => {
      lbl.classList.toggle('selected', lbl.querySelector('input')?.checked);
    });
    const wrap = $('#stage-fork-custom-wrap');
    if (wrap) wrap.hidden = e.target.value !== '__custom__';
  }
});

boot().catch(err => {
  showError(err.message);
  $('#stage-feed').innerHTML = isEn()
    ? '<p class="empty-guide">Failed to load simulation run. Please <a href="/?lang=en">return to Case Library</a>.</p>'
    : '<p class="empty-guide">未能载入推演记录，请<a href="/">返回首页</a>重新选择。</p>';
});
