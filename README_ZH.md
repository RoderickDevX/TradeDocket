# TradeWarSim · 贸易制裁多智能体推演与政策评估沙盘

> [English README](README.md) | **中文说明**

![TradeWarSim 英文工作台](docs/ui_stage_en.jpg)

> COLING 2027 System Demonstrations 投稿配套开源实现（MIT License）。

## 核心特性

- **可切换法定程序引擎**：一套配置驱动的 LangGraph + SQLite 状态机，解耦底层四大阵营 × 15 张权限受控技能卡，支持无缝切换 **3 条法定程序轨道**，覆盖 **9 个发起司法辖区**（美国、欧盟、中国、日本、加拿大、印度、印度尼西亚、英国、墨西哥）：
  1. **行政关税轨道（`tariff_301`）**：公开立案、两阶段公众听证评议、跨部门审查建议与最终裁决（含美国 301/232/201/421/GSP、欧盟电动车反补贴与对美再平衡、中国对澳双反、加拿大第 53 条、印度光伏保障、英国脱欧后钢铁保障、墨西哥非自贸工业关税）。
  2. **出口管制 / 实体清单轨道（`entity_list`）**：涉密内部立项与审查（禁用事前公开听证）、即刻落地与事后临时许可/豁免博弈（含美国 BIS/ERC 华为/中芯/10·7 新规、日本 METI 对韩半导体材料、中国镓锗石墨管制、印尼原镍矿禁令）。
  3. **立法制裁法案轨道（`congress_bill`）**：议会提案、委员会修订审议、法案表决签署与行政豁免执行（含美国 H.R. 1042 俄铀禁令/CAATSA/PNTR、欧盟《反胁迫工具法案》ACI、欧盟《碳边境调节机制法案》CBAM）。
- **6 抽屉 RBAC 信息隔离与防作弊机制**：严格区分官方事实（D1）、公开听证（D2）、定向游说与议员施压（D3，对目标国政府不可见）、外方信号（D4，闭门双边磋商对外部不可见）、政府内部审查（D5），并将真实历史结果物理隔离在 **抽屉 6（D6）**；支持严格时间截点模式（`strict_cutoff_eval`）与去敏防背题匿名对照版。
- **7 条确定性防胡话红线与自修复机制**：自动校验国别参数化受损主语归属（R1）、角色立场自洽（R2）、基于可见输入的数字白名单（R3）、未来日期与结局防剧透（R4）、非拍板角色防越权宣布（R5）、证据编号权限与事实主张区分（R6）、理由与结论自洽（R7），并配合错误信息回灌自修复重试。
- **SHA-256 同源反事实分叉与抽屉 6 解锁**：在指定分叉点固化前缀快照与哈希指纹，单变量派生对照分支；仅在两条不同条件的同源分支全部完成并锁定后，才向人类研究者解锁抽屉 6 真实历史结果进行对照分析。
- **中英文双语交互工作台**：内置 **51 个精选案例（36 中文 + 15 全英文）/ 141 项留出历史真相**、交互式 SVG 关系图谱（支持焦点边标签、沉浸全屏与逐步回放）、标的物天平、4 步零代码自建案例向导及离线回放包。

## 快速启动（内置离线回放包，无需 API Key 即可预览）

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 启动本地 Web 工作台（默认端口 8765）
python -m sanctions_demo web
# 中文首页：http://127.0.0.1:8765/?lang=zh
# 英文首页：http://127.0.0.1:8765/?lang=en
```

如需运行新的在线大模型推演，可通过网页右上角「模型设置（Model Config）」或 `.env` 配置任意 DeepSeek 或 OpenAI 兼容 HTTPS 接口：

```bash
cp .env.example .env
# 填写 DEEPSEEK_API_KEY / DEEPSEEK_MODEL / DEEPSEEK_BASE_URL
# （或 OPENAI_API_KEY / OPENAI_MODEL / OPENAI_BASE_URL）
```

## 测试与离线审计

```bash
# 运行全部 115 项单元测试与回归测试（离线 Mock，约 6 秒）
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests

# 运行 51 案例库与归档记录离线审计
python scripts/eval_demo_benchmark.py --audit-existing
```

## 开源许可与伦理声明

本项目采用 **MIT License** 开源（见 [LICENSE](LICENSE)）。本系统仅用于计算社会科学、NLP 多智能体评测与政策教学研究，所有内置案例均基于截点前公开官方记录构建，所有生成内容均显式标记 `simulated=true`，不构成任何法律建议或现实政策预测。
