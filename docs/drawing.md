# 在嘉立创专业版副本中进行有限布局和布线

PCB 0.4 提供元件平移/旋转、网络导线、通孔、板框几何和嘉立创原生异步自动布线作业。视觉测试还可在专用参考项目空白板上放置不绑定原理图的 footprint-only 原型。Codex从原理图、器件手册、机械条件和资料库提出计划，由插件在受登记的工程副本或隔离测试板中运行、读取结果并导出。原生router依据EDA当前规则执行；MCP本身不运行独立避障算法。

## G0 原理图导入与网络比较

`pcb_eda_create_layout_board` 仅能在已登记副本中从 Board 关联 SCH 创建新的 schematic-derived Board。固定动作从目标副本导出完整 SCH-native netlist，按精确 `Designator`、`Unique ID`、Device UUID、Footprint UUID 和 pin map 构建预期清单。调用 `importChanges(exactSchematicUuid, true)` 后，等待完整器件数连续稳定三次，并比较所有 SCH pin-net 与 PCB 物理 pad-net 多重集。检查同时核对 PCB-native netlist、组件物理焊盘实例、显式 No-Connect 标记及精确 Device/Footprint 库解析。Footprint 以原理图实例中明确保存的 UUID 为准；若它不同于 Device 库的主封装，记录显式覆盖并要求 live PCB 与 native PCB netlist 保持同一 UUID。实际 Pin→Pad 映射以精确组件身份、原生逻辑 Pin 号、全部物理 Pad primitive ID及每个 Pad 的 Net 逐项比较。独立 Device 库跨表源没有返回数据时保留 `device_library_crosswalk_source_status=unknown`，不会用器件名称、封装外形或库源缺失推断当前实例映射结果。

`.epro2` 本地转换可通过 `pcb_eda_import_local_epro2` 保存为隔离目录 EPRJ3，要求半离线/离线模式。在线账户导入有单独的 `pcb_eda_import_cloud_epro2`，仅在用户明确授权后使用，固定归档路径、哈希、个人账户身份和项目名查重。2026-11-26 的三次预设项目名尝试均返回 `undefined`，后来另一次授权的官方 `ImportDocument` 调用已返回工程身份并创建隔离账户工程，未改写根目录源归档。由写前Board清单与SCH-native连接指纹恢复新增Board身份，没有重放未知导入。2026-11-27 在真实 Pro 4.1.100 新GUI会话中独立重新打开同一原生工程与PCB，再读比较14组件/84 Pin/96物理Pad/8 NC且全部差异计数为0，`pcb_Document.save()` 返回true。Device/Symbol/Footprint跨表源没有从Pro接口读回，当前实例Pin/Pad/Net逐项比较通过，G0已 **PASS**。当前磁盘 `PcbMcpServer` 与 `.mcp.json` 均为48项，新增复合只读入口 `pcb_eda_capture_g0` 尚未热加载到当前Codex工具集。

RP2040 的 MIT 许可 Pro-compatible KiCad ZIP 有专用固定本地导入入口 `pcb_eda_import_rp2040_local_kicad`。它将精确 hash-bound ZIP 转换为忽略目录 `local/board-challenges/native-projects/<SHA256>/` 下的本地 EPRJ3，严格要求 blank、half-offline/offline Pro session，online 前置检查在 archive bytes 读取前执行。源注册与上游 MIT license、ZIP CRC/member paths、目标占用状态及每次尝试都有持久化检查。成功目录可再交给 `pcb_eda_copy` 建立工作副本；此动作尚未在真实离线 Pro session 实测，partial/unknown 结果禁止重试，不能代替 Device/Footprint/Pin-to-Pad 或原理图网络声明比较。

对于已打开的 schematic-only EPRJ3，`pcb_eda_create_empty_pcb_for_schematic_only_board` 只允许在一份登记的原生副本中操作唯一 Board/SCH、无 PCB 的精确项目。固定 Action 创建并保存一个空 PCB，再检查其 Board/SCH 关联和空元件、Pad、Net、走线、过孔、板框清单。首次写入后的异常、未知或保存不确定状态都不可重放。成功后才允许把该精确 source PCB/SCH 交给 `pcb_eda_create_layout_board`，在独立 Board 上做一次原理图导入和完整验证。

2026-12-03 在半离线 Pro 4.1.100 中，固定 EasyEDA KiCad→EPRJ3 转换器生成的 RP2040 schematic-only 项目能打开。空 PCB 创建和保存读回通过，但 `create_board_from_schematic` 的 `importChanges` 返回 false。哈希绑定的只读恢复确认新目标 SCH 的 37 元件/202 Pin连通签名与源 SCH 相同，未重放导入。目标 PCB 仍为空，固定恢复流程的一次受限继续也返回 false，因此该目标禁止再次重试。目标 schematic netlist 的 Device 字段存在于37/37上板器件，Footprint 字段缺失37/37；Pro 导入日志固定项未检出匹配记录。该原因与转换器记录的空 SCH-side FootprintName UUID 限制一致，但仍未由 EDA 明确确认。完整证据见 [G1布局引擎记录](g1-placement-engine.md)。

原生 PCB 保存前后比较归一化的 PCB 源哈希，保存后再次读取 SCH-native netlist。成功结果写入 ignored `local/drawing/board-creations/` 和 `local/eda-snapshots/`。`DrawingService.create_board_from_schematic` 还会开启独立 headless 会话、按 project UUID 重开工程、重新读取目标 PCB 并再次比较；导入会话在确认验证会话存活后关闭。CLI 调用时间未知时只保留 attempt/baseline/result，禁止重放导入。

2026-11-27 的真实 Pro 4.1.100 G0测试中，`importChanges` 从精确关联SCH返回true，目标Board读回14器件、84 Pin声明和19网络。独立比较SCH-native、PCB-native、实时组件/Pad和显式NC得到14/14组件、84逻辑Pin、96物理Pad、8个显式NC，所有差异计数为零。4组器件各有4个同编号物理Pad，均逐实例保留并与网络声明比较。8组Device/Footprint UUID精确库查询均解析成功，8个器件实例明确选用的Footprint与SCH及PCB-native/实时组件一致。保存后从独立GUI会话重开工程与PCB并再次比较通过，重开后的`pcb_Document.save()`返回true。Device库内部跨表源接口未返回数据，当前实例Pin/Pad/Net验证仍通过，G0为 **PASS**。完整证据和失败恢复记录见[G0执行验收报告](g0-report.md)。

## 可执行流程

| 工具 | 输入与结果 |
|---|---|
| `pcb_eda_copy` | 输入本仓库内保存好的 `.eprj2` 或 `.eprj3` 索引路径。复制原生工程及必要文件到 `local/drawing/copies/`，新建隐藏 CLI 会话，返回 `copy_id`、session 和副本路径。 |
| `pcb_draw_preview` | 输入 `copy_id`、准确 PCB UUID、1–20 项操作和有来源的 mil 约束。只在副本中聚焦 PCB，保存源码基线、SHA-256、物理焊盘/网络/层声明，返回计划 ID 与待检查项。 |
| `pcb_draw_apply` | 输入计划 ID，核实会话路径、工程/PCB身份及源码哈希，执行命令组，重新读取每个物理焊盘与新建图元，核对网络与层，返回结果和恢复状态。 |
| `pcb_draw_export` | 对成功应用且未继续变化的计划导出本地 `.epro2`。核对磁盘文件SHA-256、字节数和受限ZIP CRC，返回可导入的原生归档路径；尚不代表已重新导入验证。 |
| `pcb_draw_export_manufacturing` | 对登记的非源板4层副本重新运行完整DRC并读取全板飞线。仅在DRC新鲜通过且零飞线时导出嘉立创一键Gerber/钻孔、BOM和坐标文件，验证磁盘哈希、ZIP CRC、四个铜层、板框/钻孔项及BOM/CPL结构。另记录导出前后完整语义哈希与排除派生 `POURED` 缓存后的结构哈希，并对照原生铜区身份和填充读取结果。文件供人工CAM复核，不等于嘉立创下单/DFM验收。 |
| `pcb_route_preview` | 输入 `copy_id`、PCB UUID、1–64个已有网络和1–8个启用的SIGNAL铜层，保存当前源码基线与路由参数。预览不启动布线器。 |
| `pcb_route_start` | 启动嘉立创 EDA 专业版 `startAutoRouting`，固定保留已有导线/过孔、45度拐角、优先布通率。返回原生 job ID；启动结果未知时不重复运行同一计划。 |
| `pcb_route_status` | 查询原生作业状态和进度。到达完成/取消/失败终态后，分页读取全板剩余飞线并记录源码摘要。 |
| `pcb_route_cancel` | 请求取消一个记录为 queued/running 的原生作业；必须再查状态确认终态和 partial 标志。 |
| `pcb_route_export` | 仅导出已完成且无 partial 结果的路由作业；核对来源摘要、磁盘哈希、大小和 ZIP CRC。 |

只读项目树工具 `pcb_eda_inspect` 会同时列出Board树和项目PCB文档，可用于核实临时GUI测试PCB是否仍存在，以及它是否关联原Board。
`.epro2` 是导入归档，不可改扩展名冒充 `.eprj2/.eprj3`。已有用户归档可继续用于离线分析；要运行有限写入，先由 EDA 导入并保存为本仓库内的原生工程。`.eprj3` 索引必须位于独立目录，支持文件一起复制；数据库存在 WAL/SHM/journal 时拒绝复制。在线账户新建/上传不是这些工具的隐含动作。

## 计划契约

所有数值以 **mil** 为单位，1 mil = 0.0254 mm。输入单位为 mm 时由 Codex 明确换算，保留原始依据。支持操作为：

- `move`：精确 `component_id`、目标 `x/y`。保持层、旋转、位号和网络，拒绝锁定器件。同号多个焊盘按物理 ID 分别读取，验证每个焊盘跟随同一平移。
- `line`：已存在的精确网络名、启用且未锁定的 SIGNAL 铜层 ID、两端坐标和线宽。拒绝零长度线；PLANE负片内电层不作为普通导线层。原生引擎若拆分线段导致本批精确端点读取不同，本版本停止并尝试回滚，不假装支持所有相交拓扑。
- `via`：已存在网络、位置、孔径和盘径，仅通孔。孔径和单侧焊环 `(diameter-hole)/2` 必须达到本次声明约束。不隐式引入盲埋孔、缝合孔、换层或新增网络。

`constraints` 必须提供 `units="mil"`、非空 `source`、`region=[min_x,min_y,max_x,max_y]`、`min_trace_width`、`min_hole`、`min_annular_ring`，没有工厂默认值。region只约束本批位置/线宽外沿/过孔外沿和元件焊盘中心，**不是实际板框、器件包络、keepout或间距引擎**。来源字符串是人工提供的依据引用；插件校验数值，不能自动证明所引文档适用于该工艺。

- outline 仅能在已验证无现有板框的登记测试板上创建一条 layer 11 闭合多边形。
- replace_outline 只能使用快照中唯一现有的 primitive_id，保持图元身份并在命令组中替换几何。若运行时没有 pcb_PrimitivePolyline.modify，预览会因能力缺失而停止，不尝试删除后重建。
- footprint 是视觉原型，要求准确的 library UUID、footprint UUID 和物理焊盘号。它不创建 Device 或网络绑定，不是可布线器件或制造证明。真实板的正常器件布局应来自成功导入的原理图器件对象。

EDA 可能重排闭合多边形的起点或方向；板框读回按闭合顶点环比较循环起点和正反向，而不是要求序列编码逐字节相同。顶点、层、宽度或图元身份不一致仍会回滚。

## 嘉立创原生自动布线

`startAutoRouting` 是 EDA 4.1.79 起文档化的 Beta 长作业接口。每次预览显式选择要参与的网络和 SIGNAL 铜层；空网络列表在 EDA 会解释成整板未布网络，本插件拒绝空列表。固定使用45度拐角、`keep`已有导线/过孔、`COMPLETION`优先布通率。未传给插件的制造能力、网络优先级/阻抗和特殊拓扑不会由自动路由器自动获知。

作业模型返回 `jobId` 后应轮询状态到 `completed/canceled/failed`。启动回执只表示任务接收；作业 completed 也不表示所有网络布通。插件读取所有分页 ratlines，但零飞线仍不构成 DRC/电气等价证明。长作业如果被取消或失败，核对 `partial` 及工作副本的源摘要；partial 为 true 的工程不能导出成“完成路由”结果。直接函数 `autoRouting()` 有900秒硬上限，本插件使用作业API并且不会以MCP超时猜测作业终态。

`pcb_eda_ratlines` 会独立读取目标PCB的全板原生飞线。主控板实测 `unrouted_total=0`，MCP以 `routing_complete=true`明确表示“嘉立创EDA原生连通引擎报告没有剩余未布连接”。这是全板路由完成证据，DRC缓存仍为 `notChecked`，两项不能混为一谈。

布局时先固定连接器与机械约束，再处理电源/去耦/时钟和敏感接口，参见[设计指南](field-guide.md)。已布线器件移动后可能产生失联或旧线，需要重新审查连接与DRC。原生router使用EDA当前规则，MCP不计算阻抗、载流、回流完整性或制造裕量，也不提供智能布局和铺铜。

## 基线与恢复

源码在快照开始和结束各读取一次，不一致则拒绝；应用前再核对 SHA-256。因此读取后同一 PCB UUID 下发生的修改也会使旧计划失效。运行中仍可能存在外部编辑竞争；应避免同时手动编辑测试副本。与原生 EDA API 之间没有全局跨进程写锁，不能声称原子事务。

保存的计划与基线位于 `local/drawing/plans/`。每个计划写入前用独占创建保存 attempt 记录，明确结果写入 receipt；同一计划重复调用返回已有结果，超时/断线/进程异常后保留未知状态，不能直接重试。失败时只在仍是原 PCB 焦点且命令组未提交时尝试回滚；恢复后的源码摘要一致才标记 `source_verified`。失败、焦点变化或摘要不同需要恢复副本，不能对另一个窗口执行撤销。

成功应用表示内存中的有限几何读取符合计划；原生编辑器可能另有自动保存，不把 API 返回值当作磁盘保存证据。原生归档仍需在 EDA 中重开并读取。制板文件导出前强制重算 DRC 并检查零飞线；导出后仍需在 CAM 中核对层、板框、钻孔、阻焊/丝印和坐标方向，检查原理图网络与样板功能。

## 本轮证据

在 EDA Pro 4.1.100 中经Windows-MCP UI打开已加载的工程。PCB MCP读取主控板原生网表324682字节并验证本地保存的SHA-256，实时网表与离线归档的156器件、512个pad/net实例、104个已分配网络和四个启用铜层相符。主控板原生ratline为0。DRC缓存仍为notChecked，本轮未触发。

2026-11-23 在嘉立创 EDA Pro 4.1.100 的已登记隔离副本完成真实制造导出动作。导出前 fresh native DRC 为零违规，原生 ratline 为零；15 个原生铺铜边界共读取 93 个填充区域，unknown fill 为零。Gerber ZIP 的 18 个成员包含4层铜、板框和钻孔；BOM 有53条器件行、136个位号，贴片坐标文件有156条器件记录，UTF-16LE 编码和 `mm` 坐标通过本地检查。BOM 的136个位号均在贴片文件中，但后者另有20个未出现在 BOM 的器件，其装配用途仍待核验。PCB 原生网表与源归档 Board 的声明 PAD_NET 多重集 512/512 匹配。导出语义哈希、排除派生 `POURED` 缓存的结构哈希和原生铺铜读回均稳定。第一次本地校验因不接受 EDA 导出的 `mm` 后缀而中止 manifest 写入；扩充单位解析后，基于原目录中保存的输出完成结构检查和恢复记录，没有重新生成或覆盖这些文件。原生导出回执未保存在首次失败记录内。独立 CAM、工厂 DFM、项目用途对应、完整本地工程重开和功能测试仍未完成。固定 Board 清理留下的测试 PCB/SCH 孤立文档已按授权由 EDA UI 删除，并由项目树及 cleanup action 确认原 Board/PCB/SCH 保留且克隆文档全移除。原始板几何未改动。

2026-11-22 的开源参考挑战详见 Git 忽略目录 local/board-challenges/analysis/test-run-2026-11-22.json。三份来源外观指标和独立任务提示已建立。RP2040 原生 PCB 导入项目成功，但新板 importChanges 对明确 schematic UUID 与无参调用均返回 false，故目标板没有器件或网络。PCB MCP 在一个空白目标上提交并读回了程序化生成的 150 mil 圆角板框；该几何单独不构成可制造板。PCB2 与 PCB3 新鲜 DRC 均报告 1 条 Netlist Error。Footprint-only 的 MCU 和简单电容 create 测试都在 EDA pcb_PrimitiveComponent.create 阶段失败，命令组回滚且源摘要恢复。Adafruit Feather 与 HackRF 的新项目导入未获 EDA 确认，因此没有布局试验。插件已实现按图元 ID 替换板框，但当前 4.1.100 运行时没有 pcb_PrimitivePolyline.modify，该能力尚未实测。三块完整 PCB、布线、电气一致性与制造验收均未通过。

官方依据见[有限写入与案例迁移知识](../wiki/concepts/bounded-drawing.md)、[EDA来源登记](../research/eda/sources.json)。仅把成功取得的文件登记为资料；截断或失败下载不计为已学习证据。
