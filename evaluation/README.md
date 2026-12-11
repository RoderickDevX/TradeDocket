# 真实历史结果对照数据库（抽屉 6 留出历史库）

整理日期：2026年12月5日  
覆盖规模：全部 **24 个内置案例（2009年至今，100% 覆盖，含 2 套匿名化对照案例原型映射）**，共 **24 份独立历史对照 JSON**、**68 条标的物真实历史结果**。

> **物理隔离与解锁规范（抽屉 6）**：  
> 本目录下所有 `*.json` 文件均属于**抽屉 6（`06_held_out_history`）**，运行态智能体与提示词严禁读取；仅当同源分叉的两场对照推演全部完成并锁定后，才由 `cabinet.load_held_out_history_for_human()` 解锁供人类研究者对比分析。

## 统一数据规范（已纳入自动化测试强校验）
- 顶层必填字段：`category`（固定为 `historical_comparison`）、`purpose`、`source`、`official_url`、`products`、`boundary`。
- 标的物字典键集合必须与对应案例包 `products[*].hts` 逐项完全一致；每条标的物必须包含非空 `result`（真实历史结局）与 `source_locator`（权威出处定位）。

## 一、行政关税类（`tariff_301`）（共 11 份）

| 案例编号（`case_id`） | 案例名称 | 模式 | 截点 | 标的数 | 历史对照文件 | 权威来源摘要 |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| `section301_2018_v2` | 2018年美国对华301关税审查 | 教学演示 | `2018-04-06` | 3 | `301_2018_historical_results.json` | S02 2018年6月15日USTR新闻稿；S03 2018年6月20日正式公告附件A、B |
| `section301_2018_strict_cutoff` | 2018年美国对华301关税审查（严格历史截点版·含5项税目） | 严格截点 | `2018-04-06` | 5 | `301_2018_strict_cutoff_historical_results.json` | S02 2018年6月15日USTR新闻稿；S03 2018年6月20日联邦公报正式公告（83 … |
| `tariff_anonymized_eval` | 西洲联邦对东海共和国第72条关税审查（匿名化对照案例） | 严格截点·匿名 | `2023-10-12` | 5 | `tariff_anonymized_historical_results.json` | 对应真实原型 S02 2018年6月15日USTR新闻稿与 S03 2018年6月20日联邦公报… |
| `section301_2024_ev_battery` | 2024年美国对华301关税四年期复审（电动车/电池/岸桥/医疗） | 教学演示 | `2024-05-22` | 4 | `section301_2024_ev_battery_historical_results.json` | USTR 2024年9月13日301四年期复审最终修改公告（Federal Register V… |
| `section301_france_dst_2019` | 2019年美国对法国数字服务税（DST）301关税调查 | 教学演示 | `2019-12-02` | 3 | `section301_france_dst_2019_historical_results.json` | USTR 2020年7月10日法国DST最终公告（调降税率至25%、移除香槟并推迟180天；20… |
| `section301_eu_airbus_2019` | 2019年美欧空客补贴案301报复关税（空客-波音争端） | 教学演示 | `2019-10-02` | 3 | `section301_eu_airbus_2019_historical_results.json` | USTR 2019年10月2日空客案最终清单公告（2019年10月18日生效；2021年6月美欧… |
| `gsp_revocation_india_2019` | 2019年美国取消印度普惠制（GSP）待遇与关税交锋 | 教学演示 | `2019-03-04` | 3 | `gsp_revocation_india_2019_historical_results.json` | 白宫 2019年5月31日第9902号总统公告（2019年6月5日正式取消印度GSP待遇；印度于… |
| `section232_autos_2019` | 2019年美国232条款进口汽车及零部件国安调查 | 教学演示 | `2019-02-17` | 2 | `section232_autos_2019_historical_results.json` | 白宫 2019年5月17日第9888号总统公告（推迟180天并授权USTR与欧日谈判，到期后未征… |
| `section232_steel_aluminum_2018` | 2018年美国232条款钢铝国家安全关税 | 教学演示 | `2018-02-16` | 3 | `section232_steel_aluminum_2018_historical_results.json` | 白宫 2018年3月8日第9704号（铝）与第9705号（钢铁）总统公告及商务部排除程序细则 |
| `section201_solar_washers_2018` | 2018年美国201条款光伏电池与大型洗衣机保障措施 | 教学演示 | `2017-10-31` | 3 | `section201_solar_washers_2018_historical_results.json` | 白宫 2018年1月22日第9693号（光伏）与第9694号（大型洗衣机）总统公告 |
| `section421_china_tires_2009` | 2009年美国421条款对华轮胎特保关税案 | 教学演示 | `2009-07-09` | 1 | `section421_china_tires_2009_historical_results.json` | 白宫 2009年9月11日第8414号总统公告（较USITC建议55%下调为35%/30%/25… |

## 二、出口管制 / 实体清单类（`entity_list`）（共 8 份）

| 案例编号（`case_id`） | 案例名称 | 模式 | 截点 | 标的数 | 历史对照文件 | 权威来源摘要 |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| `entity_list_huawei_2019_strict_cutoff` | 2019年美国将华为列入实体清单（严格历史截点完整版） | 严格截点 | `2019-05-15` | 4 | `entity_list_huawei_2019_historical_results.json` | 美国商务部BIS最终规则 84 FR 22961（2019-05-16生效/05-21刊登）、8… |
| `entity_list_anonymized_eval` | 西洲联邦将星耀通信列入出口管制实体清单（匿名化对照案例） | 严格截点·匿名 | `2024-02-18` | 4 | `entity_list_anonymized_historical_results.json` | 对应真实原型 BIS 最终规则 84 FR 22961、84 FR 23468、84 FR 43… |
| `semiconductor_export_control_2022` | 2022年美国对华先进计算芯片与半导体设备出口管制（10·7新规） | 教学演示 | `2022-09-30` | 3 | `semiconductor_export_control_2022_historical_results.json` | 美国商务部BIS 2022年10月7日先进计算与半导体制造物项临时最终规则（FR Doc. 20… |
| `russia_export_control_2022` | 2022年俄乌冲突后美欧对俄技术出口管制与实体清单 | 教学演示 | `2022-02-23` | 3 | `russia_export_control_2022_historical_results.json` | 美国商务部BIS 2022年2月24日对俄EAR全面出口管制规则（FR Doc. 2022-04… |
| `smic_entity_list_2020` | 2020年中芯国际（SMIC）列入实体清单与先进制程许可审查 | 教学演示 | `2020-12-17` | 2 | `smic_entity_list_2020_historical_results.json` | 美国商务部BIS 2020年12月18日实体清单新增公告（FR Doc. 2020-28031） |
| `huawei_fdpr_2020` | 2020年美国扩大外国直接产品规则（FDPR）切断芯片代工 | 教学演示 | `2020-05-14` | 2 | `huawei_fdpr_2020_historical_results.json` | 美国商务部BIS 2020年5月15日及8月17日华为FDPR修订规则（FR Doc. 2020… |
| `entity_list_export_control_demo` | 2019年实体清单与出口管制 | 教学演示 | `2019-05-15` | 2 | `entity_list_huawei_2019_sample_historical_results.json` | 美国商务部BIS最终规则 84 FR 22961（2019-05-16生效）、84 FR 234… |
| `zte_denial_order_2018` | 2018年中兴通讯拒绝令与出口管制危机 | 教学演示 | `2018-04-14` | 2 | `zte_denial_order_2018_historical_results.json` | 美国商务部BIS 2018年4月16日激活7年拒绝令及2018年6月7日/7月13日替代和解协议… |

## 三、国会贸易制裁法案类（`congress_bill`）（共 5 份）

| 案例编号（`case_id`） | 案例名称 | 模式 | 截点 | 标的数 | 历史对照文件 | 权威来源摘要 |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| `russia_uranium_ban_act_2024` | 2024年《禁止进口俄罗斯铀法案》（H.R. 1042） | 教学演示 | `2024-04-29` | 2 | `russia_uranium_ban_act_2024_historical_results.json` | 美国《禁止进口俄罗斯铀法案》（H.R. 1042 / Public Law 118-62，202… |
| `russia_pntr_revocation_2022` | 2022年《终止与俄罗斯和白俄罗斯正常贸易关系法案》（取消PNTR） | 教学演示 | `2022-03-11` | 3 | `russia_pntr_revocation_2022_historical_results.json` | 美国《终止与俄罗斯和白俄罗斯正常贸易关系法案》（H.R. 7108 / Public Law 1… |
| `congress_trade_bill_demo` | 国会特定供应链贸易制裁法案 | 教学演示 | `2021-06-01` | 2 | `congress_trade_bill_demo_historical_results.json` | 美国国会公法 Public Law 117-78（2021-12-23总统签署生效，2022-0… |
| `caatsa_sanctions_bill_2017` | 2017年《以制裁反击美国敌人法案》（CAATSA） | 教学演示 | `2017-06-14` | 2 | `caatsa_sanctions_bill_2017_historical_results.json` | 美国《以制裁反击美国敌人法案》（CAATSA / Public Law 115-44，2017年… |
| `magnitsky_pntr_act_2012` | 2012年《马格尼茨基法治问责与对俄永久正常贸易关系法案》 | 教学演示 | `2012-08-22` | 2 | `magnitsky_pntr_act_2012_historical_results.json` | 美国《俄罗斯与摩尔多瓦杰克逊-瓦尼克废除及谢尔盖·马格尼茨基法治问责法案》（Public Law… |
