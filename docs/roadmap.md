# 从研究到可用插件

本路线图的既有产品里程碑编号与“PCB 项目第二阶段”不是同一编号体系。阶段二状态以本节验收结论和[阶段二交付报告](phase-2-report.md)为准。

## G0 原理图导入闭环（已通过，2026-11-27）

G0聚焦真实原理图器件/封装导入、Pin/Pad/Net独立对照、原生保存和独立GUI会话重开。Pro 4.1.100中通过官方在线 `ImportDocument` 导入隔离账户工程，精确关联SCH导入14个元件。独立比较为14/14器件、84 Pin条目、96物理Pad、19网络和8个明确NC，缺失、额外及网络差异均为零。新GUI会话从空白状态打开原生工程和PCB，重开比较通过且保存返回true。8组Device/Footprint UUID精确库查询成功。Device/Symbol/Footprint内部跨表源没有从接口读回，但实例Pin/Pad/Net已通过原理图、PCB-native及每个实时物理Pad验证。G0已通过，下一阶段可据此开始自主布局。复合只读MCP入口已实现并由真实Pro CLI固定Action运行，待重载插件后由当前Codex MCP工具集发现。详细证据见[G0报告](g0-report.md)。

## G1 自主布局引擎（当前阶段，未通过）

已建设vendor-neutral布局模型、证据化输入验证、硬约束几何检查、多候选搜索/评分、规范化JSON输入builder/CLI、独立几何核对和JLCEDA批次预检。公开挑战KiCad SCH到源PCB声明比较通过。v23b两个候选的已建模几何独立复核为零违规，但每个仍有3项硬阻断。新增异网Pad铜距hard check，读取源netclass并将自定义铜primitive分别保存。same-seed差分HPWL软项消融显示权重5可改变姿态并降低长度代理差，不证明真实路由/阻抗。新建的独立参考路线评估器仅在候选生成后读取源线路/过孔，对51/51可连通网络作HPWL与原参考走线长度汇总比较；不把布局坐标和路线输入求解器。v23b当前总HPWL仍高于参考实走线长度汇总，候选不可行，尚未获得嘉立创原生网表和真实EDA写入证据。主要阻断为Pro原理图导入保真、Device UUID解析、装配/接口/热PI硬规则、真实EDA保存重开。详见[G1报告](g1-placement-engine.md)。

## 0：资料库与只读技能（已完成）

完成：公开资料证据、来源完整性检查、知识索引、通用多层板案例指南、repo-local Codex 插件结构、MCP 搜索/来源/私有案例检索/`.epro2` 结构检查，以及固定 EDA 状态/会话/工程/网表/物理焊盘/层/DRC 观察。用户提供的设计只用于本机私有案例；工程归档与完整模型不会进入 Git 包。该交付建立可复用检索和检查流程，不等于模型权重训练、原理图/PCB网表等价、几何连通或板级验收。

## 1：专业版只读适配

已在嘉立创 EDA 专业版 4.1.100 的独立空 headless 会话中验证官方 CLI 管道输出、doctor、session list 和固定环境 action。下一步是在用户明确提供的测试副本中读取工程身份、原生网表、物理焊盘/层和完整 DRC，再与离线 `.epro2` 结构逐项比较；原工程不作写入。其他版本/环境先走 status 和能力降级，不把函数存在当作成功。

验收：读取得到可复核的位号、焊盘、网络和层表；既有工程无变化。建立 schema 版本和不支持能力的明确错误。

## PCB 项目第二阶段：统一工程模型与规则体系（验收通过，限定于模型与网表声明层，2026-11-23）

交付 PCB-IR schema 1.0.0、JLCEDA `.epro2` 和 Pro JSON netlist adapters、带回执的 schematic/PCB 原生网表比较、source-attached hard/conditional/objective rule evaluator、IR artifact integrity envelope、CLI/MCP 只读入口。真实四层项目有效记录 23,857 条并可重载追溯；PCB-native 与 SCH-native 声明分别对照 PAD_NET 512/512 exact match。SCH 几何推导比较仍为 partial，含 31 个 unresolved pins、6 个 schematic-only keys、1 个 PCB-only key、1 个 ambiguous key 和 1,335 个候选网络分区冲突。12,495 条记录仍 opaque，136 条原生规则仍 unknown，但均保存在可校验 sidecar 并明确标态。真实证据与限制见 [阶段二交付报告](phase-2-report.md)。

验收结论：阶段二成功标准通过。结构保留、来源追溯及真实工程的 SCH-native/PCB-native declaration multiset comparison 均有独立证据；unknown 原生语义没有被伪装成已归一化。几何 adapter、136 条 vendor rules 的具体 predicate、跨 EDA round-trip 和板级 DRC/CAM/功能均不在本次通过范围。本任务止于阶段二，没有启动第三阶段。

## 第三阶段与第四阶段最新状态（2026-11-23）

第三阶段尚未验收。2026-11-23 在已登记的四层测试副本上真实完成制造文件生成、原生 fresh DRC、ratline、铺铜读回及声明网表对比，制造文件经过本地格式检查。首轮坐标单位后缀解析错误已修复并从保存输出恢复 manifest。该副本不是由插件根据原理图绘成的板，且缺少独立 CAM、BOM/CPL 用途核对和本地工程归档重开。固定清理动作删除 Board 后遗留的孤立 PCB/SCH 文档已按授权从 EDA UI 删除，原始 Board/PCB/SCH 保持存在。详见[第三阶段执行报告](phase-3-report.md)。

第四阶段已审核 RP2040、Feather STM32F405 和 HackRF 开源参考并复查旧挑战失败记录，但历史真实完整挑战板为 0。嘉立创 Pro 4.1.100 新空会话中的公开 RP2040 工程导入未获 EDA 确认，未形成新的挑战项目或 PCB。答案隔离也未由工具强制保证。实验结果和第五阶段门槛见[第四阶段执行报告](phase-4-report.md)。

第五阶段已修正 schematic-only Board 的 PCB 附加顺序，并增加精确 orphan Board 恢复和 blank-session 项目重开保护。真实恢复成功附加了 PCB，但原生 schematic import 的显式 UUID 与 Board-associated force 调用均返回 false，目标仍为 0 组件/0 net。没有布局、路由、DRC、制造结果或算法对照，第五阶段未通过。详见[第五阶段执行报告](phase-5-report.md)。

第六阶段的前置审计未通过。没有独立验证的成功案例、holdout 泛化结果或第二个真实 EDA adapter，经验晋升和自动优化保持未启动。详见[第六阶段前置门槛审计](phase-6-report.md)。

## 2：有限写入与恢复

0.3已实现登记原生副本、源码基线与预览、最多20项元件平移/网络导线/通孔、物理焊盘读取核对、失败回滚、异步原生自动布线、状态/取消、全量剩余飞线读取和归档导出。0.4增加新鲜DRC/零飞线门槛，以及 Gerber/钻孔、BOM、CPL 文件生成和内容校验。在 JLCEDA Pro 4.1.100 已登记副本中完成过一次真实导出、fresh DRC零违规、ratline零和导出文件结构验证；BOM/CPL 有20个坐标表独有器件，装配用途未核验。测试 Board、PCB/SCH 克隆文档已清理，原始 Board 保留。完整插件绘板→保存→重新打开、CAM、DFM和功能验收未完成。自动布局/避障优化、批量板框创建、叠层/规则写入仍未实现。见[有限绘板](drawing.md)及[第三阶段报告](phase-3-report.md)。

验收：重复读取一致；重复命令不会复制器件或破坏网表；中途异常可停止并恢复测试副本。

## 3：4 层 MCU 基准

先完成 [输入清单](../templates/board-intake.md)。确定叠层和约束，按连接器、供电、MCU、去耦、时钟、敏感模拟/接口的依赖关系布局，优先关键网络，之后处理普通信号和铜皮。每次更改都重新检查连接与规则。

验收：原理图/PCB 网络一致，封装审核完整，未布线与 DRC 结果可追溯；工厂文件经过独立检查。由有经验工程师复核首块样板，实测供电、下载/启动、时钟与接口功能，并将失败写回案例。

## 4：扩展能力

用变更回归验证换 MCU、换封装、改网、改板框、换叠层的行为。6/8 层、射频、高速总线和其他复杂设计分别增加专用规则与样例，未验证的情境在技能中保留边界。

每个阶段使用独立的真实验收证据；README 不提前将规划中的功能标记为已完成。

