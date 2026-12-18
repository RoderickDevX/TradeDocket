'use strict';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const I18N = window.SanctionI18n;
const BYOK = window.TradeDocketBYOK;
const isEn = () => Boolean(I18N?.isEn());
const toolName = id => I18N ? I18N.map('toolNames', id, id) : id;

const TOOL_NAMES = {
  tariff_301: '关税与配额类',
  entity_list: '出口管制 / 实体清单类',
  congress_bill: '国会立法制裁类',
};

let cases = [];
let runs = [];
let activeToolFilter = 'all';
let caseSearchQuery = '';
let publicDemoMode = false;
let publicDemoReadonly = false;
let publicByokSupported = false;
let latestModelCfg = null;

let wizProducts = [];
let wizFacts = [];
let wizActors = [];
let wizardInitialized = false;
let currentWizardStep = 1;
let wizDirty = { condA: false, condB: false };

async function api(path, options = {}) {
  const { byokOverride, skipByok, ...fetchOpts } = options;
  const method = (fetchOpts.method || 'GET').toUpperCase();
  const byokHeaders = (publicDemoMode && !publicDemoReadonly && !skipByok && BYOK)
    ? BYOK.headersFor(path, method, byokOverride)
    : {};
  const res = await fetch(path, {
    ...fetchOpts,
    headers: { 'Content-Type': 'application/json', 'X-Demo-Action': 'local', ...byokHeaders, ...(fetchOpts.headers || {}) },
  });
  const data = await res.json().catch(() => ({ detail: isEn() ? 'Cannot connect to local demo server' : '无法连接本地演示服务' }));
  if (!res.ok) {
    const err = new Error(data.detail || (isEn() ? 'Request failed' : '操作失败'));
    err.status = res.status;
    err.code = data.code || '';
    err.quota = data.quota || null;
    throw err;
  }
  return data;
}

function showError(msg) {
  const box = $('#home-error');
  box.textContent = msg || '';
  box.hidden = !msg;
}

let noticeTimer = null;

function showNotice(msg) {
  const box = $('#home-notice');
  if (noticeTimer) {
    clearTimeout(noticeTimer);
    noticeTimer = null;
  }
  box.textContent = msg || '';
  box.hidden = !msg;
  if (msg) {
    noticeTimer = setTimeout(() => {
      box.hidden = true;
      box.textContent = '';
      noticeTimer = null;
    }, 3000);
  }
}

function switchTab(name) {
  showError('');
  showNotice('');
  document.querySelectorAll('.entry-tab').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  ['library', 'wizard', 'history'].forEach(t => { $('#tab-' + t).hidden = t !== name; });
}

function switchWizardStep(stepNum) {
  currentWizardStep = stepNum;
  document.querySelectorAll('.wiz-step-pill').forEach(b => b.classList.toggle('active', Number(b.dataset.wstep) === stepNum));
  document.querySelectorAll('.wiz-pane').forEach(p => { p.hidden = Number(p.dataset.wpane) !== stepNum; });
  if (stepNum === 4) renderWizardSummary();
}

const CASE_BADGE_MAP = {
  section301_2018_v2: { main: '301', sub: '2018·对华' },
  section301_2018_strict_cutoff: { main: '301', sub: '2018·截点' },
  entity_list_huawei_2019_strict_cutoff: { main: '实体清单', sub: '2019·截点' },
  section301_2018_en_demo: { main: '301', sub: '2018·EN' },
  entity_list_huawei_2019_en_demo: { main: 'EL', sub: '2019·EN' },
  congress_uranium_2024_en_demo: { main: 'HR1042', sub: '2024·EN' },
  eu_china_ev_countervailing_2024: { main: '欧华EV', sub: '2024·欧盟' },
  eu_china_ev_tariffs_2024_en_demo: { main: 'EU EV', sub: '2024·EU' },
  japan_korea_semiconductor_export_2019: { main: 'METI', sub: '2019·日韩' },
  japan_korea_semi_controls_2019_en_demo: { main: 'METI', sub: '2019·JP-KR' },
  china_australia_barley_wine_2020: { main: '双反税', sub: '2020·中澳' },
  china_australia_tariffs_2020_en_demo: { main: 'MOFCOM', sub: '2020·CN-AU' },
  eu_us_rebalancing_tariffs_2018: { main: '再平衡', sub: '2018·欧美' },
  eu_us_rebalancing_2018_en_demo: { main: 'EU 25%', sub: '2018·EU-US' },
  china_gallium_germanium_controls_2023: { main: '镓锗', sub: '2023·矿产' },
  china_critical_minerals_2023_en_demo: { main: 'Ga/Ge', sub: '2023·CN' },
  eu_anti_coercion_instrument_2023: { main: 'ACI', sub: '2023·欧盟' },
  eu_anti_coercion_bill_2023_en_demo: { main: 'EU ACI', sub: '2023·EU' },
  canada_china_ev_steel_surtax_2024: { main: 'S.53', sub: '2024·加拿大' },
  canada_china_ev_surtax_2024_en_demo: { main: 'CA S.53', sub: '2024·CA' },
  india_solar_safeguard_duty_2018: { main: 'DGTR', sub: '2018·印度' },
  india_solar_safeguard_2018_en_demo: { main: 'DGTR', sub: '2018·IN' },
  indonesia_nickel_export_ban_2020: { main: '镍禁令', sub: '2020·印尼' },
  indonesia_nickel_ban_2020_en_demo: { main: 'NICKEL', sub: '2020·ID' },
  eu_cbam_carbon_tariff_2023: { main: 'CBAM', sub: '2023·碳税' },
  eu_cbam_regulation_2023_en_demo: { main: 'CBAM', sub: '2023·EU' },
  uk_steel_safeguard_postbrexit_2021: { main: 'TRA', sub: '2021·英国' },
  uk_steel_safeguard_2021_en_demo: { main: 'UK TRA', sub: '2021·UK' },
  mexico_non_fta_industrial_tariffs_2024: { main: 'MFN', sub: '2024·墨西哥' },
  mexico_non_fta_tariffs_2024_en_demo: { main: 'MX MFN', sub: '2024·MX' },
  tariff_anonymized_eval: { main: '72条', sub: '匿名关税' },
  entity_list_anonymized_eval: { main: '实体清单', sub: '匿名星耀' },
  section301_2024_ev_battery: { main: '301', sub: '2024·复审' },
  russia_uranium_ban_act_2024: { main: '俄铀禁令', sub: '2024·立法' },
  semiconductor_export_control_2022: { main: '10·7新规', sub: '2022·芯片' },
  russia_pntr_revocation_2022: { main: 'PNTR', sub: '2022·取消' },
  russia_export_control_2022: { main: 'EAR', sub: '2022·对俄' },
  congress_trade_bill_demo: { main: '供应链法', sub: '2021·国会' },
  smic_entity_list_2020: { main: '实体清单', sub: '2020·SMIC' },
  huawei_fdpr_2020: { main: 'FDPR', sub: '2020·华为' },
  section301_france_dst_2019: { main: '301', sub: '2019·DST' },
  section301_eu_airbus_2019: { main: '301', sub: '2019·空客' },
  entity_list_export_control_demo: { main: '实体清单', sub: '2019·华为' },
  gsp_revocation_india_2019: { main: 'GSP', sub: '2019·印度' },
  section232_autos_2019: { main: '232', sub: '2019·汽车' },
  zte_denial_order_2018: { main: '拒绝令', sub: '2018·中兴' },
  section232_steel_aluminum_2018: { main: '232', sub: '2018·钢铝' },
  section201_solar_washers_2018: { main: '201', sub: '2018·光伏' },
  caatsa_sanctions_bill_2017: { main: 'CAATSA', sub: '2017·法案' },
  magnitsky_pntr_act_2012: { main: '马氏法案', sub: '2012·问责' },
  section421_china_tires_2009: { main: '421', sub: '2009·轮胎' },
};

function resolveCaseBadge(item) {
  const caseId = String(item?.case_id || '');
  const toolId = String(item?.tool_id || '');
  if (CASE_BADGE_MAP[caseId]) return CASE_BADGE_MAP[caseId];

  const title = String(item?.title || '');
  const cutoff = String(item?.initial_cutoff || '');
  const yearMatch = title.match(/(19|20)\d{2}/) || cutoff.match(/(19|20)\d{2}/) || caseId.match(/(19|20)\d{2}/);
  const year = yearMatch ? yearMatch[0] : '';

  let main = isEn() ? 'CASE' : '制裁';
  if (toolId === 'tariff_301') {
    if (/(?:section|sec|_|^)301(?:_|$)/i.test(caseId) || title.includes('301')) main = '301';
    else if (/(?:section|sec|_|^)232(?:_|$)/i.test(caseId) || title.includes('232')) main = '232';
    else if (/(?:section|sec|_|^)201(?:_|$)/i.test(caseId) || title.includes('201条款')) main = '201';
    else if (/(?:section|sec|_|^)421(?:_|$)/i.test(caseId) || title.includes('421')) main = '421';
    else if (/(?:^|_)gsp(?:_|$)/i.test(caseId) || /GSP|普惠制/i.test(title)) main = 'GSP';
    else main = isEn() ? 'TARIFF' : '关税';
  } else if (toolId === 'entity_list') {
    if (/fdpr/i.test(caseId) || /FDPR/i.test(title)) main = 'FDPR';
    else if (/denial/i.test(caseId) || title.includes('拒绝令')) main = isEn() ? 'DENIAL' : '拒绝令';
    else main = isEn() ? 'EL' : '实体清单';
  } else if (toolId === 'congress_bill') {
    if (/caatsa/i.test(caseId) || /CAATSA/i.test(title)) main = 'CAATSA';
    else if (/pntr/i.test(caseId) || /PNTR/i.test(title)) main = 'PNTR';
    else main = isEn() ? 'BILL' : '国会法案';
  }
  const sub = year
    ? (item?.is_custom ? `${year}·${isEn() ? 'Custom' : '自建'}` : year)
    : (item?.is_custom ? (isEn() ? 'Custom' : '自建案例') : (isEn() ? 'Case' : '历史案例'));
  return { main, sub };
}

function badgeMainSizeClass(text) {
  const s = String(text || '');
  const cjkCount = (s.match(/[\u4e00-\u9fff]/g) || []).length;
  const visualUnits = cjkCount * 1.7 + (s.length - cjkCount);
  if (visualUnits >= 5.5) return 'is-sm';
  if (visualUnits >= 4.2) return 'is-md';
  return '';
}

function caseBadgeHtml(item) {
  const { main, sub } = resolveCaseBadge(item);
  const toolClass = item?.tool_id === 'entity_list'
    ? 'is-entity'
    : item?.tool_id === 'congress_bill'
      ? 'is-congress'
      : 'is-tariff';
  const sizeClass = badgeMainSizeClass(main);
  return `<div class="case-icon-box ${toolClass}" aria-hidden="true"><span class="case-badge-main ${sizeClass}">${esc(main)}</span><span class="case-badge-sub">${esc(sub)}</span></div>`;
}

function visibleHomeCases() {
  const active = cases.filter(c => !c.superseded_by);
  if (isEn()) {
    return active.filter(c => c.language === 'en');
  }
  return active.filter(c => c.language !== 'en');
}

function updateFilterCounts() {
  const activeCases = visibleHomeCases();
  const counts = {
    all: activeCases.length,
    tariff_301: activeCases.filter(c => c.tool_id === 'tariff_301').length,
    entity_list: activeCases.filter(c => c.tool_id === 'entity_list').length,
    congress_bill: activeCases.filter(c => c.tool_id === 'congress_bill').length,
  };
  const labels = isEn()
    ? {
        all: `All Cases (${counts.all})`,
        tariff_301: `Administrative Tariffs (${counts.tariff_301})`,
        entity_list: `Export Controls / Entity List (${counts.entity_list})`,
        congress_bill: `Congressional Bills (${counts.congress_bill})`,
      }
    : {
        all: `全部案例 (${counts.all})`,
        tariff_301: `关税与配额类 (${counts.tariff_301})`,
        entity_list: `出口管制 / 黑名单类 (${counts.entity_list})`,
        congress_bill: `国会立法制裁类 (${counts.congress_bill})`,
      };
  document.querySelectorAll('#tool-filters [data-tool]').forEach(btn => {
    const key = btn.dataset.tool;
    if (labels[key]) btn.textContent = labels[key];
  });
}

function findArchivedRunForCase(caseId, preferCompare = false) {
  const matched = runs.filter(r => r.case_id === caseId);
  if (!matched.length) return null;
  const sorted = [...matched].sort((a, b) => {
    const aCmp = a.condition && a.condition !== 'baseline' ? 1 : 0;
    const bCmp = b.condition && b.condition !== 'baseline' ? 1 : 0;
    if (preferCompare && aCmp !== bCmp) return bCmp - aCmp;
    if (!preferCompare && aCmp !== bCmp) return aCmp - bCmp;
    if (Boolean(a.locked) !== Boolean(b.locked)) return a.locked ? -1 : 1;
    return (b.step_count || 0) - (a.step_count || 0);
  });
  return sorted[0];
}

function renderCases() {
  updateFilterCounts();
  const activeCases = visibleHomeCases();
  let filtered = activeToolFilter === 'all' ? activeCases : activeCases.filter(c => c.tool_id === activeToolFilter);
  const q = caseSearchQuery.trim().toLowerCase();
  if (q) {
    filtered = filtered.filter(c => {
      const hay = `${c.title || ''} ${c.cutoff_note || ''} ${toolName(c.tool_id) || ''} ${c.case_id || ''}`.toLowerCase();
      return hay.includes(q);
    });
  }
  if (!filtered.length) {
    $('#case-grid').innerHTML = `<p class="muted">${isEn() ? 'No matching cases found. Clear search or switch to All Cases.' : '没有找到匹配的案例，请清空搜索关键词或切换“全部案例”。'}</p>`;
    return;
  }
  const modePrefix = isEn() ? 'Mode: ' : '实验模式：';
  const baseLbl = isEn() ? 'Baseline' : '基线实验';
  const cmpLbl = isEn() ? 'Counterfactual' : '对照实验';
  $('#case-grid').innerHTML = filtered.map(c => {
    const archivedRun = publicDemoReadonly ? findArchivedRunForCase(c.case_id, false) : null;
    const startLbl = publicDemoReadonly
      ? (archivedRun ? (isEn() ? 'Explore Run →' : '查看实测推演 →') : (isEn() ? 'Local Mode Only' : '需本地运行'))
      : (isEn() ? 'Launch →' : '开始推演 →');
    const modeTag = c.simulation_mode === 'strict_cutoff_eval' && isEn()
      ? '<span class="tag ok">Strict Cutoff</span>'
      : '';
    const customTag = c.is_custom ? `<span class="tag ok">${isEn() ? 'Custom' : '自建案例'}</span>` : '';
    const archivedTag = archivedRun ? `<span class="tag ok">${isEn() ? 'Archived Run' : '含实测记录'}</span>` : '';
    return `
      <article class="case-row-card">
        ${caseBadgeHtml(c)}
        <div class="case-row-divider" aria-hidden="true"></div>
        <div class="case-row-body">
          <div class="case-row-title-line">
            <h3>${esc(c.title)}</h3>
            ${modeTag}${customTag}${archivedTag}
          </div>
          <p class="case-desc">${esc(c.cutoff_note || (isEn() ? 'Pre-cutoff public facts and stakeholder profiles ready.' : '已整理截点公开事实与核心代表立场。'))}</p>
        </div>
        <div class="case-row-actions">
          <div class="cond-dropdown">
            <input type="hidden" data-case-cond="${esc(c.case_id)}" value="baseline">
            <button type="button" class="cond-trigger" aria-haspopup="listbox" aria-expanded="false">
              <span class="cond-trigger-text"><span class="cond-prefix">${modePrefix}</span><span class="cond-val-label">${baseLbl}</span></span>
              <span class="cond-chevron" aria-hidden="true"><svg width="15" height="15" viewBox="0 0 16 16" fill="none"><path d="M4 6L8 10L12 6" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/></svg></span>
            </button>
            <div class="cond-menu" role="listbox" hidden>
              <button type="button" class="cond-opt active" role="option" aria-selected="true" data-cond-val="baseline" data-short-label="${baseLbl}">
                <span class="cond-opt-title">${baseLbl}</span>
                <span class="cond-check" aria-hidden="true"><svg width="14" height="14" viewBox="0 0 16 16" fill="none"><path d="M3.2 8.5L6.5 11.8L12.8 4.6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></span>
              </button>
              <button type="button" class="cond-opt" role="option" aria-selected="false" data-cond-val="__compare__" data-short-label="${cmpLbl}">
                <span class="cond-opt-title">${cmpLbl}</span>
                <span class="cond-check" aria-hidden="true"><svg width="14" height="14" viewBox="0 0 16 16" fill="none"><path d="M3.2 8.5L6.5 11.8L12.8 4.6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></span>
              </button>
            </div>
          </div>
          <button class="primary-btn" data-start-case="${esc(c.case_id)}">${startLbl}</button>
        </div>
      </article>
    `;
  }).join('') + (isEn() ? '<p class="muted">Showing full-English simulations across all 3 statutory tracks. Switch to ZH in the top bar for the full 24-case Chinese historical archive.</p>' : '');
}

let pendingCompareCaseId = null;

function openCompareVarModal(caseId) {
  const found = cases.find(c => c.case_id === caseId);
  if (!found) return;
  pendingCompareCaseId = caseId;
  $('#var-modal-title').textContent = isEn() ? `Counterfactual: ${found.title}` : `对照实验：${found.title}`;
  const branchStep = found.branch_step_index || 0;
  $('#var-modal-sub').textContent = isEn()
    ? (branchStep
        ? `Steps 1–${branchStep} follow the baseline condition; the selected perturbation takes effect from Step ${branchStep + 1}.`
        : 'The selected perturbation takes effect from Step 1.')
    : (branchStep
        ? `前 ${branchStep} 步按基线条件生成。所选变量从第 ${branchStep + 1} 步生效。若要共享另一场的前期记录，请在该场的分叉点派生。`
        : '所选变量从第 1 步生效。');
  const opts = (found.comparison_options || []).map((o, idx) => `
    <label class="var-option ${idx === 0 ? 'selected' : ''}">
      <input type="radio" name="var-choice" value="${esc(o.key)}" ${idx === 0 ? 'checked' : ''}>
      <span>${esc(o.label)}</span>
    </label>
  `).join('') + `
    <label class="var-option ${!(found.comparison_options || []).length ? 'selected' : ''}">
      <input type="radio" name="var-choice" value="__custom__" ${!(found.comparison_options || []).length ? 'checked' : ''}>
      <span>${isEn() ? 'Custom: write a single counterfactual condition' : '自定义：自己填写要改变的那一个条件'}</span>
    </label>
  `;
  $('#var-options-list').innerHTML = opts;
  $('#var-custom-box').hidden = (found.comparison_options || []).length > 0;
  $('#var-custom-text').value = '';
  $('#compare-var-modal').showModal();
}

function renderRuns() {
  const visibleRuns = isEn()
    ? runs.filter(r => cases.find(c => c.case_id === r.case_id)?.language === 'en')
    : runs.filter(r => cases.find(c => c.case_id === r.case_id)?.language !== 'en');
  const hint = $('#run-count-hint');
  if (hint) {
    hint.textContent = isEn()
      ? (visibleRuns.length ? `Resume saved English simulations (${visibleRuns.length} total)` : 'Resume saved simulations')
      : (visibleRuns.length ? `继续未完成的推演任务（共 ${visibleRuns.length} 场）` : '继续未完成的推演任务');
  }
  if (!visibleRuns.length) {
    $('#runs-grid').innerHTML = `<p class="muted">${isEn() ? 'No saved English runs yet. Launch a simulation from the Case Library or Create Case tab.' : '目前还没有运行记录。请先从“历史案例库”或“创建新案例”开始第一场推演。'}</p>`;
    return;
  }
  $('#runs-grid').innerHTML = visibleRuns.map(r => {
    const matched = cases.find(c => c.case_id === r.case_id);
    const stageUrl = isEn()
      ? `/stage?run=${encodeURIComponent(r.run_id)}&lang=en`
      : `/stage?run=${encodeURIComponent(r.run_id)}`;
    return `
      <article class="run-row-card">
        ${caseBadgeHtml(matched || r)}
        <div class="case-row-divider" aria-hidden="true"></div>
        <div class="case-row-body">
          <div class="case-row-title-line">
            <h3>${esc(matched?.title || r.case_id)}</h3>
            <span class="tag accent">${esc(toolName(r.tool_id))}</span>
            <span class="tag ${r.locked ? 'ok' : ''}">${r.locked ? (isEn() ? 'Completed & Locked' : '已完成并锁定') : (isEn() ? 'Resumable' : '可从断点继续')}</span>
          </div>
          <p class="run-meta-line">${isEn() ? `Condition: ${esc(r.condition)} | Step ${r.step_count ?? 0} | Updated: ${esc((r.updated_at || '').replace('T', ' '))}` : `情景：${esc(r.condition)} ｜ 已推进第 ${r.step_count ?? 0} 步 ｜ 保存时间：${esc((r.updated_at || '').replace('T', ' '))}`}</p>
        </div>
        <div class="case-row-actions">
          <a class="primary-btn" href="${stageUrl}">${isEn() ? 'Open Run →' : '打开这场推演 →'}</a>
          ${publicDemoMode ? '' : `<button type="button" class="danger-ghost-btn" data-del-run="${esc(r.run_id)}">${isEn() ? 'Delete' : '删除'}</button>`}
        </div>
      </article>
    `;
  }).join('');
}

let pendingDeleteRunId = null;

function openDeleteRunModal(runId) {
  const run = runs.find(r => r.run_id === runId);
  if (!run) return;
  const matched = cases.find(c => c.case_id === run.case_id);
  pendingDeleteRunId = runId;
  $('#del-run-desc').textContent = isEn()
    ? `Permanently delete saved run "${matched?.title || run.case_id}" (condition: ${run.condition}, step ${run.step_count ?? 0})? All logs and SQLite checkpoints for this run will be removed.`
    : `确定要删除「${matched?.title || run.case_id}」（情景：${run.condition}，已推进第 ${run.step_count ?? 0} 步）的推演存档吗？删除后该场次的对话与审计记录将无法恢复。`;
  const warnEl = $('#del-run-warn');
  if (run.locked) {
    warnEl.textContent = isEn()
      ? 'Warning: This run is locked and may be referenced by paired counterfactual comparisons.'
      : '⚠️ 注意：该场次已被「锁定存档」，可能正用于同源对比或演示回放，请确认不再需要后再删除。';
    warnEl.hidden = false;
  } else {
    warnEl.hidden = true;
    warnEl.textContent = '';
  }
  const btn = $('#del-run-confirm-btn');
  btn.disabled = false;
  btn.textContent = isEn() ? 'Permanently Delete' : '确认永久删除';
  $('#delete-run-modal').showModal();
}

function renderWizardProducts() {
  $('#w-products').innerHTML = wizProducts.map((p, i) => `
    <div class="row-card">
      <div class="row-top">
        <strong>${isEn() ? `Target Item ${i + 1}` : `标的物 ${i + 1}`}</strong>
        ${wizProducts.length > 1 ? `<button type="button" class="del-btn" data-del-prod="${i}">${isEn() ? 'Remove' : '删除'}</button>` : ''}
      </div>
      <div class="row-grid">
        <label><span>${isEn() ? 'Item Name *' : '名称 *'}</span><input data-pfield="label" data-idx="${i}" value="${esc(p.label)}" placeholder="${isEn() ? 'e.g., EV Lithium-Ion Batteries' : '如：锂电池 / 某芯片企业'}"></label>
        <label><span>${isEn() ? 'HTS / Item Code' : '税号或编码'}</span><input data-pfield="hts" data-idx="${i}" value="${esc(p.hts)}" placeholder="e.g., 8507.60.00"></label>
        <label><span>${isEn() ? 'Proposed Rate (%)' : '拟议税率（%）'}</span><input type="number" min="0" step="any" data-pfield="proposed_additional_rate_pct" data-idx="${i}" value="${esc(p.proposed_additional_rate_pct)}"></label>
      </div>
    </div>
  `).join('');
}

function renderWizardFacts() {
  $('#w-facts').innerHTML = wizFacts.map((f, i) => `
    <div class="row-card">
      <div class="row-top">
        <strong>${isEn() ? `Official Fact ${i + 1}` : `事实卡片 ${i + 1}`}</strong>
        ${wizFacts.length > 1 ? `<button type="button" class="del-btn" data-del-fact="${i}">${isEn() ? 'Remove' : '删除'}</button>` : ''}
      </div>
      <div class="row-grid">
        <label><span>${isEn() ? 'Title' : '标题'}</span><input data-ffield="label" data-idx="${i}" value="${esc(f.label)}" placeholder="${isEn() ? 'e.g., Proposed Tariff Notice' : '如：官方立案公告 / 商品产业属性'}"></label>
        <label><span>${isEn() ? 'Publication Date' : '公开日期'}</span><input type="date" data-ffield="public_date" data-idx="${i}" value="${esc(f.public_date)}"></label>
      </div>
      <label><span>${isEn() ? 'Pre-Cutoff Official Fact Text *' : '客观事实内容 *'}</span><textarea rows="2" data-ffield="text" data-idx="${i}" placeholder="${isEn() ? 'Enter objective pre-cutoff facts only; do not include post-cutoff outcomes' : '写明截至截点日期已知的客观信息，不包含后续真实结局'}">${esc(f.text)}</textarea></label>
    </div>
  `).join('');
}

function renderWizardActors() {
  $('#w-actors').innerHTML = wizActors.map((a, i) => `
    <div class="row-card">
      <div class="row-top">
        <strong>${isEn() ? `Actor ${i + 1}` : `角色 ${i + 1}`}</strong>
        ${wizActors.length > 2 ? `<button type="button" class="del-btn" data-del-actor="${i}">${isEn() ? 'Remove' : '删除'}</button>` : ''}
      </div>
      <div class="row-grid">
        <label><span>${isEn() ? 'Actor Name *' : '角色名称 *'}</span><input data-afield="label" data-idx="${i}" value="${esc(a.label)}" placeholder="${isEn() ? 'e.g., Alliance for Automotive Innovation' : '如：美国汽车制造商联盟'}"></label>
        <label><span>${isEn() ? 'Actor Camp' : '所属阵营'}</span>
          <select data-afield="camp" data-idx="${i}">
            <option value="interest_group" ${a.camp === 'interest_group' ? 'selected' : ''}>${isEn() ? 'Interest Group (Firm / Assoc.)' : '利益集团（企业/行业协会）'}</option>
            <option value="congress" ${a.camp === 'congress' ? 'selected' : ''}>${isEn() ? 'Congress (Legislative Caucus)' : '国会两院（议员团体）'}</option>
            <option value="gov_decision" ${a.camp === 'gov_decision' && a.sub_role !== 'final_authority' ? 'selected' : ''}>${isEn() ? 'Review Committee (Advisory)' : '政府审查机构（提问与建议）'}</option>
            <option value="gov_final" ${a.camp === 'gov_decision' && a.sub_role === 'final_authority' ? 'selected' : ''}>${isEn() ? 'Executive Final Authority' : '政府最终拍板端（唯一改清单权）'}</option>
            <option value="target_gov" ${a.camp === 'target_gov' ? 'selected' : ''}>${isEn() ? 'Target Government' : '目标国政府（应对与反制）'}</option>
          </select>
        </label>
        <label><span>${isEn() ? 'Policy Stance' : '立场倾向'}</span>
          <select data-afield="stance" data-idx="${i}">
            <option value="support_protection" ${a.stance === 'support_protection' ? 'selected' : ''}>${isEn() ? 'Pro-Sanction / Protectionist' : '支持制裁 / 保护本土'}</option>
            <option value="oppose_tariff" ${a.stance === 'oppose_tariff' ? 'selected' : ''}>${isEn() ? 'Oppose / Seek Relief' : '反对加税 / 求豁免保出口'}</option>
            <option value="neutral_review" ${a.stance === 'neutral_review' ? 'selected' : ''}>${isEn() ? 'Neutral Statutory Review' : '依法审查 / 中立权衡'}</option>
            <option value="counter_and_consult" ${a.stance === 'counter_and_consult' ? 'selected' : ''}>${isEn() ? 'Target Gov Rebuttal / Consult' : '目标国反驳 / 磋商反制'}</option>
          </select>
        </label>
      </div>
      ${$('#w-mode').value === 'strict_cutoff_eval'
        ? `<p class="muted">${isEn() ? 'In strict-cutoff mode, enter dated pre-cutoff actor backgrounds as Official Fact cards.' : '已公开的角色背景请作为带日期的事实卡录入。'}</p>`
        : `<label><span>${isEn() ? 'Stakeholder Profile & Objectives (~100 words)' : '角色背景与核心诉求（约 100 字）'}</span><textarea rows="2" data-afield="background" data-idx="${i}" placeholder="${isEn() ? 'e.g., Represents downstream U.S. manufacturers lacking short-term non-target alternatives' : '例如：代表本土消费者或下游厂商，担心短期找不到替代来源导致成本大增'}">${esc(a.background)}</textarea></label>`}
    </div>
  `).join('');
}

function renderWizardSummary() {
  const title = $('#w-title').value.trim() || (isEn() ? '(Untitled Case)' : '（未填写名称）');
  const tool = toolName($('#w-tool').value);
  const cutoff = $('#w-cutoff').value || (isEn() ? 'Not set' : '未填写');
  const condA = $('#w-cond-a').value.trim() || (isEn() ? 'Default' : '使用默认');
  const condB = $('#w-cond-b').value.trim() || (isEn() ? 'Default' : '使用默认');
  $('#w-summary-box').innerHTML = isEn()
    ? `
      <strong>Case Configuration Summary:</strong><br>
      • Title: ${esc(title)} (${esc(tool)}, cutoff ${esc(cutoff)})<br>
      • Target Items: ${wizProducts.map(p => esc((p.label || '').trim() || 'Unnamed')).join(', ')}<br>
      • Official Facts: ${wizFacts.length} | Stakeholders: ${wizActors.length}<br>
      • Paired Branches: A (${esc(condA)}) vs. B (${esc(condB)})
    `
    : `
      <strong>即将创建的推演案例概览：</strong><br>
      • 案例名称：${esc(title)}（${esc(tool)}，截点 ${esc(cutoff)}）<br>
      • 标的物：${wizProducts.map(p => esc((p.label || '').trim() || '未命名')).join('、')}<br>
      • 公开事实卡片：${wizFacts.length} 条 ｜ 上场角色：${wizActors.length} 位<br>
      • 对照路线：A（${esc(condA)}） vs B（${esc(condB)}）
    `;
}

function getWizardDefaults(lang, cutoff) {
  const en = lang === 'en';
  const origin = en ? 'Target Country' : '目标国';
  const products = {
    default_prod_1: {
      label: en ? 'Sample Strategic Product' : '示例重点商品',
      hts: '8507.60.00',
      origin,
      proposed_additional_rate_pct: 25,
    },
  };
  const facts = {
    default_fact_1: {
      label: en ? 'Proposed Trade Action Notice' : '拟议政策公告',
      public_date: cutoff,
      text: en
        ? 'The trade authority proposes a 25% tariff on the listed strategic product and solicits comments on policy effectiveness and domestic supply-chain costs.'
        : '主管机构拟对上述重点商品启动贸易审查或加征关税，征求各方意见并评估政策有效性及国内成本。',
    },
  };
  const actors = {
    default_actor_1: {
      label: en ? 'Domestic Manufacturers Coalition' : '本土制造保护协会',
      camp: 'interest_group',
      stance: 'support_protection',
      background: en
        ? 'Represents domestic producers advocating protective tariffs against low-cost imports.'
        : '代表本土竞争厂商，主张维持或加强保护以抵御低价进口冲击。',
    },
    default_actor_2: {
      label: en ? 'Downstream Importers & Retail Assoc.' : '下游进口与零售联盟',
      camp: 'interest_group',
      stance: 'oppose_tariff',
      background: en
        ? 'Depends on cross-border supply chains and warns of short-term domestic consumer price increases.'
        : '依赖跨境供应链与终端零售，担忧短期替代不足并推高本土企业与消费者成本。',
    },
    default_actor_3: {
      label: en ? 'Agricultural Export Council' : '出口市场受损协会',
      camp: 'interest_group',
      stance: 'oppose_tariff',
      background: en
        ? 'Relies heavily on target-country export markets and fears reciprocal agricultural retaliation.'
        : '高度依赖目标国出口市场，担忧对方精准反制损害本土出口收入。',
    },
    default_actor_4: {
      label: en ? 'Interagency Review Committee' : '跨部门审查委员会',
      camp: 'gov_decision',
      sub_role: 'review_committee',
      stance: 'neutral_review',
      background: '',
    },
    default_actor_5: {
      label: en ? 'Executive Final Authority (USTR)' : '政府最终拍板机构',
      camp: 'gov_decision',
      sub_role: 'final_authority',
      stance: 'neutral_review',
      background: '',
    },
    default_actor_6: {
      label: en ? 'Target Government' : '目标国政府',
      camp: 'target_gov',
      stance: 'counter_and_consult',
      background: en
        ? 'Challenges unilateral tariffs while weighing bilateral consultation against targeted retaliation.'
        : '反对单边制裁，在双边磋商与对等精准反制之间权衡应对。',
    },
  };
  return {
    origin,
    condA: en ? 'Baseline: Bilateral consultation & standard review' : '基线：对方以双边磋商为主，常规审查',
    condB: en ? 'Counterfactual: Targeted retaliation + heightened domestic cost weight' : '对照：对方发出对等反制信号，强化国内成本权衡',
    products,
    facts,
    actors,
  };
}

function renderWizardAll() {
  renderWizardProducts();
  renderWizardFacts();
  renderWizardActors();
  switchWizardStep(currentWizardStep);
  renderWizardSummary();
}

function initDefaultWizard() {
  if (wizardInitialized) return;
  const cutoff = $('#w-cutoff').value || '2026-12-01';
  const defaults = getWizardDefaults(isEn() ? 'en' : 'zh', cutoff);
  wizDirty = { condA: false, condB: false };
  $('#w-cond-a').value = defaults.condA;
  $('#w-cond-b').value = defaults.condB;
  wizProducts = Object.entries(defaults.products).map(([key, item]) => ({
    ...item,
    _defaultKey: key,
    _dirty: { label: false, hts: false, origin: false, proposed_additional_rate_pct: false },
  }));
  wizFacts = Object.entries(defaults.facts).map(([key, item]) => ({
    ...item,
    _defaultKey: key,
    _dirty: { label: false, public_date: false, text: false },
  }));
  wizActors = Object.entries(defaults.actors).map(([key, item]) => ({
    ...item,
    _defaultKey: key,
    _dirty: { label: false, camp: false, stance: false, background: false },
  }));
  wizardInitialized = true;
  renderWizardAll();
}

function syncWizardForLanguageChange() {
  if (!wizardInitialized) {
    initDefaultWizard();
    return;
  }
  const cutoff = $('#w-cutoff').value || '2026-12-01';
  const defaults = getWizardDefaults(isEn() ? 'en' : 'zh', cutoff);
  if (!wizDirty.condA) $('#w-cond-a').value = defaults.condA;
  if (!wizDirty.condB) $('#w-cond-b').value = defaults.condB;

  wizProducts.forEach(p => {
    const tpl = p._defaultKey ? defaults.products[p._defaultKey] : null;
    if (tpl) {
      if (!p._dirty?.label) p.label = tpl.label;
      if (!p._dirty?.origin) p.origin = tpl.origin;
    } else if (p._autoOrigin) {
      p.origin = defaults.origin;
    }
  });

  wizFacts.forEach(f => {
    const tpl = f._defaultKey ? defaults.facts[f._defaultKey] : null;
    if (tpl) {
      if (!f._dirty?.label) f.label = tpl.label;
      if (!f._dirty?.text) f.text = tpl.text;
    }
  });

  wizActors.forEach(a => {
    const tpl = a._defaultKey ? defaults.actors[a._defaultKey] : null;
    if (tpl) {
      if (!a._dirty?.label) a.label = tpl.label;
      if (!a._dirty?.background) a.background = tpl.background;
    }
  });

  renderWizardAll();
}

function fillSampleCase() {
  if (isEn()) {
    $('#w-title').value = '2026 EV Lithium-Ion Battery & Grid Storage Section 301 Review';
    $('#w-tool').value = 'tariff_301';
    $('#w-cutoff').value = '2026-12-01';
    $('#w-mode').value = 'teaching_simulation';
    wizProducts = [
      { label: 'EV Traction Lithium-Ion Batteries', hts: '8507.60.00', origin: 'Target Country', proposed_additional_rate_pct: 50 },
      { label: 'Residential LFP Grid Storage Modules', hts: '8507.80.00', origin: 'Target Country', proposed_additional_rate_pct: 25 },
    ];
    wizFacts = [
      { label: 'Proposed Tariff Notice', public_date: '2026-12-01', text: 'The executive branch proposes 50% and 25% additional tariffs on imported EV batteries and stationary grid storage modules, opening public notice-and-comment review.' },
      { label: 'Supply-Chain & Substitution Profile', public_date: '2026-12-01', text: 'New domestic battery factories are ramping up gradually; grid storage modules directly affect utility peak-shaving costs, whereas EV traction cells are a flagship strategic sector.' },
    ];
    wizActors = [
      { label: 'U.S. Domestic Battery Alliance', camp: 'interest_group', stance: 'support_protection', background: 'Strongly backs retaining the 50% tariff to protect newly built domestic battery plants from low-priced imports.' },
      { label: 'EV Automakers & Grid Storage Coalition', camp: 'interest_group', stance: 'oppose_tariff', background: 'Opposes blanket duties, warning that short-term non-target capacity cannot fully replace imports without raising utility and vehicle prices.' },
      { label: 'U.S. Soybean Export Council', camp: 'interest_group', stance: 'oppose_tariff', background: 'Fears reciprocal agricultural retaliation by the target government and urges bilateral negotiation space.' },
      { label: 'Export-Market Caucus', camp: 'congress', stance: 'oppose_tariff', background: 'Represents farm-export states urging caution against retaliatory duties.' },
      { label: 'Import-Competing Caucus', camp: 'congress', stance: 'support_protection', background: 'Represents industrial manufacturing states advocating resilient domestic battery supply chains.' },
      { label: 'Interagency 301 Committee', camp: 'gov_decision', sub_role: 'review_committee', stance: 'neutral_review', background: '' },
      { label: 'USTR (Final Authority)', camp: 'gov_decision', sub_role: 'final_authority', stance: 'neutral_review', background: '' },
      { label: 'Target Government', camp: 'target_gov', stance: 'counter_and_consult', background: 'Challenges unilateral tariffs while weighing bilateral consultation against targeted agricultural and energy countermeasures.' },
    ];
    renderWizardProducts();
    renderWizardFacts();
    renderWizardActors();
    renderWizardSummary();
    showNotice('Loaded sample EV Battery Tariff case. Edit Steps 1–4 or save to launch immediately.');
    return;
  }
  $('#w-title').value = '2026年动力锂电池与储能设备301审查推演';
  $('#w-tool').value = 'tariff_301';
  $('#w-cutoff').value = '2026-12-01';
  $('#w-mode').value = 'teaching_simulation';
  wizProducts = [
    { label: '车用动力锂离子电池', hts: '8507.60.00', origin: '目标国', proposed_additional_rate_pct: 50 },
    { label: '户用磷酸铁锂储能模组', hts: '8507.80.00', origin: '目标国', proposed_additional_rate_pct: 25 },
  ];
  wizFacts = [
    { label: '拟议关税公告', public_date: '2026-12-01', text: '行政部门拟对目标国原产车用锂电池及储能设备分别加征50%和25%关税，公开征求国内供应链成本与替代来源意见。' },
    { label: '产业与替代属性', public_date: '2026-12-01', text: '本土正新建电池产能但短期爬坡受限；储能模组直接关系电网调峰与居民用电成本，车用电池则是重点新兴战略产业。' },
  ];
  wizActors = [
    { label: '美国本土电池制造联盟', camp: 'interest_group', stance: 'support_protection', background: '强烈支持保留50%高关税，为新建本土工厂争取市场空间，抵御海外低价产能。' },
    { label: '美国新能源车企与电网储能协会', camp: 'interest_group', stance: 'oppose_tariff', background: '反对一刀切加税，认为短期内日韩及本土产能难以完全替代，将推高电价与整车售价。' },
    { label: '美国农业与大豆出口协会', camp: 'interest_group', stance: 'oppose_tariff', background: '担心目标国政府对农产品实施对等报复，呼吁保持磋商空间。' },
    { label: '出口市场型议员团体', camp: 'congress', stance: 'oppose_tariff', background: '代表农业出口州施压行政部门警惕外方农产品反制。' },
    { label: '进口竞争型议员团体', camp: 'congress', stance: 'support_protection', background: '代表制造业州呼吁坚决保护本土电池供应链安全。' },
    { label: '跨部门301审查委员会', camp: 'gov_decision', sub_role: 'review_committee', stance: 'neutral_review', background: '' },
    { label: '美国贸易代表办公室 USTR', camp: 'gov_decision', sub_role: 'final_authority', stance: 'neutral_review', background: '' },
    { label: '目标国政府', camp: 'target_gov', stance: 'counter_and_consult', background: '反驳单边关税，准备在磋商与对农产品/能源精准反制间作出回应。' },
  ];
  renderWizardProducts();
  renderWizardFacts();
  renderWizardActors();
  renderWizardSummary();
  showNotice('已填入示范资料，你可以直接在第 1~4 步里修改或直接保存开跑！');
}

function collectWizardPayload() {
  const mode = $('#w-mode').value;
  return {
    title: $('#w-title').value.trim(),
    language: isEn() ? 'en' : 'zh',
    tool_id: $('#w-tool').value,
    cutoff_date: $('#w-cutoff').value,
    simulation_mode: mode,
    products: wizProducts.map(p => ({
      label: p.label,
      hts: p.hts,
      origin: p.origin,
      proposed_additional_rate_pct: p.proposed_additional_rate_pct,
    })),
    facts: wizFacts.map(f => ({
      label: f.label,
      public_date: f.public_date,
      text: f.text,
    })),
    actors: wizActors.map(a => {
      const actor = {
        label: a.label,
        camp: a.camp,
        stance: a.stance,
        background: mode === 'strict_cutoff_eval' ? '' : a.background,
      };
      if (a.camp === 'gov_decision' && a.sub_role) actor.sub_role = a.sub_role;
      return actor;
    }),
    baseline_label: $('#w-cond-a').value.trim(),
    alt_label: $('#w-cond-b').value.trim(),
  };
}

function renderModelStatus(cfg) {
  latestModelCfg = cfg;
  publicDemoMode = Boolean(cfg.public_demo);
  publicDemoReadonly = Boolean(cfg.public_demo && cfg.readonly);
  publicByokSupported = Boolean(cfg.public_demo && cfg.byok_supported && !cfg.readonly);
  const textEl = $('#model-status-text');
  const dotEl = $('#model-status-dot');
  const settingsBtn = $('#open-settings-btn');
  if (settingsBtn) settingsBtn.hidden = publicDemoReadonly;

  const byok = publicByokSupported ? BYOK?.load() : null;
  const quota = cfg.quota;
  let isReady = Boolean(cfg.ready);

  if (textEl) {
    if (publicDemoReadonly) {
      textEl.textContent = isEn() ? 'Public Demo · Replay Mode' : '公开演示模式 · 只读回放';
      isReady = true;
    } else if (publicByokSupported) {
      if (byok) {
        textEl.textContent = isEn()
          ? `Custom API (${byok.model}) · Unlimited`
          : `自定义 API (${byok.model}) · 不限次`;
        isReady = true;
      } else if (quota?.enabled) {
        if (quota.global_daily_exhausted) {
          textEl.textContent = isEn() ? 'Daily Cap Hit · Use Own API' : '今日免费额度已满 · 自配 API';
          isReady = false;
        } else if (quota.remaining_free_runs > 0) {
          textEl.textContent = isEn()
            ? `Free Runs: ${quota.remaining_free_runs}/${quota.max_free_runs} Left`
            : `免费推演剩余 ${quota.remaining_free_runs}/${quota.max_free_runs} 次`;
          isReady = Boolean(cfg.ready);
        } else {
          textEl.textContent = isEn()
            ? `0/${quota.max_free_runs} Free Left · Set Own API`
            : `免费 0/${quota.max_free_runs} 次 · 点击自配 API`;
          isReady = false;
        }
      } else {
        textEl.textContent = cfg.ready
          ? (isEn() ? `Public Demo · Live (${cfg.model})` : `公开演示 · 已就绪 (${cfg.model})`)
          : (isEn() ? 'Public Demo · Set Own API' : '公开演示 · 点击自配 API');
      }
    } else {
      textEl.textContent = cfg.ready
        ? (isEn() ? `LLM Ready (${cfg.model})` : `模型已就绪 (${cfg.model})`)
        : (isEn() ? 'LLM Not Configured' : '模型未配置 · 点击设置');
    }
  }
  if (dotEl) dotEl.classList.toggle('ready', isReady);
  return cfg;
}

async function refreshModelStatus() {
  const cfg = await api('/api/v2/model-config');
  return renderModelStatus(cfg);
}

function setCfgModalFeedback(msg, isOk = false) {
  const box = $('#cfg-modal-feedback');
  if (!box) return;
  box.textContent = msg || '';
  box.hidden = !msg;
  box.classList.toggle('ok', Boolean(isOk));
}

async function openModelConfigModal({ triggerCode = '' } = {}) {
  showError('');
  setCfgModalFeedback('');
  const cfg = await refreshModelStatus();
  if (cfg.public_demo && cfg.readonly) {
    showNotice(isEn()
      ? 'Public Demo Mode (Read-Only): All archived runs, 6-drawer audits, guardrails, and comparisons are open for exploration.'
      : '当前为公开演示只读模式：所有已保存的推演过程、6抽屉门禁、红线审计与历史对照均可完整回放浏览。');
    return;
  }

  const titleEl = $('#cfg-modal-title');
  const subEl = $('#cfg-modal-sub');
  const bannerEl = $('#cfg-quota-banner');
  const rememberWrap = $('#cfg-remember-wrap');
  const rememberInput = $('#cfg-remember');
  const rememberLabel = $('#cfg-remember-label');
  const securityEl = $('#cfg-security-note');
  const clearBtn = $('#cfg-clear-btn');
  const testBtn = $('#cfg-test-btn');
  const saveBtn = $('#cfg-save-btn');
  const keyInput = $('#cfg-api-key');

  if (cfg.public_demo && cfg.byok_supported) {
    const saved = BYOK?.load();
    const quota = cfg.quota || {};
    const used = Number(quota.used_free_runs ?? 0);
    const max = Number(quota.max_free_runs ?? 3);
    const rem = Number(quota.remaining_free_runs ?? Math.max(0, max - used));

    if (titleEl) {
      titleEl.textContent = isEn()
        ? 'Configure Your Own API Key (Browser Only)'
        : '配置自定义 API 密钥（仅保存在浏览器）';
    }
    if (subEl) {
      subEl.textContent = isEn()
        ? 'Supports DeepSeek or any public OpenAI-compatible HTTPS endpoint.'
        : '支持 DeepSeek 官方或任意兼容 OpenAI 接口的公网 HTTPS 地址。';
    }
    if (bannerEl) {
      bannerEl.hidden = false;
      bannerEl.classList.remove('warn', 'ready');
      if (triggerCode === 'free_quota_exceeded' || (!saved && quota.enabled && rem <= 0)) {
        bannerEl.classList.add('warn');
        bannerEl.textContent = isEn()
          ? `Free demo quota reached (${used}/${max} simulations). Enter your own API key below for unlimited live runs; all archived replays and comparisons remain permanently free.`
          : `免费体验额度已用完（${used}/${max} 次推演）。填写你自己的 API 密钥即可继续不限次推演；所有已有推演回放与历史对照仍永久免费。`;
      } else if (triggerCode === 'global_daily_limit' || (!saved && quota.global_daily_exhausted)) {
        bannerEl.classList.add('warn');
        bannerEl.textContent = isEn()
          ? 'Daily public server quota has been reached. Enter your own API key below to continue running live simulations immediately.'
          : '今日公开演示全站免费额度已达上限。填入你自己的 API 密钥即可立即继续实时推演。';
      } else if (saved) {
        bannerEl.classList.add('ready');
        const scopeText = saved.remember
          ? (isEn() ? 'saved in browser' : '保存在本机浏览器')
          : (isEn() ? 'current tab only' : '仅当前标签页有效');
        bannerEl.textContent = isEn()
          ? `Custom API active: ${saved.model} (${BYOK.maskKey(saved.api_key)} · ${scopeText}). Unlimited live simulations enabled.`
          : `已启用自定义 API：${saved.model}（密钥 ${BYOK.maskKey(saved.api_key)} · ${scopeText}），推演不限次数。`;
      } else {
        bannerEl.textContent = isEn()
          ? `Remaining free demo quota: ${rem}/${max} simulations (deducted once per run on its first live step; forks count as 1 run). You may also configure your own API key anytime for unlimited runs.`
          : `当前剩余免费推演额度：${rem}/${max} 次（按场次计次，首次推进扣 1 次，Fork 分叉计 1 次）。也可随时填入自己的 API 密钥不限次使用。`;
      }
    }
    $('#cfg-base-url').value = saved?.base_url || 'https://api.deepseek.com';
    $('#cfg-model').value = saved?.model || 'deepseek-chat';
    if (keyInput) {
      keyInput.value = '';
      keyInput.placeholder = saved
        ? (isEn() ? `Saved (${BYOK.maskKey(saved.api_key)}) — leave blank to keep` : `已保存（${BYOK.maskKey(saved.api_key)}），留空则保持不变`)
        : (isEn() ? 'Paste your API key (sk-...)' : '粘贴你的 API Key (sk-...)');
    }
    if (rememberWrap) rememberWrap.hidden = false;
    if (rememberInput) rememberInput.checked = Boolean(saved?.remember);
    if (rememberLabel) {
      rememberLabel.textContent = isEn()
        ? 'Remember in this browser (localStorage; otherwise cleared automatically when you close this tab)'
        : '记住在本机浏览器（不勾选则仅当前标签页有效，关闭页面自动清除）';
    }
    if (securityEl) {
      securityEl.hidden = false;
      securityEl.textContent = isEn()
        ? '🔒 Your API key stays strictly in your browser and is sent ephemerally over HTTPS per simulation step. It is never stored on the server or written to logs.'
        : '🔒 密钥仅保存在你当前浏览器内，每次推演通过 HTTPS 请求头临时调用，绝不写入服务器磁盘或推演日志，且仅允许公网 HTTPS 接口。';
    }
    if (clearBtn) {
      clearBtn.hidden = !saved;
      clearBtn.textContent = isEn() ? 'Clear Custom Key' : '清除自定义密钥';
    }
    if (testBtn) {
      testBtn.hidden = false;
      testBtn.textContent = isEn() ? 'Test Connection' : '测试连接';
    }
    if (saveBtn) {
      saveBtn.textContent = isEn() ? 'Save & Use Custom API' : '保存并使用自定义 API';
    }
  } else {
    if (titleEl) titleEl.textContent = isEn() ? 'LLM API Configuration (Local Only)' : '配置大模型接口（仅保存在本机）';
    if (subEl) {
      subEl.textContent = isEn()
        ? 'Supports DeepSeek or any OpenAI-compatible HTTPS endpoint. API keys are saved locally (0600 permissions) and never uploaded.'
        : '支持 DeepSeek 官方或兼容 OpenAI 接口的 HTTPS 地址。密钥仅写入本机私有文件，不上传外部。';
    }
    if (bannerEl) bannerEl.hidden = true;
    if (rememberWrap) rememberWrap.hidden = true;
    if (securityEl) securityEl.hidden = true;
    if (clearBtn) clearBtn.hidden = true;
    if (testBtn) testBtn.hidden = true;
    if (saveBtn) saveBtn.textContent = isEn() ? 'Save Configuration' : '保存模型设置';
    $('#cfg-base-url').value = cfg.base_url || 'https://api.deepseek.com';
    $('#cfg-model').value = cfg.model || 'deepseek-flash';
    if (keyInput) {
      keyInput.value = '';
      keyInput.placeholder = isEn() ? 'Paste your API key (sk-...)' : '输入新的 API Key';
    }
  }
  $('#model-cfg-modal').showModal();
}

function handleQuotaError(err) {
  if (err?.quota && latestModelCfg) {
    latestModelCfg = { ...latestModelCfg, quota: err.quota };
    renderModelStatus(latestModelCfg);
  }
  if (publicByokSupported && BYOK?.isQuotaTriggerCode(err?.code)) {
    const varModal = $('#compare-var-modal');
    if (varModal?.open) varModal.close();
    openModelConfigModal({ triggerCode: err.code }).catch(() => {});
    return true;
  }
  return false;
}

async function boot() {
  I18N?.applyStatic();
  initDefaultWizard();
  I18N?.onChange(() => {
    syncWizardForLanguageChange();
    refreshModelStatus().catch(() => {}).finally(() => {
      renderCases();
      renderRuns();
    });
  });
  const [cat, runRes] = await Promise.all([
    api('/api/v2/catalog'),
    api('/api/v2/runs'),
    refreshModelStatus().catch(() => {}),
  ]);
  cases = cat.cases || [];
  runs = runRes.runs || [];
  renderCases();
  renderRuns();
}

document.addEventListener('click', async e => {
  if (e.target.closest('#lang-toggle-btn')) { I18N?.toggleLang(); return; }
  const tabBtn = e.target.closest('.entry-tab');
  if (tabBtn) { switchTab(tabBtn.dataset.tab); return; }

  const filterBtn = e.target.closest('[data-tool]');
  if (filterBtn) {
    activeToolFilter = filterBtn.dataset.tool;
    document.querySelectorAll('[data-tool]').forEach(b => b.classList.toggle('active', b === filterBtn));
    renderCases();
    return;
  }

  const condTrigger = e.target.closest('.cond-trigger');
  if (condTrigger) {
    const dd = condTrigger.closest('.cond-dropdown');
    const menu = dd?.querySelector('.cond-menu');
    const willOpen = menu?.hidden;
    document.querySelectorAll('.cond-menu').forEach(m => { m.hidden = true; });
    document.querySelectorAll('.cond-trigger').forEach(t => t.setAttribute('aria-expanded', 'false'));
    if (menu && willOpen) {
      menu.hidden = false;
      condTrigger.setAttribute('aria-expanded', 'true');
    }
    return;
  }

  const condOpt = e.target.closest('.cond-opt');
  if (condOpt) {
    const dd = condOpt.closest('.cond-dropdown');
    if (dd) {
      const val = condOpt.dataset.condVal || 'baseline';
      const shortLabel = condOpt.dataset.shortLabel || condOpt.querySelector('.cond-opt-title')?.textContent || '';
      const hiddenInput = dd.querySelector('[data-case-cond]');
      if (hiddenInput) hiddenInput.value = val;
      const valLabel = dd.querySelector('.cond-val-label');
      if (valLabel) valLabel.textContent = shortLabel;
      dd.querySelectorAll('.cond-opt').forEach(o => {
        const isActive = o === condOpt;
        o.classList.toggle('active', isActive);
        o.setAttribute('aria-selected', isActive ? 'true' : 'false');
      });
      const menu = dd.querySelector('.cond-menu');
      if (menu) menu.hidden = true;
      dd.querySelector('.cond-trigger')?.setAttribute('aria-expanded', 'false');
    }
    return;
  }

  // 点击外部区域时收起已打开的下拉框
  if (!e.target.closest('.cond-dropdown')) {
    document.querySelectorAll('.cond-menu').forEach(m => { m.hidden = true; });
    document.querySelectorAll('.cond-trigger').forEach(t => t.setAttribute('aria-expanded', 'false'));
  }

  const delRunBtn = e.target.closest('[data-del-run]');
  if (delRunBtn) {
    openDeleteRunModal(delRunBtn.dataset.delRun);
    return;
  }
  if (e.target.id === 'del-run-cancel-btn' || e.target.id === 'del-run-cancel-btn2') {
    pendingDeleteRunId = null;
    $('#delete-run-modal').close();
    return;
  }
  if (e.target.id === 'del-run-confirm-btn' && pendingDeleteRunId) {
    showError('');
    showNotice('');
    const btn = $('#del-run-confirm-btn');
    btn.disabled = true;
    btn.textContent = isEn() ? 'Deleting…' : '正在删除…';
    try {
      const res = await api(`/api/v2/runs/${encodeURIComponent(pendingDeleteRunId)}?force=true`, { method: 'DELETE' });
      runs = res.runs || runs.filter(r => r.run_id !== pendingDeleteRunId);
      pendingDeleteRunId = null;
      $('#delete-run-modal').close();
      renderRuns();
      showNotice(isEn() ? 'Simulation run deleted.' : '已删除该场推演记录。');
    } catch (err) {
      showError(err.message);
      btn.disabled = false;
      btn.textContent = isEn() ? 'Delete Permanently' : '确认永久删除';
    }
    return;
  }

  const wPill = e.target.closest('[data-wstep]');
  if (wPill) { switchWizardStep(Number(wPill.dataset.wstep)); return; }

  const wNext = e.target.closest('[data-wnext]');
  if (wNext) { switchWizardStep(Number(wNext.dataset.wnext)); return; }

  const startBtn = e.target.closest('[data-start-case]');
  if (startBtn) {
    showError('');
    const caseId = startBtn.dataset.startCase;
    const cond = document.querySelector(`[data-case-cond="${CSS.escape(caseId)}"]`)?.value || 'baseline';
    if (publicDemoReadonly) {
      const archived = findArchivedRunForCase(caseId, cond === '__compare__');
      if (archived) {
        const suffix = isEn() ? '&lang=en' : '';
        window.location.href = `/stage?run=${encodeURIComponent(archived.run_id)}${suffix}`;
      } else {
        showNotice(isEn()
          ? 'Public Demo is read-only. Open cases marked "Archived Run" or switch to "Resume Simulation" to inspect completed runs.'
          : '当前为公开演示只读模式：请选择带有「含实测记录」标签的案例，或切换到「恢复推演」浏览全部已完成推演与历史对照。');
      }
      return;
    }
    if (cond === '__compare__') {
      openCompareVarModal(caseId);
      return;
    }
    startBtn.disabled = true;
    startBtn.textContent = isEn() ? 'Launching…' : '正在创建…';
    try {
      const created = await api('/api/v2/runs', { method: 'POST', body: JSON.stringify({ case_id: caseId, condition: cond }) });
      window.location.href = `/stage?run=${encodeURIComponent(created.manifest.run_id)}`;
    } catch (err) {
      showError(err.message);
      handleQuotaError(err);
      startBtn.disabled = false;
      startBtn.textContent = isEn() ? 'Launch Simulation →' : '开始推演 →';
    }
    return;
  }

  if (e.target.id === 'var-modal-close') {
    $('#compare-var-modal').close();
    return;
  }

  if (e.target.closest('#open-model-cfg-btn, #open-settings-btn')) {
    openModelConfigModal().catch(err => showError(err.message));
    return;
  }
  if (e.target.id === 'cfg-modal-close') {
    $('#model-cfg-modal').close();
    return;
  }
  if (e.target.closest('#open-help-btn')) {
    $('#help-modal')?.showModal();
    return;
  }
  if (e.target.id === 'help-modal-close') {
    $('#help-modal')?.close();
    return;
  }
  if (e.target.id === 'cfg-clear-btn') {
    BYOK?.clear();
    $('#model-cfg-modal').close();
    await refreshModelStatus().catch(() => {});
    showNotice(isEn()
      ? 'Custom API key cleared; switched back to public demo free quota.'
      : '已清除自定义 API 密钥，已切回公开演示免费额度。');
    return;
  }
  if (e.target.id === 'cfg-test-btn' && publicByokSupported) {
    setCfgModalFeedback('');
    const saved = BYOK?.load();
    const candidate = {
      base_url: $('#cfg-base-url').value.trim() || 'https://api.deepseek.com',
      model: $('#cfg-model').value.trim(),
      api_key: $('#cfg-api-key').value.trim() || saved?.api_key || '',
    };
    const btn = $('#cfg-test-btn');
    btn.disabled = true;
    btn.textContent = isEn() ? 'Testing…' : '测试中…';
    try {
      const res = await api('/api/v2/byok/validate', {
        method: 'POST',
        body: JSON.stringify({ test_connection: true }),
        byokOverride: candidate,
      });
      setCfgModalFeedback(
        isEn() ? `Connection succeeded (${res.model}). Click Save to activate.` : `连接测试成功（${res.model}），点击右侧保存即可启用。`,
        true,
      );
    } catch (err) {
      setCfgModalFeedback(err.message, false);
    } finally {
      btn.disabled = false;
      btn.textContent = isEn() ? 'Test Connection' : '测试连接';
    }
    return;
  }
  if (e.target.id === 'cfg-save-btn') {
    showError('');
    setCfgModalFeedback('');
    if (publicByokSupported) {
      const saved = BYOK?.load();
      const candidate = {
        base_url: $('#cfg-base-url').value.trim() || 'https://api.deepseek.com',
        model: $('#cfg-model').value.trim(),
        api_key: $('#cfg-api-key').value.trim() || saved?.api_key || '',
        remember: Boolean($('#cfg-remember')?.checked),
      };
      const btn = $('#cfg-save-btn');
      btn.disabled = true;
      try {
        const res = await api('/api/v2/byok/validate', {
          method: 'POST',
          body: JSON.stringify({ test_connection: false }),
          byokOverride: candidate,
        });
        BYOK?.save({
          api_key: candidate.api_key,
          model: res.model,
          base_url: res.base_url,
          remember: candidate.remember,
        });
        $('#model-cfg-modal').close();
        await refreshModelStatus().catch(() => {});
        showNotice(isEn()
          ? `Custom API (${res.model}) enabled in your browser — unlimited runs unlocked!`
          : `已启用自定义 API（${res.model}），仅保存在当前浏览器，现在可不限次推演！`);
      } catch (err) {
        setCfgModalFeedback(err.message, false);
      } finally {
        btn.disabled = false;
      }
      return;
    }
    try {
      await api('/api/v2/model-config', {
        method: 'POST',
        body: JSON.stringify({
          base_url: $('#cfg-base-url').value.trim(),
          model: $('#cfg-model').value.trim(),
          api_key: $('#cfg-api-key').value.trim(),
        }),
      });
      $('#model-cfg-modal').close();
      await refreshModelStatus();
      showNotice(isEn() ? 'Model configuration saved locally.' : '模型连接设置已保存到本机！');
    } catch (err) {
      setCfgModalFeedback(err.message, false);
    }
    return;
  }

  if (e.target.id === 'var-confirm-btn' && pendingCompareCaseId) {
    const chosen = document.querySelector('input[name="var-choice"]:checked')?.value;
    let condition = chosen;
    let customNote = '';
    if (chosen === '__custom__') {
      condition = 'baseline';
      customNote = $('#var-custom-text').value.trim();
      if (!customNote) { showError(isEn() ? 'Please specify the single counterfactual variable to modify.' : '请先填写你要改变的这一个条件'); return; }
    }
    showError('');
    const btn = $('#var-confirm-btn');
    btn.disabled = true; btn.textContent = isEn() ? 'Launching…' : '正在启动…';
    try {
      const created = await api('/api/v2/runs', {
        method: 'POST',
        body: JSON.stringify({ case_id: pendingCompareCaseId, condition, custom_variable_note: customNote }),
      });
      window.location.href = `/stage?run=${encodeURIComponent(created.manifest.run_id)}`;
    } catch (err) {
      showError(err.message);
      handleQuotaError(err);
      btn.disabled = false; btn.textContent = isEn() ? 'Confirm & Launch Counterfactual →' : '确认变量并开始对照推演 →';
    }
    return;
  }

  if (e.target.id === 'add-product-btn') {
    wizProducts.push({ label: '', hts: '', origin: isEn() ? 'Target Country' : '目标国', proposed_additional_rate_pct: 25, _autoOrigin: true });
    renderWizardProducts();
    renderWizardSummary();
    return;
  }
  if (e.target.id === 'add-fact-btn') {
    wizFacts.push({ label: '', public_date: $('#w-cutoff').value || '2026-12-01', text: '' });
    renderWizardFacts();
    renderWizardSummary();
    return;
  }
  if (e.target.id === 'add-actor-btn') {
    wizActors.push({ label: '', camp: 'interest_group', stance: 'oppose_tariff', background: '' });
    renderWizardActors();
    renderWizardSummary();
    return;
  }
  if (e.target.dataset.delProd !== undefined) { wizProducts.splice(Number(e.target.dataset.delProd), 1); renderWizardProducts(); renderWizardSummary(); return; }
  if (e.target.dataset.delFact !== undefined) { wizFacts.splice(Number(e.target.dataset.delFact), 1); renderWizardFacts(); renderWizardSummary(); return; }
  if (e.target.dataset.delActor !== undefined) { wizActors.splice(Number(e.target.dataset.delActor), 1); renderWizardActors(); renderWizardSummary(); return; }
  if (e.target.id === 'fill-sample-btn') { fillSampleCase(); return; }

  if (e.target.id === 'save-case-only-btn' || e.target.id === 'save-and-start-btn') {
    showError(''); showNotice('');
    try {
      const res = await api('/api/v2/cases', { method: 'POST', body: JSON.stringify(collectWizardPayload()) });
      cases = res.cases;
      renderCases();
      if (e.target.id === 'save-and-start-btn') {
        const created = await api('/api/v2/runs', { method: 'POST', body: JSON.stringify({ case_id: res.case.case_id, condition: 'baseline' }) });
        window.location.href = `/stage?run=${encodeURIComponent(created.manifest.run_id)}`;
      } else {
        switchTab('library');
        showNotice(isEn() ? `Case "${res.case.title}" created and saved.` : `已成功创建并保存案例《${res.case.title}》！`);
      }
    } catch (err) {
      showError(err.message);
      handleQuotaError(err);
    }
  }
});

function syncWizardFieldFromTarget(target) {
  if (!target) return false;
  if (target.id === 'w-cond-a') {
    wizDirty.condA = true;
    renderWizardSummary();
    return true;
  }
  if (target.id === 'w-cond-b') {
    wizDirty.condB = true;
    renderWizardSummary();
    return true;
  }
  if (target.id === 'w-title' || target.id === 'w-tool' || target.id === 'w-cutoff') {
    renderWizardSummary();
    return true;
  }
  if (target.id === 'w-mode') {
    renderWizardActors();
    renderWizardSummary();
    return true;
  }
  const idx = Number(target.dataset.idx);
  if (target.dataset.pfield && wizProducts[idx]) {
    const field = target.dataset.pfield;
    wizProducts[idx][field] = target.value;
    if (wizProducts[idx]._dirty) wizProducts[idx]._dirty[field] = true;
    renderWizardSummary();
    return true;
  }
  if (target.dataset.ffield && wizFacts[idx]) {
    const field = target.dataset.ffield;
    wizFacts[idx][field] = target.value;
    if (wizFacts[idx]._dirty) wizFacts[idx]._dirty[field] = true;
    return true;
  }
  if (target.dataset.afield && wizActors[idx]) {
    const field = target.dataset.afield;
    if (field === 'camp') {
      if (target.value === 'gov_final') {
        wizActors[idx].camp = 'gov_decision';
        wizActors[idx].sub_role = 'final_authority';
      } else if (target.value === 'gov_decision') {
        wizActors[idx].camp = 'gov_decision';
        wizActors[idx].sub_role = 'review_committee';
      } else {
        wizActors[idx].camp = target.value;
        delete wizActors[idx].sub_role;
      }
    } else {
      wizActors[idx][field] = target.value;
    }
    if (wizActors[idx]._dirty) wizActors[idx]._dirty[field] = true;
    return true;
  }
  return false;
}

document.addEventListener('input', e => {
  if (e.target.id === 'case-search-input') {
    caseSearchQuery = e.target.value || '';
    renderCases();
    return;
  }
  syncWizardFieldFromTarget(e.target);
});

document.addEventListener('change', e => {
  if (e.target.name === 'var-choice') {
    document.querySelectorAll('.var-option').forEach(lbl => {
      lbl.classList.toggle('selected', lbl.querySelector('input')?.checked);
    });
    $('#var-custom-box').hidden = e.target.value !== '__custom__';
    return;
  }
  syncWizardFieldFromTarget(e.target);
});

document.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    document.querySelectorAll('.cond-menu').forEach(m => { m.hidden = true; });
    document.querySelectorAll('.cond-trigger').forEach(t => t.setAttribute('aria-expanded', 'false'));
  }
});

boot().catch(e => showError(e.message));
