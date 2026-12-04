---
name: pcb
description: 根据原理图研究、规划和审查嘉立创 EDA 专业版 PCB，在登记的本地工程副本中预览并执行元件平移、网络导线和通孔操作。优先处理4层MCU板的连接、叠层、布局布线约束与验收。
---

# PCB

本技能随 PCB 仓库使用；从本文件所在目录向上三级得到仓库根目录，所有路径以该根目录解析。先读 [当前状态](../../../wiki/hot.md)，再按 [知识索引](../../../wiki/index.md) 按需检索。不要一次读取所有研究快照。

## 根据任务进入

- 学习/查询：优先用 MCP `pcb_search`，再用 `pcb_sources` 取得原始依据；只有 MCP 不可用时运行 `python tools/pcb.py search "关键词"`。需要当前用户上传板卡的本地案例启发时可用 `pcb_case_search`，把该案例观察限定为此板，不能外推。任何文件分析前用 `pcb_inspect_local_project` 做归档摘要；指定一个仓库内 `.epro2` 路径即可，不指定时只有一份候选文件才自动选择。MCP 结果包含出处，但不含板级验证结论。
- 统一工程模型：归档结构摘要后，可用 MCP `pcb_ir_inspect` 读取只读 PCB-IR，指定摘要中的 Board UUID。PCB 原生网表对照使用 `pcb_ir_compare_native_netlist`。原理图对照先在目标 Board 关联的 SCH 页使用 `pcb_eda_connectivity` 导出，只读捕获回执里的工程、Board、SCH 页和文件哈希，再调用 `pcb_ir_compare_schematic_netlist`。两类比较都按 physical PAD_NET 多重集核验声明，不证明铜几何连通。规则包用 `pcb_rules_validate` 评估，条件资料缺失应保留 `unknown`。详情见 [PCB-IR 与规则体系](../../../docs/pcb-ir.md)。
- 局部电路学习：用 `pcb_query_board`，传摘要中的 PCB 文档 UUID（不是父级 Board UUID），再按精确位号或网络名查询器件、物理焊盘网络和该板声明网络的线宽/层/过孔统计。先用 `next_pad_offset` 取完当前器件页的焊盘，再按 `next_component_offset` 换下一批器件（重置 `pad_offset=0`），不能把第一页当全部；同号焊盘保留多个物理实例。它没有原理图网表对比或几何连通验证，不能凭这些记录宣称线路布通。
- 新板设计：使用 [输入表](../../../templates/board-intake.md)，先获得专业版工程、原理图连接、MCU/封装、供电、机械和工艺条件。用户已选专业版与 4 层，不重复询问这两个偏好。
- 接入或运行时观察：先读 [适配方案](../../../docs/architecture.md)，使用 `pcb_eda_status`/`pcb_eda_sessions`，再给固定 action 传明确 session、工程、焦点文档和 PCB UUID。RP2040 机械孔只用 `pcb_eda_capture_target_mounting_holes` 读取当前目标 PAD 中心，并同时留存精确 Footprint 原生库源回执；当前坐标不会因此自动被认定为源板孔位或机械基准。受约束绘板读取还会哈希绑定目标 Footprint 库源，使用原生孔形状恢复 Pro getter 的钻孔尺寸单位，并保留椭圆孔长短轴。只用当前编辑器真实提供且经过能力探测的官方接口；研究网页里的函数名不证明运行环境支持。没有 raw JS/eval，也不调用未审查代码。新增 MCP 入口需要宿主 reload 才会被已加载会话发现。
- 布局规划：参考[通用案例指南](../../../docs/field-guide.md)建立条件化功能块和约束计划；当前板的具体观察使用 `pcb_case_search`，不要复制其布局或线宽作为新板默认。对 Git 忽略目录 `local/board-challenges/analysis/` 直接子级中的归一化问题输入，可用 `pcb_placement_run` 按精确 SHA-256 执行插件优化器、独立几何复核和实验记录。该工具最多运行 6400 次优化迭代并限制模型规模/计算工作量，不接收候选坐标，不调用 EDA。文件 SHA 只绑定输入字节，不认证输入内的来源和规则声明，响应会明确标注该状态。对现有实验的精确候选 ID 可调用 `pcb_placement_candidate_preflight` 重读完整哈希链、重新计算独立 geometry/quality 并核对硬门槛摘要。预检不回传姿态、不调用 EDA，也不认证输入来源或规则声明。
- 全板 EDA 候选只能由 DrawingService 内部 `prepare_placement_candidate` 在输入 candidate 被确定性优化器重放、独立几何通过、全局硬门槛可行，且 target、Device/Footprint crosswalk 和实测坐标框架均有精确回执后生成。它用单个原子命令组写入完整器件清单，保存原生工程，再在新的 CLI 会话核对全部器件位姿、库映射与物理 Pad。该执行入口当前没有 MCP 编排工具；普通 `pcb_draw_preview/apply` 仍受 20-operation 约束。未完成在线证据时不要将 mock 或 action simulator 结果当作真实 EDA 布局。
- 绘板：按[绘板流程](../../../docs/drawing.md)使用 `pcb_eda_copy`复制本地原生工程；有限编辑用 `pcb_draw_preview/apply/export`。原生自动路由先 `pcb_route_preview` 显式选择网络与 SIGNAL 层，再 `pcb_route_start`，持续 `pcb_route_status`，完成后检查飞线和partial，最后 `pcb_route_export`。对登记的非源板4层副本，`pcb_draw_export_manufacturing` 会先重跑DRC并检查零飞线，再导出并结构校验Gerber/钻孔、BOM及贴片坐标。工程归档`.epro2`需先用EDA导入保存成原生工程，不能改扩展名。
- 若登记的本地原生副本是一个 SCH 已关联、但还没有 PCB 文档的 schematic-only Board，可用 `pcb_eda_create_empty_pcb_for_schematic_only_board` 创建并保存一个精确空 PCB。该动作不导入电路。成功后再按目标工程条件使用 `pcb_eda_create_layout_board` 或 `pcb_eda_initialize_layout_board` 创建独立布局 Board，并检查完整 SCH/PCB/物理 Pad 对照。`importChanges` 未完成或回执未知时先读写前清单与固定恢复记录，绝不直接重放。
- 制造导出如果触发原生 `POURED` 派生缓存重写，需记录导出前后完整语义哈希，并验证排除 `POURED` 后的源结构哈希、原生铺铜身份和填充读回均稳定。该差异只说明缓存序列化变化，制造文件仍须独立结构检查和人工 CAM 复核。
- 审查：按 [原理图到 PCB](../../../wiki/concepts/schematic-to-pcb.md) 和 [验收](../../../wiki/concepts/verification.md) 逐项记录证据；不把资料检索或静态文档检查称为板级验收。

原生自动布线只在用户选定的本地副本上运行。先 `pcb_route_preview` 选准确网络和启用SIGNAL层，再 `pcb_route_start`，重复查询 `pcb_route_status`，核对终态、partial和未布飞线，最后才导出。路由器完成或飞线为零不能称为DRC/电气通过。取消也要继续查询终态。

## 设计判断

先核对位号/引脚/焊盘/网络对应，再确认板框、层叠、网络类别和工艺。去耦、晶振、开关电源、模拟输入、外部接口分别提取器件厂商规则；不从器件外形推断连接。4 层方案须说明信号参考层、回流与换层策略，阻抗/线宽须由实际工厂叠层确定。

MCP已实现副本中的有限写入、原生路由作业和有DRC/飞线门槛的制造导出；真实 Pro 4.1.100 测试副本上已有一次导出、fresh DRC零违规、零ratline、Gerber/BOM/CPL结构校验和512/512声明网表比较记录。输出曾因坐标值携带 `mm` 后缀被旧解析器拒绝，修复后由保存文件恢复manifest，首次 action 元数据没有保存在失败记录。20个坐标表独有位号仍需确认装配属性。独立CAM、DFM和native archive reopen未验证。固定 Board 清理后的孤立 PCB/SCH 文档已按授权通过原生 UI 删除，并经项目树与 cleanup action 确认原始设计保留。超时/未知启动结果禁止直接重试；持续查询作业终态，检查partial和完整分页飞线。有限编辑的区域检查不等于板框/keepout/器件包络/间距引擎。`pcb_eda_connectivity`不证明几何连通；`pcb_eda_drc`缓存、陈旧、不完整或含糊时间戳不能通过。

每阶段报告实际改变、证据、剩余问题。布局完成、布线完成、DRC 通过、制造可交付、功能已实测分别陈述。未接入 EDA 时，仅交付设计计划、约束和研究结论。

## 维护知识

来源冲突保留版本和条件；新增资料按 [资料库规则](../../../CLAUDE.md) 建来源记录、更新相关页/索引/日志。运行 `python tools/pcb.py verify-sources` 与 `python tools/check_repo.py` 验证存档和链接。

