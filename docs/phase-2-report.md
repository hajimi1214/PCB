# PCB 第二阶段交付报告

日期：2026-11-23

## 交付范围

本阶段建立了版本化、EDA-independent 的 PCB-IR schema 1.0.0、JLCEDA `.epro2` 与 Pro JSON netlist adapters、可追溯的 SCH/PCB 实体关系、规则 pack/evaluator、只读 CLI/MCP 入口和真实工程一致性报告。未执行 EDA 写入，未操作板几何，未实现布局或布线算法。

核心定义见[PCB-IR 与规则体系](pcb-ir.md)。实现文件为 `tools/pcb_ir.py`、`tools/pcb_ir_adapters.py`、`tools/pcb_rules.py`、`tools/pcb_ir_cli.py`。

## 与第一阶段决策的衔接

本阶段将[核心架构决策](architecture-decision.md)落到数据契约和适配器边界：核心对象与来源证据采用 EDA-independent 表达，JLCEDA 格式解释留在 adapter，硬约束/条件约束/优化目标分别表示，未知语义继续保留并可审计。该实现没有引入布局或布线求解器，也没有改变阶段一设定的原生 EDA 执行、独立验证和真实工程验收职责。

## 可验证成果

- **统一模型**：覆盖工程、document、Board、Schematic/page、device/symbol/part/pin、footprint/pad、component/reference、physical pad、net、layer、几何对象、native rule、验证关系与来源 EvidenceRef。
- **来源追溯**：实体记录可引用输入文件 SHA-256、archive member、行号、document UUID、record ID/type 和 ticket。
- **单位与几何**：SCH/footprint 使用 10 mil 源单位、PCB 几何使用 mil 源单位，规范坐标转成 mm `Quantity`；走线、弧、过孔已提供规范字段。原生 payload 保留以供回读和后续 adapter 解释。
- **保真度**：对真实 Pro `.epro2`，有效 native record 23,857 条、IR 保留计数完全匹配，compact index 的 reference-only 记录数为 0。12,495 条语义尚未归一化的 native records 仍在 parsed source sidecar 内，sidecar SHA-256 随 artifact 一并校验，semantic coverage 明确为 unknown。
- **电气关联**：SCH parts/pins 和 PCB physical PAD_NET 分开保存。reference/pin number 仅产生候选 pin-to-pad bindings，重复物理 pad 不合并。`.epro2` SCH topology 从线段/端口/对象位置派生并标成 candidate。
- **原生 netlist 比较**：JLCEDA JSON adapter 对 source PCB PAD_NET 和保存的 native PCB netlist 执行 `(reference, pad number, net)` multiset compare。真实核心 PCB 为 512/512 exact match，missing=0、extra=0。该结果验证 PCB 声明，不验证 schematic 或铜几何。
- **规则体系**：硬约束、条件约束和优化目标采用不同模型，Board 可挂接约束引用，ProjectIR 可记录验证结果。未解释的 136 条 JLC 原生规则保留为 unknown constraint references。适用性可为 pass/fail/unknown/not-applicable，测量目标为 measured；带量纲比较要求事实携带单位，支持有精度的 mil/mm 转换。
- **转换与保存**：PCB-IR JSON envelope 保存 schema 版本、IR canonical SHA-256、parsed native sidecar SHA-256 和完整模型。`validate-ir` 可重载并核实两类 hash、类型、跨实体引用和 record-preservation audit。
- **接口**：MCP 新增 `pcb_ir_inspect`、`pcb_ir_compare_native_netlist`、`pcb_ir_compare_schematic_netlist`、`pcb_rules_validate`。SCH 网表只读导出会保存带哈希的捕获回执，比较器验证 project/Board/SCH 页/文件身份。MCP catalog 与 `.mcp.json` 共 34 个 PCB 工具，四个 IR/规则入口均为只读。
- **验证**：合成 fixture 覆盖 SCH 连接、Board/SCH 关联、重复 pad、native netlist 差异、单位、opaque payload preservation、artifact round-trip、条件规则和 MCP 安全路径。真实工程 artifact、inspection summary 和 netlist comparison 仅保存在 Git 忽略的 `local/pcb-ir/`。

## 真实工程结果

仓库现有一份 JLCEDA Pro 4.1.100 `.epro2` 工程，内含两张 Board、多页 SCH、PCB 和 embedded symbol/device/footprint library。只读 conversion audit 确认每条有效 source record 都被保存。两个 Board 均按 Board UUID 关联到对应 schematic。

核心板的 PCB-to-native-netlist comparison 为 pass。SCH-to-PCB 几何候选返回 partial：候选识别到 477 个 reference/pin keys，476 个可比较，包含 31 个未解析 pins、6 个 schematic-only keys、1 个 PCB-only key、1 个 ambiguous key 和 1,335 个候选网络分区冲突。这些候选差异表明几何推导仍不完整，但不能判定为设计错误；目标工程原生声明对照结果见下文。

阶段验收时在新建的 Pro 4.1.100 headless session 中打开了与本地归档身份对应的既有工程，并只读导出 Board 关联 SCH 页和 PCB 原生网表。两项捕获回执均绑定工程/文档身份、固定 action 脚本哈希、源文档哈希、版本与网表 SHA-256。SCH 原生 pin/net 与归档 PCB PAD_NET 为 512/512 exact match，PCB 原生网表与 archive PAD_NET 也为 512/512 exact match，missing=0、extra=0。两条 pass 记录保存在 Git 忽略目录的最终 PCB-IR artifact 中，均校验到同一源归档哈希。几何候选比较仍为 partial，没有被原生网表结果覆盖。

真实工程 native rule payload 中有 136 条 RULE/RULE_SELECTOR/RULE_TEMPLATE 记录仍未解析成 vendor-neutral predicates。这些结构在 IR 中原文保存，并以 unknown constraint references 表达，semantic coverage 为 unknown。四层 MCU rule pack 是带来源的可执行示范，示范 facts 不是实际板厂订单数据。

## 阶段验收判定

| 验收项 | 判定 | 证据与边界 |
|---|---|---|
| PCB-IR 结构、序列化与来源完整性 | 通过 | 最终 artifact 独立重载通过；schema 1.0.0，23,857 条记录保留，reference-only 为 0，2 个 Board 与 2 个 schematic 关系可加载，完整性错误为 0。12,495 条记录仍为 opaque，因此这是记录保留通过，不是所有语义已理解。 |
| PCB 声明与嘉立创原生 PCB 网表一致性 | 通过 | 真实工程 pad-net 多重集 512/512 匹配，missing=0、extra=0。此项不证明原理图等价或铜几何连通。 |
| 原理图引脚/网络与 PCB 焊盘/网络关联 | 通过 | 真实 JLCEDA SCH 原生 JSON 与 archive PCB PAD_NET 经身份绑定比较为 512/512 exact match，missing=0、extra=0。几何推导图仍为 `partial`，含 31 个 unresolved pins、6 个 schematic-only keys、1 个 PCB-only key、1 个 ambiguous key 和 1,335 个候选网络分区冲突；这些诊断保留为几何 adapter 限制，不覆盖原生 oracle 结果。 |
| 工程规则的适用性、来源与验证 | 通过（体系） | hard/conditional/objective 分类、来源绑定、单位换算、适用条件与 unknown 行为通过回归。真实工程的 136 条 native rule/selector/template 原文与来源证据均保留并标为 unknown，因此没有宣称它们已转为通用 predicate，也不允许规则依赖决策把 unknown 当通过。 |
| EDA adapter 语义边界与无静默丢失 | 通过（首个后端范围） | JLCEDA `.epro2` 全量记录保留、opaque sidecar 哈希、native SCH/PCB 比较和适配器协议均通过。KiCad 等第二格式 adapter 与跨 EDA round-trip 不属于本阶段已验证范围，仍需后续单独验证。 |
| 第二阶段总体成功标准 | 通过（模型与网表声明层） | 真实工程的 23,857 条有效记录保留且可追溯，SCH 原生网表和 PCB PAD_NET 对照通过，hard/conditional/objective 规则体系可用，未知语义显式阻断。几何布通、DRC、DFM、CAM、SI/PI 与功能验收不属于本次通过结论。第三阶段未在本任务中启动。 |

本次验收通过新建的隔离 headless session 读取并打开目标工程及精确关联 SCH/PCB 文档，未写入 EDA 源工程、真实规则或 PCB 几何。操作结束后关闭的仅为本次创建的 headless session。候选几何网络分区差异没有被修正或改写为假定真值。

## 测试结果

本阶段交付所用的验证命令和结果如下：

```text
python -m unittest tests.test_pcb_ir tests.test_pcb_rules tests.test_pcb_ir_mcp -v
python tools/pcb_ir_cli.py inspect <local-input.epro2> --board-uuid <board-uuid>
python tools/pcb_ir_cli.py compare-native <local-input.epro2> <board-uuid> local/eda-snapshots/<sha256>.netlist
python tools/pcb_ir_cli.py validate-ir local/pcb-ir/<artifact>.ir.json
python tools/pcb_ir_cli.py validate-rules templates/rules/four-layer-mcu.example.json templates/rules/four-layer-mcu.example.facts.json
python tools/pcb.py verify-sources --require-snapshots
python tools/check_repo.py
python -m unittest discover -s tests -v
node --test --test-concurrency=1 tests/test_eda_actions.js tests/test_drawing_actions.js
```

本次接受版 IR 和两个 identity-bound netlist comparison 报告位于 Git 忽略的 `local/pcb-ir/`。接受版 artifact 独立重载通过，23,857 条记录保留、3 条 `VerificationResult`、结构错误为 0。SCH-native 与 PCB-native 两项均为 512/512 matched，missing=0、extra=0。PCB-IR 专项 Python 测试 17 项通过；完整 Python unittest 132 项通过、1 项因运行环境不支持符号链接而跳过；EDA action Node 测试 77 项通过。来源检查为 120/120 snapshots hash verified、0 errors；仓库索引/链接检查 0 errors。上述结果不替代铜几何连通、EDA DRC、CAM 或样板功能验收。

## 技术局限

1. **SCH netlist**：几何 adapter 仍由 SCH_PAGE `WIRE`/`LINE`、组件变换、symbol PIN 和已识别 net labels 推导。junction、sheet hierarchy、bus/label 作用域和所有 Pro 版本变体还未完整验证，所以几何图状态保持 candidate/partial/unknown。目标工程的电气声明另由真实 native schematic netlist 独立比较通过。
2. **pin/pad mapping**：当前依据 component reference + symbol pin number 和 footprint pad number 生成候选。一对多可以保留，但 datasheet/device-specific `PinMapping` 尚未可靠抽取，不能把相同编号当作封装语义真值。
3. **制造规则**：native RULE/selector 模型有保留，语义只有已人工建模的规则包能评估。缺少规则映射、实际栈叠、铜厚、订单和 validator 时结果必须 unknown。
4. **几何**：线、弧、过孔归一化到 mm；多边形命令、复杂铺铜 fill、区域曲线、component/footprint 完整几何仍以原生 payload 为主，部分语义 unknown。没有铜间距或铜连通引擎。
5. **跨 EDA**：本阶段只实现 `.epro2` 和 JLCEDA Pro JSON netlist adapters。KiCad/Eagle 和 JLCEDA 的映射、稳定 ID、单位、变换及往返保真还没有适配器或实验。
6. **制造与电气**：PCB-IR 不是 DRC/ERC、SI/PI、热/EMI 或 CAM checker，也没有证明当前板可制造/功能正常。

## 第三阶段启动状态

阶段二验收已通过，第三阶段没有在本任务中启动。IR artifact 将 native SCH 和 PCB 网表 pass 与几何候选图的 partial 分开保存；136 条 native rule 语义继续显式 unknown。未来设计引擎必须使用经过验证的 declaration comparison，并将依赖未知几何/规则语义的决策保持阻断，不能把未知状态合并为 pass。

后续扩展时仍需完成以下验证：

- 扩大 JLCEDA schematic native netlist oracle 对坐标/旋转/镜像、pin endpoint、net-port、junction 和 sheet scope 的覆盖，使几何推导图也可独立复核；本目标工程的原生声明比较已经通过。
- 用目标器件手册或 EDA mapping API 验证 pin-to-pad mapping，不以同号假设覆盖所有器件，并保留多焊盘及 NC/机械属性。
- 针对主力 JLCEDA 版本解析必要 native rules、stackup 条件、PCB polygon/zone/keepout，并对未知字段设置适当的行为阻断。
- 用至少一份可信的 KiCad 格式 reference fixture 验证第二个 adapter，并做字段/几何/连接多重集转换差分测试。
- 建立不可泄漏到训练/调参的 benchmark split；记录 EDA/rule/stackup 版本、DRC coverage、routability、短路、成本和人工修复量。
- 产品级自动设计能力仍需完成原生成功路由与制造闭环、独立 CAM 和样板功能验证。这些证据不能由本阶段的 IR 测试替代。
