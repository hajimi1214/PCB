# Index

The catalog of pages in this wiki, organized by category. Updated by `scripts/update_index.py` on every ingest.

> Read this first when answering queries — it's the navigation aid for the whole wiki.
> One entry per page. `★` marks a cluster hub — read it before drilling into cluster pages.

## Sources
- [嘉立创专业版接口与工作流](sources/eda-research.md) — CLI/MCP、API/DRC 边界及 KiCad 到本地 EPRJ3 转换候选
- [多层板与制造规则来源](sources/rules-research.md) — JLCPCB、TI、ADI 原文证据，叠层/回流/PDN/DFM 条件
- [硬件案例与工具来源](sources/cases-research.md) — 实际 MCU 原理图和 PCB、层数与焊盘、Micro-B 配合尺寸、工具与许可边界
- [算法、开源 EDA 与 AI 研究来源](sources/algorithm-research.md) — PCB 放置/路由算法、2026 AI 设计研究、KiCad 与 Freerouting 能力边界
- [便携音乐播放器硬件候选来源](sources/music-player.md) — ESP32-S3、USB CDC、Flash/SD、充电稳压与音频器件的一手来源及未决条件

## Entities
<!-- People, organizations, products, places. Format: -->

## Concepts
- [原理图到 PCB](concepts/schematic-to-pcb.md) — 引脚/焊盘/网络映射、增量更新、封装核对与连接验证
- [多层叠层与回流](concepts/stackup-and-return.md) — 四层候选、连续参考面、换层回流和叠层边界
- [MCU 与电源布局](concepts/power-and-placement.md) — 去耦完整回路、供电载流、敏感器件、封装与热
- [阻抗与接口布线](concepts/routing-and-interfaces.md) — 网络类别、阻抗输入、时序预算、串扰与路由器边界
- [验证与制造](concepts/verification.md) — ERC/DRC/网络/DFM/实测分别取证，完整结果与制造交付
- [单位与几何契约](concepts/units-and-geometry.md) — SCH/PCB 单位、坐标/角度、层、同号多焊盘与器件面
- [USB 与 ESD 条件化规则](concepts/usb-and-esd.md) — 角色/PHY、供电去耦、保护位置、掉电输入和电气合规分别取证
- [有限PCB写入与案例迁移](concepts/bounded-drawing.md) — 源码基线、小批量几何编辑、原生路由作业、结果核对、恢复和工程规则迁移

## Notes
- [第一块四层 MCU 验证板](notes/first-board-plan.md) — 输入、能力探测、有限写入、真实验收与故障用例
- [从工程积累可执行知识](notes/learning-workflow.md) — 来源模型、私有案例、通用方法和MCP查询顺序；结构事实与验证证据分开
- [EDA 运行时接入与证据边界](notes/eda-runtime.md) — 固定 action、Windows 捕获、在线导入限制与真实验证范围
- [便携音乐播放器候选架构](../docs/music-player-architecture.md) — 按用户要求的功能块规划候选方案；产品规格和器件选择尚未冻结

## Reports
- [第一阶段技术研究报告](../docs/phase-1-research-report.md) — 插件事实能力、学术结果边界、推荐方向、未验证问题及阶段二门槛
- [PCB 核心架构决策](../docs/architecture-decision.md) — 语义约束、确定性几何、EDA 原生实现与独立 verifier 的职责
- [PCB-IR 与规则体系](../docs/pcb-ir.md) — IR schema、JLC adapters、电气关联状态、规则分类、真实工程验证与限制
- [第二阶段交付报告](../docs/phase-2-report.md) — 可验证成果、真实数据与测试结果、技术局限和第三阶段启动条件
- [第三阶段真实 EDA 验证记录](../docs/phase-3-report.md) — 真实制造导出、结构检查、网表/DRC/ratline 证据和未通过项
- [第四阶段执行报告](../docs/phase-4-report.md) — 开源参考学习成果、真实 EDA 导入尝试、隔离缺口、评测合同和第五阶段门槛
- [第五阶段执行报告](../docs/phase-5-report.md) — 固定动作修正、原生原理图导入失败、真实对象读回、无优化分数及第六阶段门槛
- [第六阶段前置门槛审计](../docs/phase-6-report.md) — 前五阶段验收状态、可信经验样本资格、泛化评测缺口和启动条件
- [G1 自主布局引擎进展](../docs/g1-placement-engine.md) — EDA 无关布局模型、候选优化、几何输入提取、正确性门槛与未完成的真实挑战验收
