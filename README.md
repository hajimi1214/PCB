# PCB

**让 Codex 根据原理图，在嘉立创 EDA 专业版中设计和检查 PCB。** 首个验证目标是 **4 层 MCU 控制板**。

当前版本 **0.4.1**：资料库有130条来源登记，MCP catalog 与项目配置一致，另有项目隔离的 Windows-MCP。插件能读取 JLCEDA 原生网表和全部 ratline，并提供有限绘板、原生自动布线、PCB-IR 检查、有条件规则验证和哈希绑定的自主布局运行入口。2026-11-23 在既有四层测试副本上真实生成 Gerber、BOM 和贴片坐标文件，fresh DRC 为零违规，ratline 为零，声明 PAD_NET 比较为512/512匹配，输出通过本地结构检查。测试副本的 Board、孤立 PCB/SCH 文件已清理。独立 CAM、插件生成 PCB、原生工程重开、板厂 DFM 与功能仍未验收，因此当前仍无已验收、可下单的4层MCU成品。

**G0 原理图到 PCB 执行闭环已通过。** 2026-11-26/27 已在 JLCEDA Pro 4.1.100 中将 `.epro2` 经官方 ImportDocument 导入隔离账户工程，并从精确关联原理图导入14个真实器件。SCH-native、PCB-native及实时Pad比较为14/14器件、84个Pin声明、96个物理Pad、19个非空网络、8个显式NC，缺失、额外、网络映射及封装绑定异常均为零。重复编号物理Pad按primitive ID逐个保留。原生工程从独立的新GUI会话重新打开，比较通过且 `save()` 返回成功。8组Device/Footprint精确UUID均解析成功。Device库内部跨表源未通过Pro接口读回，当前PCB实例的Pin/物理Pad/Net对应已基于实际网表和每个物理Pad逐项核验。G0不包含独立DRC、铜几何连通或制造验收。详见 [G0实际执行验收记录](docs/g0-report.md)。

**当前阶段为 G1 自主布局引擎。** 已实现EDA无关布局模型、拓扑功能角色推断、多候选优化、多目标评分、KiCad SCH/PCB声明映射检查、规范化输入构建、JSON CLI和JLCEDA写入批次预检适配。开源挑战原理图到源PCB物理焊盘声明映射通过。探索候选在已建模几何约束下经独立复核无违规，但仍因未验证硬约束标记为不可行。Pro转换后的SCH相比源KiCad SCH有243对网络分区差异、103个网络名称差异，Device库解析34组中0组成功；固定导入动作的`importChanges`返回false，目标读回0器件/0 Pad，没有写入布局几何。临时测试克隆已清理，原PCB/SCH仍在。G1尚无真实EDA布局/DRC/独立重开验收。详见 [G1 布局引擎进展](docs/g1-placement-engine.md)。

2026-11-22 完成 RP2040 Minimal、Adafruit Feather STM32F405 和 HackRF One 三份开源案例的外观指标提取与独立布局任务书。真实 EDA 试验只将 RP2040 空白目标板推进到程序化圆角板框，两个目标都因未导入原理图器件而有 1 条 Netlist Error；Feather 与 HackRF 的工程导入未获 EDA 确认。尚无一块完整 PCB 通过布线、DRC 和制造验收。逐板任务与失败证据保存在测试环境的 local/board-challenges/analysis/test-run-2026-11-22.json。

已有用户`.epro2`归档用于离线结构学习，原文件保留。实际绘板工具需要EDA保存的本地`.eprj2`或完整`.eprj3`工程；插件会复制工程并只在副本操作。资料库是持久可检索的参考，未进行模型权重训练。

## 从这里开始

- [知识索引](wiki/index.md)：专业版工作流、连接映射、多层叠层/回流、供电/去耦、布线与制造验证。
- [EDA 接口研究](research/eda/findings.md)：官方原生 CLI/MCP、网关备用方案、版本/单位差异和 API 边界。
- [多层板与制造研究](research/rules/findings.md)：JLCPCB、TI、ADI 一手资料及条件化设计规则。
- [开源硬件与工具案例](research/cases/findings.md)：实际读取 PCB/原理图，比较适用范围和许可。
- [第一阶段研究报告](docs/phase-1-research-report.md) · [核心架构决策](docs/architecture-decision.md)：研究结论、插件能力边界、未完成验证与后续门槛。
- [PCB-IR 与规则体系](docs/pcb-ir.md)：模型字段、转换审计、网络关联状态、规则分类和实际工程验证。
- [设计案例指南](docs/field-guide.md) · [接入架构](docs/architecture.md) · [实现路线](docs/roadmap.md) · [首板输入表](templates/board-intake.md)。

## Codex 技能

项目根目录就是插件包，主要文件是 [.codex-plugin/plugin.json](.codex-plugin/plugin.json)、[本地 MCP 声明](.mcp.json) 和 [插件目录清单](.agents/plugins/marketplace.json)。Codex 技能入口为 [.agents/skills/pcb/SKILL.md](.agents/skills/pcb/SKILL.md)。

首次使用需在 Codex 中信任此项目，并重新启动 Codex 或开始新会话，使桌面客户端读取项目插件。PCB分析需要本机 `python`，Windows-MCP界面控制需本机Windows与项目隔离的Python 3.14环境，真实EDA读写需已运行的嘉立创EDA专业版。当前会话工具清单不会热加载。STDIO MCP启动本机进程，只对你信任的本地项目启用。项目配置没有修改用户全局设置。

在本项目中可提出例如：

> 使用 PCB 技能，依据资料库检查这份原理图做四层 MCU 板需要哪些约束，列出证据和缺项。

知识与归档工具：`pcb_search`、`pcb_sources`、`pcb_case_search`、`pcb_inspect_local_project`、`pcb_query_board`。运行时观察：`pcb_eda_status`、`pcb_eda_sessions`、`pcb_eda_inspect`、`pcb_eda_open_pcb`、`pcb_eda_connectivity`、`pcb_eda_ratlines`、`pcb_eda_drc`。有限编辑使用 `pcb_eda_copy` → `pcb_draw_preview` → `pcb_draw_apply` → `pcb_draw_export`。登记的4层非源板副本可用 `pcb_draw_export_manufacturing` 在新鲜DRC和零飞线通过后导出并校验Gerber/钻孔、BOM与贴片坐标。原生自动布线使用 `pcb_route_preview` → `pcb_route_start` → `pcb_route_status`，必要时 `pcb_route_cancel`，完成后 `pcb_route_export`。GUI 测试板副本由 `pcb_eda_test_copy` 创建，再用 `pcb_eda_test_copy_cleanup` 删除并核验。

有限编辑计划使用mil单位、目标PCB和有来源的几何约束，每批最多20项。原生布线计划选定已有网络与启用SIGNAL层，并保留已有走线。作业必须轮询终态并读取剩余飞线。主控板实时全板ratline计数为0，且在线/离线网表的156器件、512 pad/net映射、104已分配网络完全一致，嘉立创EDA原生连通引擎确认当前全板布线完成。板级DRC缓存为`notChecked`，短路/间距和制造规则尚未验证。

## 离线查询与检查

辅助工具只依赖 Python 3.10+ 标准库：

```text
python tools/pcb.py search "四层 回流"
python tools/pcb.py search "CLI MCP 单位"
python tools/pcb.py sources rules-jlc-impedance
python tools/pcb.py verify-sources
python tools/epro2.py "项目.epro2" --summary
python tools/pcb_ir_cli.py inspect "项目.epro2" --board-uuid "<BOARD UUID>"
python tools/pcb_ir_cli.py validate-ir local/pcb-ir/<artifact>.ir.json
python tools/pcb_ir_cli.py compare-native "项目.epro2" "<BOARD UUID>" local/eda-snapshots/<sha256>.netlist
python tools/pcb_ir_cli.py validate-rules templates/rules/four-layer-mcu.example.json templates/rules/four-layer-mcu.example.facts.json
python tools/check_repo.py
python -m unittest discover -s tests -v
node --test --test-concurrency=1 tests/test_eda_actions.js tests/test_drawing_actions.js
```

`pcb_ir_cli.py inspect` 从 `.epro2` 创建 vendor-neutral PCB-IR；PCB 原生网表对照可使用 MCP `pcb_ir_compare_native_netlist` 或 CLI `compare-native`。SCH 原生网表对照先从精确关联的 SCH 页用 `pcb_eda_connectivity` 导出，再用 `pcb_ir_compare_schematic_netlist` 验证捕获回执和逐实例声明。规则 validation 只有在 facts 明确带源单位和适用条件时才会 pass。IR artifact 与具体工程模型写在 Git 忽略的 `local/pcb-ir/`。网表声明比较不验证铜几何、DRC 或制造正确性。

已保存本地原文时，使用 `python tools/pcb.py verify-sources --require-snapshots` 做严格哈希检查。全文快照和提取文本默认不提交 Git；新克隆的普通检查会明确报告快照缺失，仅验证来源清单结构，不会把缺失原文标成“已验证”。这些检查也不等于 PCB 的 ERC/DRC、仿真或实测。Codex 已信任且加载插件后，也可以直接调用 MCP 工具；EDA观察、有限绘板和DRC各自报告证据与限制，不能互相替代。

## 资料结构

```text
.agents/skills/pcb/   项目内技能入口
.agents/plugins/     项目级本地插件目录清单
.codex-plugin/       Codex 插件清单
.mcp.json            本地知识、EDA观察与副本绘板MCP配置
research/eda/        嘉立创官方 CLI、API、工作流和证据清单
research/rules/      板厂、TI、ADI 规则和证据清单
research/cases/      真实硬件与工具案例、许可和证据清单
wiki/               来源页、综合知识、索引、日志与检查报告
docs/               产品范围、架构、阶段验收
templates/          第一块板子的输入清单
tools/              离线解析、MCP、固定EDA动作与有限绘板
raw/                用户提供的原始资料（只读保留）
local/              不提交的私人工程及私有案例指导
```

各主题 `sources.json` 记录来源 URL、读取时间、哈希、权威性、具体主张和限制。快照在各主题 `snapshots/` 中本地保存。公开发布仅包含来源元数据、短证据和原创总结；第三方权利见 [THIRD_PARTY.md](THIRD_PARTY.md)。

项目在独立子目录中维护；工作纪律见 [AGENTS.md](AGENTS.md)，资料维护规则见 [CLAUDE.md](CLAUDE.md)。下一阶段用真实原理图与专业版环境验证，而不是以资料数量作为“会画板”的证据。
