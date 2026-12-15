# TradeDocket

> [English README](README.md) | **中文说明**

**面向制度化贸易政策仿真的开源多智能体工作台**

> 本仓库为 COLING 2027 System Demonstrations 投稿论文（*TradeDocket: An Open-Source Multi-Agent Workbench for Institutional Trade Policy Simulation*）的官方开源实现。

![TradeDocket 英文工作台](docs/ui_stage_en.jpg)

---

## 1. 定位、适用范围与已知局限

**TradeDocket** 是一个面向计算社会科学（CSS）研究者、NLP 多智能体审计开发者及贸易政策高校教学用户的开源中英双语工作台，用于研究制度化贸易政策审议流程及受控情景干预。

**核心边界说明：**
- **面向过程合规与审计的研究工作台：** 通过制度阶段/权限门控、六抽屉角色信息隔离（RBAC）、七项确定性校验（R1–R7）及 SHA-256 共享前缀分支，使多智能体政策推演过程可追踪、可复盘。
- **并非现实政策预测器：** 在 COLING 2027 的 117 次去重核心实证评估中（3 个严格截断案例 + 6 个泄漏清洗后教学案例，于 2026-12-13 通过 `https://api.deepseek.com` 调用托管别名 `deepseek-flash` 执行），完整 TradeDocket 相对无约束基线消除最终执行流程违规率（27.7% → 0.0%），并在面对已消除显式动作违规的强化 Prompt-only MAS 对照组时，进一步消除自律制越权泄露（6.7% → 0.0%）与立场漂移（6.5% → 0.0%）且 token 消耗更低（88.4k vs. 92.4k）；但在严格截断案例的历史标签匹配率上**并未超过**更低成本的单 LLM 基线（方向匹配 78.8% vs. 81.8%，全 9 案例 token 消耗约 24×）。
- **明确局限：**
  1. D6 历史标签匹配仅作为参考性一致性检验，不等同于现实政策预测效度；反事实分支没有现实历史真值。
  2. 运行时权限隔离与实体/日期匿名化能降低可界定的运行时泄漏风险，但**无法消除大模型预训练记忆**或地缘/语言偏差（独立识别探测中模型对匿名化真实案例的 6/6 次均高置信度还原出原事件）。
  3. 三类可配置制度轨道属于流程抽象而非各国宪法程序的一一等价（详见 `eval_artifacts/INSTITUTIONAL_RULE_MAPPING.md`），R2 固定立场属于可控仿真假设而非现实普遍规律（在混合利益妥协上产生 3/10 误报）。
  4. SHA-256 哈希用于验证分支间**前缀状态一致性**，**不能消除**分支后的 LLM 采样随机性（15 组严格截断配对重复中无干预自然波动为 0%–15%）。
  5. 主实验基于 2026-12-13 调用的服务商托管别名 `deepseek-flash`（原始 API 响应不含不可变快照 ID，全量日志与离线回放已归档），45 条盲评为单评价者内部诊断（无 Cohen's κ，已附空白第二评价者盲评包）。

---

## 2. 三层系统架构

1. **案例与制度层（`sanctions_demo/tools_config.py`, `cases/`）：**
   - 4 类参与阵营（利益集团 6 亚类、立法机构 3 党团、政府发起/审查/终决角色、目标国政府），在 4 个规范阶段（`01_initiate` → `02_evaluate` → `03_decide` → `04_adjust`）中调用 **15 张带权限门控的行为卡**；仅 `final_decision` 与 `post_adjustment` 具有政策状态修改权限。
   - 三套可切换制度轨道：`tariff_301`（行政关税审查）、`entity_list`（保密出口管制/实体清单，当禁用事前公开听证时**统一阻止全部 4 项 Stage-02 公开记录行为**：`submit_comment`、`hearing_response`、`review_question`、`congressional_inquiry`）、`congress_bill`（立法贸易法案）。
   - **去重案例目录：** 覆盖 **9 个发起司法辖区**（美、欧、中、日、加、印、印尼、英、墨；2009–2024）共 **32 个独立历史事件**（**85 条独立 D6 官方结果记录**），目录总计 **51 个条目**（含 15 个全英文翻译副本、2 个实体/日期偏移匿名对照、2 个早期教学版本）。
2. **推演与审计层（`sanctions_demo/cabinet.py`, `guardrails.py`, `engine.py`）：**
   - **六抽屉 RBAC 记忆柜：** D1 截断前官方事实、D2 公开记录、D3 内部游说与国会信函（对目标国不可见）、D4 外国公开/闭门信号、D5 政府内部审议与公开决定、D6 独立历史参照（不进入任何运行时提示词与 Agent 状态），并剥离 11 项敏感元数据字段。
   - **七项确定性校验（R1–R7）：** 主体归属、立场一致、输入数字白名单、截断日期/剧透检测、含否定词意识的越权检测、可见证据溯源与事实/主张区分、理由与结论一致性。首次失败附带诊断信息重试一次，二次失败安全中止并完整记录日志。
3. **干预与工作台层（`sanctions_demo/storage.py`, `web.py`, `static/`）：**
   - 基于 LangGraph + 自定义 SQLite 检查点持久化每步完整审计文件；在 `branch_after_index` 处固化 SHA-256 前缀哈希支持单变量分支；成对分支全部锁定且情境不同后，在严格 CSP 的 FastAPI 中英双语工作台中解锁 D6 供研究者对照。

---

## 3. 环境安装与零 API Key 英文回放

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 启动本地 Web 工作台（无需配置任何外部 API Key 即可查看内置回放与对比）
.venv/bin/python -m sanctions_demo web --host 127.0.0.1 --port 8765
```

- **英文主页：** `http://127.0.0.1:8765/?lang=en`
- **中文主页：** `http://127.0.0.1:8765/?lang=zh`
- **已验证零 Key 英文回放：** Section 301 英文配对（`v2run_20261208_183227_386952`）与 Huawei Entity List 英文配对（`v2run_20261208_183326_551960`）均已在无任何环境变量密钥条件下通过 `TestClient` 核验（返回 51 案例、8 份回放、HTTP 200 成对对比及 D6 解锁）。

如需开展在线实时推演，可通过界面 **Model Config**（本地 `0600` 权限保存，不入日志、不回显前端）或 `.env` 配置 DeepSeek 或兼容 OpenAI 的 HTTPS 接口：

```bash
cp .env.example .env
# 填入 DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL / DEEPSEEK_MODEL（如 deepseek-flash）
```

---

## 4. 自建案例、配对分支与 COLING 2027 实验复现

- **四步无代码建案：** 在工作台点击 **Create Case / 创建案例**（支持 **Load Sample**），依次配置制度轨道与截断日期、官方事实卡、角色阵营与立场、反事实条件，系统自动生成合规执行计划。
- **配对分支与 D6 解锁：** 在已过分支点的运行中点击 **+ Fork** 克隆冻结前缀并修改单一情境参数；成对运行均锁定后点击 **Compare & Drawer 6** 查看前缀哈希校验、逐项差异与官方历史记录。

### 离线测试与实证复现命令

```bash
# 运行 127 项离线单元测试（约 5.9 秒，无需 API Key）
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests

# 重建 51 条目去重案例清单（CASE_MANIFEST.csv）
.venv/bin/python scripts/coling2027_eval/build_case_manifest.py

# 运行 140 题双语 Guardrails 精确率/召回率定向测试（无需 API Key）
.venv/bin/python scripts/coling2027_eval/run_guardrail_eval.py

# 以下在线评估需在 .env 中配置有效 API 凭据（遵循 eval_artifacts/EVAL_PROTOCOL.md v2.0）：
.venv/bin/python scripts/coling2027_eval/run_final_v2_suite.py --skip-cross-model --workers 6  # v2 完整复现（Prompt-only MAS + 7 清洗案例 Exp A/B/C）
.venv/bin/python scripts/coling2027_eval/run_exp_ab.py          # 实验 A & B 基础脚本
.venv/bin/python scripts/coling2027_eval/run_exp_c.py           # 实验 C（15 组同前缀自然波动与干预配对）
.venv/bin/python scripts/coling2027_eval/run_exp_d.py           # 实验 D（金丝雀泄漏、识别探测、双语/匿名多轮对比）
.venv/bin/python scripts/coling2027_eval/run_retry_ablation.py  # 固定温度重试控制实验（72 次）
```

协议 v2.0、案例泄漏审查报告、官方制度规则映射表、去重案例清单、盲评记录、声明—证据映射及汇总 JSON 已内置在仓库 [`eval_artifacts/`](eval_artifacts/) 目录（`EVAL_PROTOCOL.md`、`TEACHING_LEAKAGE_AUDIT.md`、`INSTITUTIONAL_RULE_MAPPING.md`、`CASE_MANIFEST.csv`、`CLAIM_EVIDENCE_MAP.md` 与 `coling2027_final_v2/`）。

---

## 5. 许可证与伦理声明

- **许可证：** [MIT License](LICENSE)
- **伦理与使用边界：** 本项目仅限计算社会科学、NLP 多智能体审计与政策教学使用。内置材料明确区分：（1）D1 截断日前官方公开文件（教学模式中另含明确标注的背景摘要）；（2）标有 `simulated=true` 的合成智能体陈述；（3）仅存于 D6 供事后人工对照的公开历史裁定（不进入任何运行时推理）。输出不得作为法律意见、现实政策预测或合规指导。
