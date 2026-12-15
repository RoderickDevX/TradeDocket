'use strict';
(function () {
  const STORAGE_KEY = 'sanctionsim_lang';

  function detectInitialLang() {
    try {
      const qs = new URLSearchParams(window.location.search).get('lang');
      if (qs === 'en' || qs === 'zh') {
        localStorage.setItem(STORAGE_KEY, qs);
        return qs;
      }
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved === 'en' || saved === 'zh') return saved;
    } catch (_) {}
    return 'zh';
  }

  let currentLang = detectInitialLang();

  const EN_DICT = {
    pageTitleHome: 'TradeDocket · Institutional Trade Policy Workbench',
    pageTitleStage: 'Simulation Stage · TradeDocket',
    brandTitle: 'TradeDocket',
    heroTitle: 'Open-Source Multi-Agent Workbench for Institutional Trade Policy Simulation',
    settings: 'Settings',
    help: 'Guide',
    tabLibrary: 'Case Library',
    tabWizard: 'Create Case',
    tabHistory: 'Resume Runs',
    filterTypeLabel: 'Statutory Track:',
    searchPlaceholder: 'Search global cases (e.g., EU EV, Japan, China, Australia, 301, Huawei)',
    wizardHeading: 'Create New Case',
    wizardSubHeading: 'Author a new case in 4 structured steps',
    wizardSubDesc: 'No code required. Configure statutory rules, temporal cutoff, official facts, and stakeholders to synthesize a runnable simulation.',
    fillSampleBtn: 'Load Sample (EV Battery Tariffs)',
    wStep1: '1. Scope & Cutoff',
    wStep2: '2. Official Facts',
    wStep3: '3. Actors & Stances',
    wStep4: '4. Counterfactuals & Save',
    w1Title: 'Step 1: Define Case Scope, Statutory Track, and Temporal Cutoff',
    w1CaseName: 'Case Title *',
    w1CasePlaceholder: 'e.g., 2026 EV Lithium-Ion Battery Tariff Review',
    w1ToolLabel: 'Statutory Sanction Track *',
    w1ToolTariff: 'Administrative Tariffs (Notice-and-Comment Hearing + Executive Decision)',
    w1ToolEntity: 'Export Controls / Entity List (Confidential ERC Review + Post-Enactment TGL)',
    w1ToolBill: 'Congressional Sanctions Bill (Committee Markup + Presidential Signature)',
    w1CutoffLabel: 'Temporal Cutoff Date (Post-cutoff outcomes sealed from agents) *',
    w1ModeLabel: 'Simulation Mode',
    w1ModeTeaching: 'Teaching Simulation (Allows custom stakeholder background notes)',
    w1ModeStrict: 'Strict Cutoff Evaluation (Dated pre-cutoff official facts only)',
    w1ProductsTitle: 'Target Products / Controlled Items',
    w1AddProduct: '+ Add Target Item',
    w1Next: 'Next: Official Facts →',
    w2Title: 'Step 2: Add Pre-Cutoff Official Facts (Drawer 1)',
    w2Desc: 'Break background evidence into concise cards: statutory basis, strategic sector linkage, and domestic alternatives.',
    w2AddFact: '+ Add Fact Card',
    w2Back: '← Back',
    w2Next: 'Next: Select Actors →',
    w3Title: 'Step 3: Configure 6–10 Stakeholder Actors & Profiles',
    w3Desc: 'Must include at least 1 Executive Final Authority (e.g., USTR / BIS / White House).',
    w3AddActor: '+ Add Actor',
    w3Next: 'Next: Counterfactuals →',
    w4Title: 'Step 4: Configure Paired Counterfactual Conditions (Optional)',
    w4Desc: 'Name Branch A (Baseline) and Branch B (Counterfactual) for SHA-256 paired branching experiments.',
    w4CondA: 'Branch A (Baseline Label)',
    w4CondB: 'Branch B (Counterfactual Label)',
    w4SaveOnly: 'Save to Case Library',
    w4SaveStart: 'Save & Launch Simulation →',
    resumeHeading: 'Resume Saved Runs',
    varModalTitle: 'Select Single Variable to Perturb',
    varModalSub: 'Counterfactual runs keep all other case inputs identical while perturbing only the selected variable.',
    varCustomLabel: 'Specify the single counterfactual perturbation (e.g., Target government threatens immediate agricultural retaliation):',
    varCustomPlaceholder: 'Enter the single condition to perturb...',
    varConfirmBtn: 'Confirm & Launch Counterfactual →',
    modelCfgTitle: 'LLM API Configuration (Local Only)',
    modelCfgSub: 'Supports DeepSeek or any OpenAI-compatible HTTPS endpoint. API keys are saved locally (0600 permissions) and never uploaded.',
    cfgBaseUrl: 'Base URL',
    cfgModel: 'Model Name',
    cfgApiKey: 'API Key',
    cfgApiKeyPlaceholder: 'Paste your API key (sk-...)',
    saveModelCfg: 'Save Configuration',
    delRunTitle: 'Delete Saved Run',
    delRunKeep: 'Keep Run',
    delRunConfirm: 'Permanently Delete',
    helpTitle: 'TradeDocket Quick Guide',
    helpH1: '1. Three Switchable Statutory Tracks',
    helpP1: 'One configuration-driven engine executes Administrative Tariffs (public hearings), Export Controls / Entity List (confidential ERC review + post-enactment licensing), and Congressional Sanctions Bills (committee markup + signature/veto).',
    helpH2: '2. 6-Drawer RBAC Isolation & 7 Deterministic Guardrails',
    helpP2: 'Agents only see permitted drawers (target governments cannot see private domestic lobbying; Drawer 6 real-world history stays physically sealed). Every step is validated by 7 deterministic guardrails with guardrail-guided self-repair.',
    helpH3: '3. SHA-256 Paired Branching & Drawer 6 Unlock',
    helpP3: 'Fork single-variable counterfactual branches from an immutable SHA-256 snapshot. Once two paired branches complete and lock, compare divergences and unlock Drawer 6 official historical ground truth.',
    // Stage header & panels
    backToLibrary: '← Library',
    officialFacts: 'Official Facts',
    modelSettings: 'Model Config',
    graphTitle: 'Policy Interaction Graph',
    edgeLabels: 'All Labels',
    resetView: 'Reset',
    fullscreen: 'Fullscreen',
    legendGov: 'Gov Hub',
    legendHawk: 'Hawk',
    legendDove: 'Dove',
    legendCongress: 'Congress',
    legendForeign: 'Target Gov',
    legendProduct: 'Target Item',
    tabFeed: 'Feed',
    tabProducts: 'Balance',
    tabActors: 'Actors',
    feedTip: 'Click cards for rationales or click graph nodes to focus',
    actorsTip: 'Click an actor to inspect authority & 6-drawer access',
    expandAll: 'Expand All',
    collapseAll: 'Collapse All',
    modalDetail: 'Details',
    close: 'Close',
    cancel: 'Cancel',
  };

  const ZH_DICT = {
    pageTitleHome: '贸易制裁推演沙盘 · 多智能体贸易制裁推演与政策评估平台',
    pageTitleStage: '博弈推演工作台 · 贸易制裁多智能体研究系统',
    brandTitle: '贸易制裁推演沙盘',
    heroTitle: '多智能体贸易制裁推演与政策评估平台',
    settings: '设置',
    help: '帮助',
    tabLibrary: '历史案例库',
    tabWizard: '创建新案例',
    tabHistory: '恢复推演',
    filterTypeLabel: '制裁类型：',
    searchPlaceholder: '搜索多国案例（如 欧盟电动车、日韩、中澳、欧美、301）',
    wizardHeading: '创建新案例',
    wizardSubHeading: '导入全新案例：只需准备这 4 样资料',
    wizardSubDesc: '不用写任何代码。填好后系统会自动按所选制裁规则排好博弈顺序，并保存进案例库。',
    fillSampleBtn: '填入一例“新能源关税”示范资料',
    wStep1: '1. 基本信息与时间边界',
    wStep2: '2. 官方公开事实卡片',
    wStep3: '3. 上场角色与立场小传',
    wStep4: '4. 对照开关并创建',
    w1Title: '第 1 步：定好今天演什么、用哪套规则、卡在哪个日期',
    w1CaseName: '案例名称 *',
    w1CasePlaceholder: '例如：2026年对特定进口电动车加征关税预测',
    w1ToolLabel: '使用哪种制裁工具规则 *',
    w1ToolTariff: '关税类（公开征求意见 + 听证 + 行政拍板）',
    w1ToolEntity: '实体清单 / 出口管制类（内部保密审查 + 落地申请许可）',
    w1ToolBill: '国会贸易制裁法案类（两院提案审议投票 + 总统签署）',
    w1CutoffLabel: '信息截点日期（此日期后的结果不会透露给 AI）*',
    w1ModeLabel: '推演模式',
    w1ModeTeaching: '机制推演模式（允许为角色附加背景设定）',
    w1ModeStrict: '严格预测模式（只使用截点日期前已公开事实）',
    w1ProductsTitle: '本次制裁针对的标的物 / 商品清单',
    w1AddProduct: '+ 添加一项标的物',
    w1Next: '下一步：填写官方公开事实 →',
    w2Title: '第 2 步：导入当时大家都能看到的“官方公开事实”',
    w2Desc: '建议拆成几条简短卡片：官方为什么要制裁？这些商品是不是关键产业？本国有没有替代品？',
    w2AddFact: '+ 添加一条事实',
    w2Back: '← 返回上一步',
    w2Next: '下一步：挑选上场角色 →',
    w3Title: '第 3 步：激活 6–10 个核心上场角色，写一段立场小传',
    w3Desc: '必须包含至少 1 个“政府最终拍板端”（如 USTR / BIS / 白宫）。其他可按需增减利益集团、议员和目标国政府。',
    w3AddActor: '+ 添加一个角色',
    w3Next: '下一步：设置对照开关 →',
    w4Title: '第 4 步：设置你想对比的两个情景条件（可选），保存并开演',
    w4Desc: '如果你想以后做“分叉对比实验”，先给两条对比路线起好名字；如果只跑单场预测，保留默认即可。',
    w4CondA: '路线 A（基线情景名称）',
    w4CondB: '路线 B（对照情景名称）',
    w4SaveOnly: '仅保存进案例库',
    w4SaveStart: '保存并立即开始推演 →',
    resumeHeading: '恢复推演',
    varModalTitle: '选择要改变的一个变量',
    varModalSub: '对照实验会在保持其他条件与原本一致的前提下，只修改你选中的这一个变量。',
    varCustomLabel: '请写明你要改变的这一个条件（例如：假设对方立刻宣布对农产品加税反制，或假设委员会优先考虑消费者涨价）',
    varCustomPlaceholder: '输入你想改变的单个条件...',
    varConfirmBtn: '确认变量并开始对照推演 →',
    modelCfgTitle: '配置大模型接口（仅保存在本机）',
    modelCfgSub: '支持 DeepSeek 官方或兼容 OpenAI 接口的 HTTPS 地址。密钥仅写入本机私有文件，不上传外部。',
    cfgBaseUrl: '接口地址（Base URL）',
    cfgModel: '模型名称（Model）',
    cfgApiKey: 'API 密钥（API Key）',
    cfgApiKeyPlaceholder: '输入新的 API Key',
    saveModelCfg: '保存模型设置',
    delRunTitle: '删除推演记录',
    delRunKeep: '保留记录',
    delRunConfirm: '确认永久删除',
    helpTitle: '使用说明 · 贸易制裁推演沙盘',
    helpH1: '1. 三类贸易制裁工具统一推演',
    helpP1: '系统支持行政关税（如 301 关税）、出口管制/实体清单（保密审查 + 落地许可）以及国会制裁法案（两院提案审议 + 总统签署），自动按所选工具切换程序与角色权限。',
    helpH2: '2. 六抽屉信息隔离与七条防胡话红线',
    helpP2: '每个角色仅能读取有权限的档案抽屉（目标国无法偷看私下游说，真实历史结局锁在抽屉 6），每步生成均经过 7 条防越权、防剧透、防编造数字红线实时校验。',
    helpH3: '3. 同源反事实分叉与历史解锁',
    helpP3: '到达分叉点后可以派生对照路线。完成并锁定两条同源路线后可比较结果，采用不同实验条件的路线还可查看抽屉 6 留出历史。',
    backToLibrary: '← 案例库',
    officialFacts: '官方事实',
    modelSettings: '模型设置',
    graphTitle: '博弈关系图谱',
    edgeLabels: '全部连线标签',
    resetView: '重置',
    fullscreen: '全屏',
    legendGov: '政府中枢',
    legendHawk: '保护派',
    legendDove: '豁免派',
    legendCongress: '国会两院',
    legendForeign: '目标国',
    legendProduct: '标的物',
    tabFeed: '交锋实况',
    tabProducts: '标的物天平',
    tabActors: '角色档案',
    feedTip: '点击卡片展开理由，或点击左侧节点聚焦',
    actorsTip: '点击角色查看其权限边界与抽屉隔离设定',
    expandAll: '展开全部理由',
    collapseAll: '收起全部理由',
    modalDetail: '详细资料',
    close: '关闭',
    cancel: '取消',
  };

  const MAPS = {
    toolNames: {
      zh: { tariff_301: '关税与配额类', entity_list: '出口管制 / 实体清单类', congress_bill: '国会立法制裁类' },
      en: { tariff_301: 'Administrative Tariffs', entity_list: 'Export Controls / Entity List', congress_bill: 'Congressional Bills' },
    },
    toolShort: {
      zh: { tariff_301: '关税审查推演', entity_list: '出口管制推演', congress_bill: '国会立法推演' },
      en: { tariff_301: 'Tariff Review', entity_list: 'Export Control', congress_bill: 'Sanctions Bill' },
    },
    campNames: {
      zh: { interest_group: '利益集团', congress: '国会两院', gov_decision: '政府审查与拍板', target_gov: '目标国政府' },
      en: { interest_group: 'Interest Groups', congress: 'Congress', gov_decision: 'Executive Review & Authority', target_gov: 'Target Government' },
    },
    skillPlain: {
      zh: {
        initiate_action: '发布立案公告', public_rebuttal: '发表公开声明', bilateral_consult: '发起双边磋商',
        targeted_retaliation: '发出精准反制信号', submit_comment: '提交书面意见', hearing_response: '听证补充答复',
        targeted_lobby: '向议员递交游说', congressional_letter: '发出议员联名信', congressional_inquiry: '提出公开质询',
        legislative_action: '提出或审议法案', review_question: '提出审查提问', review_recommendation: '给出逐项审查建议',
        final_decision: '作出最终模拟拍板', request_exemption: '申请个案豁免或出口许可', post_adjustment: '审批后续调整',
      },
      en: {
        initiate_action: 'Initiate Action', public_rebuttal: 'Public Rebuttal', bilateral_consult: 'Bilateral Consult',
        targeted_retaliation: 'Targeted Retaliation', submit_comment: 'Submit Comment', hearing_response: 'Hearing Response',
        targeted_lobby: 'Private Lobbying', congressional_letter: 'Congressional Letter', congressional_inquiry: 'Public Inquiry',
        legislative_action: 'Legislative Action', review_question: 'Committee Inquiry', review_recommendation: 'Interagency Rec.',
        final_decision: 'Final Determination', request_exemption: 'Exemption / License', post_adjustment: 'Post-Enactment Adj.',
      },
    },
    outcomeLabels: {
      zh: {
        retain: '模拟保留', delete: '模拟删除', conditional_exempt: '附条件豁免', defer: '暂缓实施',
        needs_more_info: '待补充材料', list_entity: '列入实体清单', reject_listing: '暂不列入',
        conditional_license: '附条件许可', pass_and_sign: '通过并签署生效', amend_exemptions: '修改豁免条款', veto_or_stall: '搁置或否决',
      },
      en: {
        retain: 'Retain', delete: 'Remove', conditional_exempt: 'Cond. Exempt', defer: 'Defer',
        needs_more_info: 'Needs Info', list_entity: 'List Entity', reject_listing: 'Reject Listing',
        conditional_license: 'Cond. License', pass_and_sign: 'Pass & Sign', amend_exemptions: 'Amend Carve-Out', veto_or_stall: 'Veto / Stall',
      },
    },
    requestLabels: {
      zh: {
        retain: '主张保留', delete: '请求删除', exempt: '申请豁免', oppose: '反对加税',
        license: '申请许可', grace_period: '申请宽限', keep_deferred: '维持暂缓', support_control: '支持从严管制', amend: '建议修订条款',
      },
      en: {
        retain: 'Retain Duty', delete: 'Request Removal', exempt: 'Seek Exemption', oppose: 'Oppose Duty',
        license: 'Seek License', grace_period: 'Request TGL', keep_deferred: 'Keep Deferred', support_control: 'Strict Control', amend: 'Amend Text',
      },
    },
    adjustmentLabels: {
      zh: {
        approve_exemption: '批复个案豁免/许可', reject_exemption: '驳回豁免申请', escalate: '启动加码升级',
        negotiate_withdraw: '开启谈判缓和', trigger_re_evaluation: '触发重新评估',
      },
      en: {
        approve_exemption: 'Approve License / Exclusion', reject_exemption: 'Deny Exemption', escalate: 'Escalate Controls',
        negotiate_withdraw: 'Negotiate Relief', trigger_re_evaluation: 'Trigger Re-Eval',
      },
    },
    stagesPlain: {
      zh: [
        { id: '01_initiate', label: '发起立案' },
        { id: '02_evaluate', label: '评估与权衡' },
        { id: '03_decide', label: '最终拍板' },
        { id: '04_adjust', label: '后续调整' },
      ],
      en: [
        { id: '01_initiate', label: 'Initiate' },
        { id: '02_evaluate', label: 'Evaluate' },
        { id: '03_decide', label: 'Decide' },
        { id: '04_adjust', label: 'Adjust' },
      ],
    },
  };

  function getLang() { return currentLang; }
  function isEn() { return currentLang === 'en'; }
  function t(key) {
    const dict = currentLang === 'en' ? EN_DICT : ZH_DICT;
    return dict[key] ?? ZH_DICT[key] ?? key;
  }
  function map(group, key, fallback) {
    const table = MAPS[group]?.[currentLang] || {};
    return table[key] ?? fallback ?? key;
  }
  function stages() {
    return MAPS.stagesPlain[currentLang];
  }

  function applyStatic() {
    document.documentElement.lang = currentLang === 'en' ? 'en' : 'zh-CN';
    if (document.querySelector('.home-hero')) {
      document.title = t('pageTitleHome');
    } else if (document.querySelector('.warroom-shell')) {
      document.title = t('pageTitleStage');
    }
    document.querySelectorAll('[data-i18n]').forEach(el => {
      const k = el.dataset.i18n;
      if (k) el.textContent = t(k);
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
      const k = el.dataset.i18nPlaceholder;
      if (k) el.setAttribute('placeholder', t(k));
    });
    const toggleBtn = document.getElementById('lang-toggle-btn');
    if (toggleBtn) toggleBtn.textContent = currentLang === 'en' ? 'ZH' : 'EN';
  }

  const listeners = [];
  function setLang(nextLang) {
    if (nextLang !== 'en' && nextLang !== 'zh') return;
    currentLang = nextLang;
    try { localStorage.setItem(STORAGE_KEY, nextLang); } catch (_) {}
    applyStatic();
    listeners.forEach(fn => { try { fn(nextLang); } catch (_) {} });
  }
  function toggleLang() { setLang(currentLang === 'en' ? 'zh' : 'en'); }
  function onChange(fn) { listeners.push(fn); }

  window.SanctionI18n = {
    getLang, isEn, t, map, stages, applyStatic, setLang, toggleLang, onChange,
  };
})();
