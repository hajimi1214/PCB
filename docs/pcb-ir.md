# PCB Intermediate Representation

状态：第二阶段验收通过，schema `1.0.0`。实现位于 `tools/pcb_ir.py`、`tools/pcb_ir_adapters.py`、`tools/pcb_rules.py`；命令行在 `tools/pcb_ir_cli.py`，PCB-IR/规则只读 MCP 入口共四个。此文档说明当前模型和证据等级，不声明所有原生设计语义已归一化。

## 模型分层

PCB-IR 把工程内容拆成以下对象：

- **ProjectIR**：源格式/编辑器版本、源 artifact SHA-256、Boards、Schematics、library symbol/device/footprint，以及转换审计。
- **NativeDocument / NativeRecord**：保留可读取的原生 document header、record type/id/ticket/body 和 archive-member/line 等 EvidenceRef。未知或尚未解释的 body 仍留在 native payload。
- **Schematic**：SCH page、component instance、symbol part/pin、10 mil 坐标框架中的 pin anchor、wire group/segment 与推导 net group。布局几何推导出的连接标 `candidate`，没有端点或标签证据的 pin 标 `unknown`。
- **Board**：PCB component、physical pad、net、layer、标准化线路/弧/过孔几何、opaque geometry sidecar、原生规则记录、constraint references、物理叠层记录和 pin-pad 候选绑定。
- **PinPadBinding**：按 reference + symbol pin number 与 PCB pad number 建立候选关系。一个逻辑号码可映射零个、一个或多个 physical pad instance，记录 `method` 和两侧 evidence。
- **ConstraintReference / VerificationResult**：IR 可挂接 hard/conditional/objective/unknown 约束和与源 artifact hash 绑定的验证结果。未解释的 JLC 原生 RULE 记录会以 `unknown` constraint reference 保留。
- **ConversionAudit / Diagnostic**：有效源记录数、保留数、语义未映射记录数、compact index 中 reference-only 记录、未支持删除和可定位诊断。完整解析 payload 以 `native_payload_sha256` 校验，语义覆盖与 source preservation 分开。

## 通用契约

1. 坐标和尺寸使用类型化 Quantity，进入 PCB-IR 几何前统一换算为 mm。SCH 原生坐标的 adapter 输入单位为 10 mil，PCB 与 footprint 坐标输入单位为 mil。源值保留在原生记录中。
2. SCH 文件角度与 PCB/API 角度分别保留源值及约定。当前 SCH anchor 变换仅覆盖已经实现并留测试的 0/90/180/270 度；unsupported transform 返回 unknown/candidate。
3. 对象 identity 使用 project/document/Board/component/physical-pad ID，不以名称或行序代替稳定 ID。网络对比以 `(reference, pin/pad number, net)` 多重集执行。
4. `observed / derived / candidate / unknown / conflict / unsupported` 与 `pass / fail / partial / unknown / not_applicable / measured` 是两个不同维度。未知值不得填零或默认 true。
5. 从 EDA 导入的数据保持 vendor-neutral 对象字段。供应商字段放在 native payload，专属格式解释留在 adapter 中，不泄漏为核心 schema 前提。
6. IR artifact 使用版本化 JSON envelope，SHA-256 覆盖 canonical IR payload；parsed native sidecar 另有独立 SHA-256。重载时校验 envelope/hash/schema 和跨引用结构，不接受静默字段丢失。

## 电气关系比较

### PCB 与原生 JLCEDA 网表

`JlcProNetlistAdapter` 解析 `.netlist` JSON 中的 `components[*].props.Designator` 和 `pinInfoMap[*].number/net`，逐物理 pin entry 生成 `PadNetFact`。比较与源 PCB 的全部 `PAD_NET` 多重集，包括 duplicate pad number。该比较验证静态归档 PCB 接线声明与所提供的原生 PCB 网表相符，不验证铜几何是否短路或实际连通。

### 原理图与 PCB

`.epro2` schematic adapter 从每页的 `WIRE`/`LINE`、库内 `PIN Number/Name/Type`、器件实例属性和已识别命名 net ports 形成候选连通图；PCB 侧使用物理 `PAD_NET`。比较器按 reference + pin number 对齐，并对每对端点的网络分区一致性作诊断。几何端点关系和 SCH 文件的旋转/镜像转换尚未对所有 Pro 格式版本作运行时 oracle 校准，因此结果最高标为 `partial`，不能作为原理图电气等价 pass。

同号多个焊盘会形成一个 pin key 对多个 physical pad candidates，不能静默去重。缺 ref/pad、重复 ref、net label alias 冲突、未解析旋转、非正交线段及未识别 pin attachment 均需保留诊断。

独立 oracle 对照走 `pcb_eda_connectivity` 的 SCH 页只读导出，再由 `pcb_ir_compare_schematic_netlist` 比较原生 schematic JSON 的 `(reference, pin number, net)` 与 archive Board 的 `(reference, physical pad number, net)` 多重集。导出捕获回执保存固定 action 脚本哈希、`kind`、project/PCB/schematic/page UUID、焦点页源哈希、EDA 版本、时间和原生网表哈希。比较器核对回执哈希、原生 JSON `projectId`、Board 关联、SCH 页归属、单位和字节数后才给出 pass/fail。它验证该 EDA 工程的引脚/焊盘网络声明，不验证 PCB 铜几何、DRC 或 pin/pad 映射跨器件泛化。几何推导比较仍作为另一项结果保留，不因 oracle 结果而改写。

## 规则体系

`PcbConstraint` 必须有 rule ID、目标类型、source URI/locator、验证器 ID/版本和适用类别：

- `hard` 不可违反，必须有可执行 predicate，不能有适用条件。
- `conditional` 必须列出适用条件。条件为 false 时为 `not_applicable`，条件字段缺失为 `unknown`，条件为 true 才评估 predicate。
- `objective` 仅记录待优化 metric 和 minimize/maximize 方向，返回 `measured`，不会伪装成通过约束。

表达式是固定 operator 白名单，无表达式求值、代码执行或网络查询。长度/电压/电流等有量纲 fact 必须携带单位；不带单位时返回 unknown。规则来源允许包含来源 ID、URI、证据定位、版本和 SHA-256。规则引擎只按提供 facts 求值，不能证明这些 facts 已从真实工程或板厂订单读取。

模板 [four-layer-mcu.example.json](../templates/rules/four-layer-mcu.example.json) 是来源挂接样例；[facts JSON](../templates/rules/four-layer-mcu.example.facts.json) 是纯示范输入，不是任何实际订单规则。

## CLI 与 MCP

```powershell
python tools/pcb_ir_cli.py inspect "<仓库内 .epro2 路径>" --board-uuid "<BOARD UUID>"
python tools/pcb_ir_cli.py inspect "<仓库内 .epro2 路径>" --write-ir local/pcb-ir/<name>.ir.json
python tools/pcb_ir_cli.py validate-ir local/pcb-ir/<name>.ir.json
python tools/pcb_ir_cli.py compare-native "<仓库内 .epro2 路径>" "<BOARD UUID>" local/eda-snapshots/<netlist SHA-256>.netlist
python tools/pcb_ir_cli.py validate-rules templates/rules/four-layer-mcu.example.json templates/rules/four-layer-mcu.example.facts.json
```

命令不连接或修改 EDA。IR、分析摘要、CAD 原文和 netlist 均保存在 Git 忽略目录；不要将私有 UUID、器件/网络清单、board IR 或逐板几何提交到 tracked 文档。

MCP `pcb_ir_inspect` 返回紧凑结构和网络比较状态。`pcb_ir_compare_native_netlist` 只接受 `local/eda-snapshots/` 内文件名与 SHA-256 相同的原生 PCB netlist。`pcb_ir_compare_schematic_netlist` 还要求与 netlist 同哈希绑定的 SCH capture receipt。`pcb_rules_validate` 输入 rule-pack 和 typed facts，未知条件保持未知。

原理图 oracle 流程要求先在目标 Board 已关联的 SCH 页调用 `pcb_eda_connectivity`，确认结果 `kind=schematic`，保留返回的 `native_netlist.sha256` 与 `native_netlist.capture_receipt.sha256`。随后将这两个哈希交给 `pcb_ir_compare_schematic_netlist`：

```json
{
  "path": "<archive.epro2>",
  "board_uuid": "<BOARD UUID>",
  "native_netlist_sha256": "<netlist SHA-256>",
  "capture_receipt_sha256": "<capture receipt SHA-256>"
}
```

比较器拒绝缺少回执、工程/Board/SCH 页不匹配或哈希不一致的证据。MCP catalog 与 `.mcp.json` 声明 34 个 PCB 工具。

## 阶段二真实验证记录

针对本地 Pro 4.1.100 `.epro2` 以只读模式生成 IR 并重载：

- 全工程 219 个 document，源有效记录 23,857 条，IR 保留记录数完全匹配；typed document index 的 reference-only 记录数为 0。完整 parsed source sidecar 有独立 SHA-256。最终接受版 artifact 为 `local/pcb-ir/phase2-accepted-core-board-00034a36bc58b3b53b605d9880d10508b210ea9c601b1dc9422a2427f891a79e.ir.json`。
- 两个 Board 均正确通过 BOARD UUID 关联到对应 schematic。核心板 4 个铜层、156 components、512 physical PAD_NET、104 个非空 net；LCD 板 2 层、14 components、96 PAD_NET、19 个非空 net。
- 核心 PCB 的 512 条 PAD_NET 与本次从同一目标工程捕获的 JLCEDA Pro 原生 PCB JSON netlist 逐实例多重集完全一致，0 missing/extra。比较结果与 capture receipt 保存在 Git 忽略的 `local/pcb-ir/` 和 `local/eda-snapshots/`。
- 核心 SCH 原生 JSON netlist 与 archive Board PAD_NET 经 project/PCB/SCH/page/netlist/capture-receipt 身份校验后 512/512 exact match，0 missing/extra。接受版 IR 把两条 native declaration comparisons 和记录保留审计作为 3 个 `VerificationResult` 持久化。
- 核心 SCH 有 9 页、776 symbol-pin instance；SCH→PCB 图形候选映射覆盖 477 个 ref/pin keys，其中 476 可比较。当前结果仍为 `partial`，含 31 个 unresolved pin、6 个 SCH-only key、1 个 PCB-only key、1 个 ambiguous key 和 1,335 个候选 net 分区差异；这项候选几何推导不覆盖已通过的 native netlist comparison。
- 12,495 条记录的语义尚未 vendor-neutral 化，原生 body 保留在 sidecar；136 条 RULE/selector/template 记录以 unknown constraint references 表达，因此 semantic coverage 为 unknown。

## 目前不覆盖的语义

- 完整 ERC、几何推导的 schematic topological connectivity、sheet ports/alias/grid/junction 多版本变体。目标工程的原生 SCH/PCB declaration comparison 已通过，未据此宣称铜几何连通。
- 任意角度、所有镜像/底层 pin transforms 的自动确认，pin number 到 pad number 的器件 datasheet/package mapping。
- 完整 native rule selectors 语义、载流/阻抗计算、订单 laminate stackup 到 physical copper 的映射。
- 多边形/区域/铺铜命令串与 fill geometry 的全量规范化、铜几何短路/连通几何引擎。
- KiCad/Eagle/Gerber adapter、跨 EDA 往返保真和 SI/PI、机械/热/EMI 功能验收。

第二阶段验收通过的范围是可追溯的通用模型骨架、JLC `.epro2` 和 native JSON adapters、受控规则判定以及目标工程原生 SCH/PCB 网表声明对照。它不是一个所有原生语义都已归一化的通用转换器。

本阶段未修改原 PCB、规则或工程，也未执行 ERC/DRC/route job。Native netlist 多重集比较证明目标工程 SCH 与 archive PCB 的声明一致，不证明铜几何连通、DRC 或功能。真实工程、capture receipts、比较结果和约 78 MB IR artifacts 只保存在 Git 忽略目录 `local/pcb-ir/` 与 `local/eda-snapshots/`。
