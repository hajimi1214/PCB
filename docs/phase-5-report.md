# PCB 第五阶段执行报告

日期：2026-11-23

状态：未通过成功标准。没有生成可布局、可布线的原理图驱动设计，也没有真实算法效果对照。

## 本阶段完成的代码修正

按嘉立创 EDA Pro 4.1.100 本机 API 文档，正常新建路径现在依次复制 schematic、创建关联 Board、将新 PCB 附加到该 Board，再以 `force=true` 导入原理图。恢复路径可在空 headless CLI session 中打开唯一登记的参考工程；只允许向无 PCB 的精确 Board 附加 PCB；目标已有关联时必须提供其确切 UUID。恢复动作先验证 source/target 身份和空几何，并写入 attempt/result 记录。

相关实现位于[新建动作](../tools/eda_actions/create_board_from_schematic.js)、[恢复动作](../tools/eda_actions/initialize_layout_board.js)、[适配器恢复记录](../tools/drawing.py)。

## 真实 EDA 结果

本次在嘉立创 EDA Pro 4.1.100 的 headless CLI session 中继续使用已登记的公开 RP2040 参考工程。目标为此前一次失败留下的唯一 schematic-only Board。恢复动作把 PCB 附加到了该 Board，项目树读回该 PCB，source Board 仍存在。source Board 的 schematic 关联在本次之前就已缺失，恢复前后保持相同，因此不能称为完整 source Board/SCH 关系通过。

随后对目标 PCB 运行两种官方导入调用，结果如下。

| 检查 | 真实结果 |
|---|---|
| `importChanges(layoutSchematicUuid, true)` | 返回 `false` |
| `importChanges(undefined, true)`，只在前一调用失败且组件数仍为 0 时运行 | 返回 `false` |
| 目标 component | 两次调用后读取仍为 0 个 |
| 原生 netlist 快照 | 第二次导入前的只读快照为 0 个物理焊盘，815 字节 |
| 目标 net 数及失败后的几何 | 导入失败后动作提前返回，未最终读取，状态为 unknown |
| 布局候选、原生 router job、fresh DRC | 均未运行 |
| 制造导出、策略对照 | 均未运行 |

本地 recovery receipt 位于 `local/drawing/board-creations/`。导入前，固定动作验证目标没有 component、track、via 或 outline。第二次导入前的 PCB netlist 查询观察到 0 个物理焊盘；两次导入失败后没有做最终 net/几何读回，因此这些字段保留为 unknown，没有把它标为连接通过。实时 PCB 查询和版本信息只保存在 Git 忽略的 `local/` 数据中。

## 接口记录补充

官方 API 页面将 `uuid?: string` 显示为方法签名，同时在同页备注中建议 CLI 调用提供 `force=true`，以跳过普通确认对话框；固定类型包没有包含第二参数。原始固定动作按官方备注调用 `importChanges(uuid, true)`，该真实调用仍返回 `false`。2026-11-23 按单参数签名再试 `importChanges(uuid)` 与 `importChanges()`，仍返回 `false`，板上器件数保持 0。目标 SCH 的原生 netlist 可读，包含37个器件、202个 pin 条目和49个非空网络名；PCB native netlist仍为0物理焊盘。fresh DRC为failed并报告1条 Netlist Error，ratline=0仅是空板结果。该文档/类型差异无法解释失败，不能据此宣称导入已修复。

另一个阻断是输入参考工程本身。项目树检查发现其 source Board 没有关联 schematic，尽管同工程内存在同源 SCH 文档。插件此前只校验 SCH UUID 在工程中存在，未强制 source Board 的 SCH 关联匹配，导致这一不完整工程继续走新建流程。现已把正常创建和恢复动作的源 Board-SCH 关联改为必需条件，并增加负向测试，缺少关联时在任何克隆/新建写操作前返回 `target_mismatch`。本次已登记 Board clone 的 source 与 copied Board 都具有精确 SCH 关联，仍能复现导入失败，故此错误是另一项缺陷，并非 RP2040 导入失败的唯一原因。

## 算法与效果

本阶段没有生成候选布局，没有调用布线器，也没有改变 PCB 几何。没有真实 DRC、未布连接、拥塞或制造反馈，因而没有实现或比较布局优化策略，没有可报告的重复改进。固定动作的单元测试只证明软件契约，不证明自主设计能力。

## 失败分析

主要阻塞发生在原理图同步。嘉立创接受了 Board 和 PCB 对象创建，但 `importChanges` 对显式 copied schematic UUID 和 Board 关联 schematic 均返回 false。没有 component/net 输入时，位置优化、关键网选择、路由和质量对照都无法开展。

当前公开参考工程还保留此前失败实验产生的多个 Board。source PCB 仍在，但 source Board 的 schematic 关联缺失。新恢复动作没有改变该关联或修改 source PCB 几何。该工程没有被记作通过挑战或优化结果。

## 第六阶段启动条件

第六阶段暂不具备启动条件。至少先满足以下第五阶段验收项：

- 嘉立创真实工程能够从固定 schematic 导入完整器件、footprint 与 nets，并以原理图/native netlist oracle 核对物理焊盘网络。
- 独立目标 Board 的身份、source 保留、保存/重新打开和写入恢复经过真实验证。
- 在固定板框、机械条件和规则下，生成至少两个不同的布局候选，并通过同版本嘉立创原生 router 完成实际布线。
- 每个候选取得 fresh DRC、全量 ratline、短路/间距、层与过孔、关键网质量及制造文件结果。
- 对至少两种策略进行相同输入的重复对照，冻结候选哈希后由独立 verifier 评分，证明硬约束始终通过且至少一项质量指标可重复改善。

本阶段以修正工程创建/恢复动作并保留真实导入失败为止。没有第六阶段工作，没有真实优化成果或策略分数。

## 接口记录补充

官方 API 页面将 `uuid?: string` 显示为方法签名，同时在同页备注中建议 CLI 调用提供 `force=true`，以跳过普通确认对话框；固定类型包没有包含第二参数。原始固定动作按官方备注调用 `importChanges(uuid, true)`，该真实调用仍返回 `false`。2026-11-23 按单参数签名再试 `importChanges(uuid)` 与 `importChanges()`，仍返回 `false`，板上器件数保持 0。现有动作继续保留官方推荐的非交互 CLI 调用，同时保存每次返回值和组件/netlist 读回。该文档/类型差异无法解释失败，不能据此宣称导入已修复。
