# Log

Chronological record of operations on this wiki. Append-only.

Each entry starts with `## [YYYY-MM-DD] action | title` so the log is greppable:

```bash
grep "^## \[" wiki/log.md | tail -20
```

Maintained by `scripts/append_log.py`.

---

## [2026-11-21] bootstrap | Wiki initialized
Topic: 面向 Codex 与嘉立创 EDA 的可追溯 PCB 设计知识库，优先研究多层板和原理图到 PCB 的约束流程

## [2026-11-21] bootstrap | PCB 项目和资料库建立
建立项目范围、可追溯知识页和 Codex 技能，研究专业版接口、多层板规则及 MCU 案例。

## [2026-11-21] ingest | 嘉立创 EDA 官方接口与 CLI/MCP
核实 CLI/MCP、网关、原理图更新、自动布线、DRC、单位与版本限制；原文快照仅本地。

## [2026-11-21] ingest | 四层 MCU 与 PCB 制造规则
摄入 JLCPCB、TI、ADI 与器件厂商规则，区分制造能力与工程目标并保留适用条件。

## [2026-11-21] ingest | 开源硬件、四层板与工具案例
实际解析 RP2040、ESP32-PoE 与 HackRF KiCad 工程以及 Adafruit Eagle 层配置；记录许可证和工具边界。

## [2026-11-21] ingest | 只读检查专业版工程结构
解析本地未加密工程归档的文档、板层和器件身份映射；没有运行 EDA 或修改源工程。具体设计细节仅保存在 Git 忽略目录。

## [2026-11-21] ingest | 私有多层板案例与只读插件
建立本地 epro2 结构解析器和私有案例检索入口，完善通用布局方法；MCP 仅只读，未连接 EDA 或更改板文件。

## [2026-11-21] update | 案例摄入流程与Codex技能
文档/Board隔离、局部封装覆盖、符号内PART/PIN、物理焊盘保留以及条件化布局知识；增加MCP工作流，原生EDA写入尚未实现。

## [2026-11-21] ingest | 器件级规则与案例证据
在本地私有案例中保存六份工程关联器件资料、50条已核页码引文和资料冲突。MCP可按器件/网络查结构证据并检索条件化规则；没有原生EDA写入或DRC执行。

## [2026-11-21] update | 固定 EDA 观察适配器
在嘉立创 EDA Pro 4.1.100 独立空 headless 会话中验证 doctor/session/环境 action；加入 UUID 绑定的工程、网表、物理焊盘、层和 DRC 观察。未写用户工程。

## [2026-11-21] ingest | USB/ESD 与传输线条件化规则
摄入 ST AN4879 Rev13 与 ADI MT-094，17条短证据逐页核对，补充USB/ESD、PHY供电和微带/带状线模型边界；公开来源合计77条。

## [2026-11-21] note | 在线模式无法导入离线本地副本
空headless会话在线模式拒绝Offline Client Local Path；未上传私有工程，源归档哈希未变，测试会话已关闭。原生板级网表和DRC待可导入副本。

## [2026-11-21] ingest | 有限绘板API与原型方法
单并发下载并读取6页嘉立创官方API及完整15页ADI MT-100；10条短引文定位核对。资料库84条；截断PDF与失败下载不计有效来源。

## [2026-11-21] update | PCB 0.3 副本绘板流程
新增本地原生副本、预览、有限平移/导线/通孔、源码哈希与物理焊盘核对、命令组恢复和原生导出。14个MCP工具。成功路径经模拟测试，真实空会话仅验证方法存在和错误目标拒绝；未修改用户原板，待原生工程实测。

## [2026-11-21] update | 原生自动布线作业接入
接入EDA startAutoRouting/getAutoJobStatus/getAutoJobLog/cancelAutoJob/getRatlines，显式选网与启用SIGNAL层，保留现有布线，查询终态和全部飞线并导出副本。4.1.100空会话确认方法存在，未对真实PCB启动作业。

## [2026-11-22] update | Windows-MCP实测与路由完成证据同步
Windows-MCP 0.8.9经项目stdio白名单控制嘉立创EDA；原板156组件/512 pad-net/104已分配网络映射与离线归档一致，原生ratline=0，MCP标记EDA布线完成。PCB测试副本自动路由停在1%后取消、确认canceled后删除。DRC缓存notChecked，原板无几何修改。

## [2026-11-22] test | 三块开源板视觉挑战
从 RP2040、Feather STM32F405 和 HackRF One 工程生成独立视觉任务。RP2040 空白测试板完成一条程序化圆角板框写入与读回，但没有导入器件/网络，PCB2 与 PCB3 fresh DRC 各报 1 条 Netlist Error。原理图 importChanges 与两种 footprint-only create 均失败并回滚。Feather 和 HackRF 的 EDA 项目导入未获确认。完整逐板提示和失败记录在 Git 忽略文件 local/board-challenges/analysis/test-run-2026-11-22.json。目前三块完整 PCB 均未通过验收。

## [2026-11-22] research | 第一阶段技术研究与架构定型
核对当前 30 工具 MCP catalog、静态解析边界、JLCEDA 运行记录和测试覆盖。研究经典路由/布局方法、KiCad 10、Freerouting 与 2024-2026 AI/自动路由论文，新增 28 条来源登记并形成算法研究页、阶段报告及架构决策。校正 README、AGENTS、架构页和状态页的工具/来源统计。判定完整第二阶段尚未满足进入条件，未开发功能或操作 PCB 几何。

## [2026-11-23] implement | 第二阶段 PCB-IR 与规则体系
建立 vendor-neutral PCB-IR 1.0.0、JLCEDA `.epro2` 与 native JSON netlist adapters、opaque payload preservation、证据化候选 schematic graph、PCB pad-net multiset compare、typed mm geometry、条件化规则引擎和只读 CLI/MCP。真实四层工程 23,857/23,857 有效记录保留；PCB PAD_NET 与 saved native netlist 512/512 一致，SCH↔PCB graph 为 partial。全工程 artifact 和报告仅保存在 ignored `local/pcb-ir/`。没有修改 EDA 工程、测试板或几何。

## [2026-11-23] audit | 第六阶段前置门槛
核对第 3-5 阶段记录、经验检索与 PCB-IR 能力。Pro 4.1.100 的 schematic import 两种调用均失败，独立挑战完整板和算法策略对照均为 0。确认没有具备资格的设计成功样本、经验晋升/降级/回退系统或独立 holdout 集。第六阶段未启动，审计见 `docs/phase-6-report.md`。

## [2026-11-23] verify | 制造导出真实闭环缺陷修正
在登记的隔离四层板副本实测 fresh DRC零违规、ratline零、铺铜读回和原生导出文件结构；修复贴片坐标 `mm` 单位解析，并从既有文件恢复 manifest。PCB-native PAD_NET 与源归档 512/512 匹配。BOM/CPL 均单独通过结构验证，但有20条 CPL 独有记录待判定装配用途。测试 Board 清理后发现孤立 PCB/SCH，修复固定 action 和服务逻辑以检查 Board/PCB/SCH 文档全集。经用户授权，由 EDA UI 删除两个精确孤儿；原 Board/PCB/SCH 保留，克隆文档移除，并由只读项目树及 cleanup action 双重验证。第三阶段未通过，见 `docs/phase-3-report.md`。

## [2026-11-27] implement | G1 自主布局引擎起步
新增KiCad原理图网络解析及与物理Pad逐实例多重集比较，公开挑战SCH/PCB声明映射通过；新增证据化输入builder、探索模式与独立几何verifier。优化器对最新规范化输入生成2个不同候选，不读取参考摆放坐标或走线。独立verifier逐个复核板框、courtyard、边距、孔到孔及异网孔—Pad铜净距，均为0几何违规。孔净距规则使用源文件的0.25 mm值、铜层和网络事实；NPTH不计铜，同Net铜和同一钻孔Pad的环形铜不重复作孔障碍。由于track/via/zone铜对象未进入挑战输入、USB差分/接口访问/热PI约束尚未闭合，两个候选都保留3项hard violation，feasible_count=0，不写入EDA。Python全量回归228项通过、1项跳过；JS固定Action 112项通过，仓库/121来源完整性检查通过。全部挑战输入、候选与回执仅存Git忽略的`local/board-challenges/analysis/`。G1未通过，真实JLCEDA保存/重开和原生DRC仍待完成。进展边界见 `docs/g1-placement-engine.md`。

### 更新 | 2026-11-27
为孔到铜检查加入pad copper layers、Net同网排除和NPTH排除，并优化增量计算；按最新规则生成候选v12，独立几何复核为零违规。两个候选仍因两个未知硬约束组和整体规则未批准而各有3项hard violation。Python全量回归228项通过、1项跳过，JS固定Action 112项通过。当前不写入EDA。

### 更新 | 继续 G1
从KiCad嵌入库类别、pin名称/电气类型、Net拓扑和封装物理特征生成明确标为derived的功能角色候选；RP2040 source input识别controller、serial-memory、clock、power-conversion、供电电容、接口及高速/模拟参与者，18/51命名Net进入derived软优先级。新增30条由实际共享Net推导的soft proximity关系，并用同seed消融验证其改变其中一个候选的5个位姿和relative-distance penalty，另一个候选位姿不变。独立evaluator重算HPWL/weighted HPWL/graph dispersion/occupancy。Pro native SCH对源KiCad graph逐Pin分区比较发现243 endpoint-pair mismatch及103名称差异；Footprint UUID/name为34/34，Pro Device解析0/34。克隆目标固定importChanges(false)，0器件/0 Pad，write-ahead恢复未重放，固定cleanup删除测试clone及derived Board、源PCB/SCH保留。EDA批次适配器要求硬可行候选、Device/Footprint全resolved crosswalk及实测坐标/旋转/层frame。Python全量回归248项通过、1项skip，JS固定Action112项通过；仓库及121条来源检查通过。真实EDA布局、DRC、route和fresh reopen仍未通过，G1保持未通过。

## [2026-11-28] audit | 继续 G1
补跑完整回归，Python 248项通过、1项环境跳过，固定 EDA Action 112项通过，仓库链接和121条来源快照检查通过。发现既有v18候选未绑定输入摘要，因此用同一v18输入经CLI重跑并生成绑定输入哈希的候选，再独立评估两候选。已建模几何违规均为0，但可行候选仍为0。检查捕获的原生网表后，确认全部243组源图/原生分区差异来自多个不同值的自定义全局电源符号合并进一个原生网络。诊断明细仅存忽略目录。下一步验证只改变符号表示、保持逻辑网表一致的KiCad兼容转换，并在隔离Pro工程重导入逐Pin比较。此修复和重导入尚未执行，未写入布局。

### 更新 | JLCEDA 导入兼容性验证
两种离线兼容转换都保留逐器件逐引脚网络记录，并再次通过源SCH与物理Pad声明比较。MCP导入入口两次未识别新暂存ZIP路径，随后从同一已审查DrawingService调用固定导入Action。三次转换包导入均未返回工程身份。每次后以固定账户slug查询确认目标不存在，最后读回 headless CLI 会话为空。原始源包和PCB几何未改动，也未执行布局写入。导入 Action 未返回足够诊断信息解释失败，回执见忽略目录 `local/board-challenges/analysis/rp2040-pro-symbol-compat-v3/import-outcome-audit.json`。

### 更新 | USB 差分对软评分
KiCad规则读取器现在保留netclass pattern，并将唯一匹配的正负pattern映射到精确SCH Net，pair rule另外保存derived映射证据及observed类宽/间距来源。公开挑战中的USB差分对声明与源网表端点及物理Pad映射逐项匹配，线宽0.8 mm、差分间距0.15 mm只作为路由规则事实，不转成阻抗或hard-pass。布局引擎v2增加可调HPWL不平衡软目标，独立评估器重新计算同一指标。same-seed 160步消融里，权重0.25与no-pair baseline逐位姿相同；权重5改变了两套姿态，平均正负网HPWL差从4.60降至0.70 mm，平均weighted HPWL增加3.24 mm。所有候选仍每个3项hard violations，独立核对的已建模几何均为0违规。候选比较回执在忽略目录 `local/board-challenges/analysis/rp2040-placement-verification-v19d-usb-pair-ablation-2026-11-28.json`。不证明布通、阻抗、DRC或制造。

完整回归结果：Python 254项通过、1项环境跳过；固定EDA Action 113项通过；仓库链接/索引、121条来源快照摘要和`git diff --check`均通过。

### 更新 | 铜焊盘原语与接口初始顺序
KiCad自定义Pad提取改为基于filled polygon、circle等铜primitive，而非Pad `(size)`锚点尺寸。Engine v0.3.3对同Pad的多个primitive分别计算包络，候选Pad间距用保守凸包，独立verifier计算primitive之间的精确多边形集间距。连接器优先的初始顺序仍无法在v21/v22输入下完成粗网格放置；v23b复用3 mm初始网格、同seed和160步预算后生成2个候选。独立复核板框/边距、孔距、异网孔-铜、异网Pad铜间距和硬关系均0违规。每个候选仍有3项硬阻断，feasible=0。自定义包围盒修正前的姿态诊断出1和12项Pad clearance冲突，旧证书被废止。验证详见忽略目录 `local/board-challenges/analysis/rp2040-placement-verification-v23b-primitive-clearance-2026-11-28.json`。

## [2026-11-28] verification | G1 v23 full regression
Python 264项通过、1项环境跳过；固定EDA Action 113项通过。`python tools/check_repo.py`无链接/索引错误，来源校验121/121，`git diff --check`通过。完整回执见本地忽略目录v23 verification。

### 更新 | G1 v23b full regression
精确自定义铜primitive变更后重跑全量验证：Python 264项通过、1项环境跳过，固定EDA Action 113项通过，链接/索引检查通过，121/121来源快照摘要通过，diff whitespace检查通过。

### 更新 | v23b custom primitive 最终复核
确认两个USB custom pad的铜由填充多边形和两个circle primitive构成，优化器使用每Pad primitive并集凸包作保守硬间距检查，独立verifier对primitive polygon sets执行间距核验。engine 0.3.3同输入/same seed/160步输出2候选，摘要严格匹配，独立已建模几何违规均0；各候选仍有3项hard blockers，overall rules未签核。Python264项通过、1项环境跳过，固定EDA Action113项通过，链接/索引、121/121来源与diff检查通过。回执 `local/board-challenges/analysis/rp2040-placement-verification-v23b-primitive-clearance-2026-11-28.json`。

### 更新 | 独立参考走线基线比较
新增 `tools/placement_reference_evaluator.py` 作为候选生成后的隔离评估入口。用v23b输入/输出哈希和源SCH/PCB摘要确认目标一致，重复SCH/物理Pad多重集比较并通过后，对51条连接Net匹配参考PCB 313段铜线、28过孔和6铜区。两候选总HPWL各为1058.85/1121.64 mm，参考走线合计1035.53 mm，candidate per-net HPWL高于reference track length的Net分别为22/28。结果只返回opaque Net IDs及聚合长度，不把参考坐标/走线输入optimizer。该结果暴露布局候选与现有路由基线的差距，不是candidate router可布通证明。回执 `local/board-challenges/analysis/rp2040-placement-reference-route-evaluation-v23b-v2-2026-11-28.json`。

### 更新 | v23c/v23d搜索与多目标排序
同一RP2040输入使用seed 23、4候选和每候选800步搜索。v23c最佳weighted HPWL 421.74 mm，total HPWL 1012.79 mm，拥塞代理8.71；之前v23b为493.93 mm、1058.85 mm和3.56。受控v23d只将congestion weight从0.12改为5.0，最佳值为431.53 mm、1012.24 mm和5.80，显示可测得的多目标取舍，但不作为跨板默认参数。`tools/placement_evaluator.py`现在独立重算全部九项软目标，并按硬状态/违规数分层后计算Pareto fronts；单元测试覆盖与拥塞/线长互相取舍的非支配候选和被支配候选。v23c四个候选均非支配，v23d三个候选非支配。两组所有候选独立几何检查均0违规，但硬可行候选仍为0。

参考路由结果仍仅为事后对照。v23c最佳候选HPWL/参考走线长度比0.9780，22/51 Nets的候选HPWL高于参考线长；v23d为0.9775、25/51。不同候选器件位姿下的Net端点与参考路由长度不对应，该比值不证明布通。新增回执保存在忽略目录 `local/board-challenges/analysis/` 的v23c-search/v23d-congestion-weight输入、候选、几何/Pareto及参考路由文件中。

### 更新 | HackRF 层级原理图解析与物理Pad预检
新增项目级KiCad schematic flattener。递归解析Sheet file，按全局label/真实全局电源符号合并跨页网络，父sheet pin与子层级label按UUID/名称对应，local label保持页作用域，`power_out` PWR_FLAG 不参与全局合网。现代及legacy PCB路径提取拆分元件UUID/页UUID。即使courtyard未知，也保留可确认的物理Pad身份和净名，同时保持几何状态unknown；legacy `(net code "name")` 用末尾文本解析Net名称而不把临时net code写入几何摘要。测试覆盖跨页全局合网、本地标签隔离、PWR_FLAG局部、hierarchical sheet pins、路径越界、off-board DNP、缺courtyard时Pad保真和net code解析。

HackRF源SCH经四页解析得到419器件、1358逻辑Pin、379连接Net；电路模型因32个上板引脚缺Net且无显式No-Connect标记而为incomplete。与PCB声明比较，对418个期望上板器件做到实例身份/Footprint/缺失Pad/网络名及Net partition零差异；J3由`on_board=no`排除。全量比较仍失败，板上另有FID1/FID2和17个同Ref mask-only测试点，另有8个无SCH Pin对应的额外且未分配网络的Pad号；437个footprint实例里436个没有可识别courtyard几何。未构造HackRF placement input，也未把参考板位置或走线传给optimizer。预检v2回执 `local/board-challenges/analysis/hackrf-hierarchical-connectivity-preflight-v2-2026-11-28.json`。此结果解除多页层级解析阻塞，但没有完成第二案例布局挑战。

### 更新 | Feather F405 Eagle Pin/Pad/Net 映射
新增EAGLE源适配器读取schematic PinRef、Device.connect gate/pin/pad映射和board signal contactref，不读取board element x/y/rotation或routes。Feather源图解析为121 parts/310 logical pins/59 Nets/252 device-to-pad mappings，58个上板器件全部有Board元素且library/package一致。对映射Pin/Pad的net name与Net partition均为0差异；整板仍有3个board-only元素、14个未映射物理Pad和266个未知courtyard实例；另外13个已映射Pin无Net，也未被EAGLE pin direction声明为NC，所以电路完整性为incomplete。没有生成placement input或候选。最新回执 `local/board-challenges/analysis/feather-f405-eagle-connectivity-preflight-v2-2026-11-28.json`。

补查 `fp-lib-table` 指向的 HackRF legacy `hackrf.mod`，从官方 GitHub raw source 获取并计算 SHA-256/Git blob SHA，记录到 `research/cases/sources.json`。库中包含37个板上 `hackrf:` Footprint 名称，但只含Silk/Fab等旧层图形，无Courtyard几何；不能由此解除Courtyard/器件间距硬约束。`gsg-modules.pretty` 子模块仍缺失，本轮未把 footprint body outline 误标为制造courtyard。

进一步按 HackRF 实际 `gsg-modules:` Footprint 名只拉取6个源模块与其 README/LICENSE。六项中只有DSN1006-2包含一个Courtyard图元，其余五项无Courtyard；源板实例未与该库版图逐项几何复核，未并入placement输入。8个新来源都在 `research/cases/sources.json` 登记，完整子模块仍缺失，未知几何仍保持BLOCKED。

### 更新 | 现存 Pro 项目的源SCH导入闭环复核
在已有headless Pro 4.1.100视觉参考项目中，固定Action成功打开精确Board关联SCH页并只读导出native netlist。与层级解析器输出对比，37个器件和202个逻辑Pin都能按身份匹配，但仍有243个endpoint-pair Net partition mismatch、103个named-Net mismatch，source图51个Net、native 49个；与以前Power符号导入故障一致。PCB固定打开Action未能激活目标板，复查焦点未漂移，未写板几何。网表SHA为 `e225627a...b607670`，MCP返回receipt SHA对应文件首次检查时缺失，本轮按返回的完整身份字段重建并验证SHA吻合，并为回执原子持久化添加单元测试。捕获和比较回执只在忽略目录 `local/eda-snapshots/`、`local/board-challenges/analysis/`。

### 更新 | EAGLE Pin 映射与物理 Pad 几何审计
扩展 `tools/eagle_challenge.py` 对所有上板逻辑Pin审计未联网且无显式 `direction="nc"` 的状态，覆盖无 `Device.connect` Pad 映射的Pin；Device.connect目标Pad必须出现在确切Package定义中，悬空Net pinref与重复Pad映射会失败。Pad信号映射与局部几何分别报告。只把可解析的 `R` 角度写成数值，镜像/旋转组合保持unknown；EAGLE `long`/`offset` 通孔外形不再假定为直径相同的椭圆，层叠按 `layerSetup` 读取，非有限、非正尺寸及未知铜层均不能产出已知几何。15个专项测试通过。Feather v3本地预检仍有13个无Net且无显式NC上板Pin、3个Board-only对象、14个额外Pad号和4个无法精确建模的long通孔Pad，courtyard仍未知；映射Pad Net名与Net分区零差异，整体比较仍fail且未生成布局输入。哈希绑定回执位于忽略目录 `local/board-challenges/analysis/feather-f405-eagle-connectivity-preflight-v3-2026-11-28.json`。

在加入悬空Net pinref完整性检查后重新运行真实源文件，v4回执的源SCH/Board SHA与v3完全一致，0个pinref悬空，0个重复Device Pad映射。Feather的整体比较状态、13个未决上板Pin、4个未知通孔Pad几何、器件/Pad清单差异均与v3一致。详细哈希绑定结果保存在 `local/board-challenges/analysis/feather-f405-eagle-connectivity-preflight-v4-2026-11-28.json`。

### 更新 | 去耦供电 Pad 锚定关系与盲测挑战
布局输入Schema升为1.1，保持读取旧1.0。电容软关系要求原理图存在已连接、与地网不同的供电Pin，并绑定电容和同电源Net上控制器/电源器件的精确物理Pad primitive ID。Placement IR验证Pad属于同一个支持Net，优化器和独立评分器均计算最小Pad中心距。固定seed及搜索预算下的有/无关系消融四组每组均改变32–34个器件位姿，供电Pad距离代理下降6.91–28.35 mm；weighted HPWL变化有升有降，因此仅记录为优化目标生效，未晋升质量结论。v24候选各34器件、几何独立验证0违规，仍0硬可行候选且各保留3项阻断。后置盲评只在候选生成后访问参考走线，51个Net、313段和28孔均映射；最佳候选总HPWL/参考走线长为966.40/1035.53 mm，但22个单网HPWL仍高于对应已布走线，不能作为可布通证据。首个v24输入回执计算的是Windows文本写入前LF序列SHA，而实际文件落盘为CRLF；已追加更正回执，确认候选、独立几何及盲评绑定实际文件SHA。Python全量293通过、1项环境跳过；固定EDA Action 113通过，来源130/130和仓库链接检查通过。EDA未写入，G1仍未完成验收。证据均在 `local/board-challenges/analysis/` 忽略目录，结论见 `docs/g1-placement-engine.md`。

## [2026-11-28] observation | G1 v25/v26 and live target recheck
v25请求16个候选、每个1,600步，但进程与最终/临时结果文件均不可观测。运行对账标记为`interrupted_or_unobserved`，结果未接受且未重跑。v26生成2个候选、每个400步，独立建模几何违规均为0，硬可行候选仍为0；最佳weighted HPWL 480.56 mm、total HPWL 1,052.45 mm。候选生成后的参考评估映射51个Net至313段参考走线和28个过孔，18个Net候选HPWL高于相应参考线长；这不是可布通证明。

在显式项目/文档身份下只读捕获当前Pro 4.1.100 PCB目标：零器件、零物理Pad、顶/底两层信号铜层启用，原生netlist文件815字节。`pcb_eda_inspect`的项目树读取因CLI输出流未及时关闭而返回unsupported，未写入EDA几何。MCP返回的capture receipt文件最初未落盘，本轮按工具返回的身份绑定字段重建，且只有在本地SHA-256与工具报告值完全一致后才保存。网表、capture receipt和组合观察记录均在忽略目录 `local/eda-snapshots/`、`local/board-challenges/analysis/`。目标空白且双层，不能用于当前RP2040布局验收。两组硬约束及整体规则签核仍未解决，G1未通过。

### 更新 | 显式顶层装配策略与 v27 同seed消融
在 `tools/placement_inputs.py` 增加 `apply_single_sided_top_policy()`，以`selected_policy`标识将全部器件放在PCB顶层；仅移除背面装配能力依赖，保留连接器访问/朝向、安装与旋转约束，且不提升总体hard-rule签核。两个测试覆盖未知约束保留、原输入不变和锁定底层姿态拒绝。v27从v26同一hash-bound输入转换，保持两个seed与每候选400步。独立验证确认34个器件全在顶层、两候选建模几何违规0、硬可行候选0且各3项硬阻断。首seed对应v26→v27的weighted HPWL为480.56→470.28 mm、total HPWL为1052.45→960.66 mm。事后参考路由比较映射51个Net、313段和28孔；最佳候选12个单网HPWL仍高于对应参考线长，不能证明可布通。顶层策略是本轮选择的可撤销设计决策，连接器机械、装配/制造签核、叠层下USB阻抗、热与PI仍未知。输入/候选/验证/盲评回执在忽略目录`local/board-challenges/analysis/`，未写EDA。

### 更新 | 原理图显式布局注记与 v29 实验
KiCad SCH 解析新增保留精确文本、注记UUID、来源路径及SHA-256的布局注记输出；层级项目解析会合并各页注记。布局输入构建器从公开挑战原理图中识别3条 proximity 注记，建立两条电容—控制器精确Pin/Pad软关系及两条USB接口电阻—控制器软关系。电容注记按已通过的SCH到物理Pad比较绑定供电Pad组，原有电容供电Pad软关系保留。接口电阻注记没有指定数值阈值，按`max(2 mm, 15%较短板框尺寸)`得到本板7.65 mm软搜索启发式，不能解释成来源硬规则。

初始v28试验合并了同器件对的通用 proximity 与精确供电Pad关系，造成既有Pad组被覆盖。该候选输出保留为superseded诊断。修复后重新构建v29哈希绑定输入，并用两个与v27相同的seed、每个候选400步运行。与v27相比，两个候选分别改动29/32个姿态；weighted HPWL变化为470.28→468.64 mm和516.61→511.93 mm，总HPWL则为960.66→1026.56 mm和1158.92→1160.95 mm。独立检查的建模几何违规均为0，Pareto评估保留两个候选，但硬可行数仍为0且每个候选保留3项硬阻断。事后参考比较映射51个Net、313段走线、28孔；最佳候选总HPWL 1026.56 mm、参考走线长1035.53 mm，仍有19个单网HPWL大于对应参考线长。该代理不证明可布通或整体质量提升。connector安装/方向/旋转限制、USB impedance/routability、thermal/PI及硬规则签核未解除，未写入EDA。全量Python 298项通过/1项环境跳过、固定EDA Action 113项通过，来源130/130、仓库链接/索引和`git diff --check`均通过。输入、候选、独立验证与参考评估回执位于ignored `local/board-challenges/analysis/`，详见`docs/g1-placement-engine.md`。

2026-11-28续接复核：只读检查了已导入RP2040项目内全部5个PCB页。4个有关联SCH的板均为0器件、0物理Pad、仅顶/底信号层；另1个有34个器件但无关联SCH，首批8个Pad的Net字段为空。非空参考板的EDA网表导出返回SHA/大小，但网表与捕获回执均未出现在当前仓库，因此不作为持久化证据。焦点已恢复到原空白页，本轮没有写入几何。扫描回执位于ignored `local/board-challenges/analysis/rp2040-live-target-scan-2026-11-28.json`。G1仍未通过，Pro原理图网络比较和硬约束阻断未解除。

2026-11-28续接：固定只读环境动作确认 JLCEDA Pro 4.1.100 和原 RP2040 参考会话可见，但项目树组合观察在 CLI 输出流处超时，loopback bridge 不可用。启动已安装程序未产生独立窗口；现有窗口最小化后未再作 UI 操作。没有获得空白 CLI 会话，未导入工程或写入 EDA。Python 298项通过/1项环境跳过，固定 EDA Action 113项通过，来源快照130/130、仓库链接/索引检查及`git diff --check`通过。回执位于ignored `local/board-challenges/analysis/rp2040-pro-session-recheck-2026-11-28.json`。

复核RP2040案例包随附的一页PDF，标题为原理图/BOM。页面标注四个NPTH孔及`FD2.75mm`、`SM3.15mm`、`KO6mm`，但无孔中心相对机械基准尺寸，亦无USB插入空间或连接器边缘朝向图。`KO6mm`缺少图例，保持未解释。此PDF不能解除安装或接口约束；SHA绑定复核记录在ignored `local/board-challenges/analysis/rp2040-pdf-mechanical-review-2026-11-28.json`。

### 更新 | 官方 CLI 空白会话复核
本机 JLCEDA Pro CLI 帮助实测版本4.1.100，并明确支持`open --headless true`创建无项目会话。固定只读环境动作回读 Pro 版本及空焦点；项目树 action 仍在 CLI 输出流处超时，loopback bridge 不可达。新会话已保留供本任务续做。RP2040公开兼容包和MIT许可已只读核对，但没有上传或创建账户工程，未执行EDA写入。回执`local/board-challenges/analysis/rp2040-pro-session-recheck-2026-11-28-cli-open.json`。

## [2026-11-28] source review | Amphenol J1 mechanical drawing
按 RP2040 BOM 核实 J1 为 Amphenol 10103594-0001LF，取得并缩图审阅该料号的 Amphenol/FCI Rev A 机械图。信号端子节距、宽度和长度分别为0.65、0.40和1.75 mm，与哈希绑定 v29 placement 输入的 J1 信号Pad一致。图纸给出`PCB END`基准，但没有完整插头插入/机壳净空、整体板级朝向选择、安装孔的机壳基准或元件旋转批准；不更新 unknown hard constraint 状态。来源元数据登记于`research/cases/sources.json`，本地快照SHA-256为`e119d95457dcdcda632b90b3be38ee6ec44b97191be37b54b5b56745e4d5611e`。v29仍为0个硬可行候选，未进行账户导入和EDA写入。

## [2026-11-28] observation | authorized RP2040 Pro import
用户授权后，把公开兼容包导入到新的持久Pro账户项目。只读树检查确认Board关联PCB和SCH页。实时PCB模型为34器件、215个物理Pad，物理Pad的Net字段全部为空；原生PCB网表有202个Pin条目且Net字段同样全部为空。原生SCH为37个器件、202个Pin和51个命名网络；实时SCH页包含242个Pin对象及1个显式No-Connect。独立比较失败，报告3个缺失器件、214个物理Pad-Net不匹配、37个库绑定异常；Footprint UUID 34/34可解析，Device UUID 0/34可解析。两边的PCB声明都没有Net不能作为连接通过。拓扑快照不保存坐标，完整比较和捕获摘要只存ignored `local/board-challenges/analysis/`。没有写候选位姿、运行DRC或路由，也未执行保存/重开验证。比较未通过前不创建或写入独立布局Board；v29候选仍各有3个硬约束阻断。详见`docs/g1-placement-engine.md`。


## [2026-11-28] observation | recovered RP2040 Pro layout Board import
已授权导入的公开兼容包工程中，恢复到的独立Board与SCH连接指纹匹配37器件/202 Pin。初始化该空目标的持久化固定Action调用精确SCH UUID后，pcb_Document.importChanges 返回false，组件读回仍为0；回执禁止重试。只读复核再次确认源Board关联保持，目标PCB网表仍为815字节空声明，物理Pad仍为0，PCB文档源哈希不变。固定日志搜索未命中预设导入关键词，不能据此断言无诊断。依据现有固定Action测试要求，未执行备用导入调用。无候选位姿、DRC或路由写入。回执位于ignored local/drawing/board-creations/dfccff6baf594accad584a3ea93eab20.resume-61f3cbccc20b429e8444eaf35ebf63c7.result.json；只读读回与捕获见ignored local/eda-snapshots/rp2040-g1-recovered-layout-board-post-import-readback-2026-11-28.json、rp2040-g1-recovered-layout-board-capture-2026-11-28.json。全量Python 302项通过/1项环境跳过，固定Action 114项通过，来源131/131及仓库链接/索引检查通过。


## [2026-11-28] implementation | hash-bound placement experiment records

新增 `tools/placement_experiments.py`，将布局实验保存为不可覆盖的本地JSON记录。记录器校验标准化输入、候选集、独立评估、可选盲评的SHA-256，并核对候选ID、可行数量及硬约束门槛；只导出随机种子、迭代数、标量参数/目标、独立评分和失败原因，不保存位姿。新增列表命令供后续检索。v29显式原理图注记实验登记到ignored `local/board-challenges/analysis/rp2040-placement-experiment-v29-explicit-schematic-notes-2026-11-28.json`。两个候选的独立几何违规均为0，但源硬规则未签核、两个未知硬约束、硬可行数为0，所以记录器拒绝晋升任何软经验，且不推断跨案例规律。4项专项测试通过。该机制没有解决Pro导入失败，也未执行EDA写入；G1未通过。

追加证据审计与复核：旧文件`rp2040-placement-verification-v27-top-only-search2-400-2026-11-28.json`确为`exploratory_only`，其中`geometry`和`quality`为空。2026-11-29用新入口从同一输入和候选的原始字节重算v27，独立几何违规0、所有9项目标重算完成，硬规则仍未签核且2项约束未知。新回执`local/board-challenges/analysis/rp2040-placement-verification-v27-top-only-search2-400-reverified-2026-11-29.json`的SHA-256为`0723b04f44af524b3c7637a5027e9c23d10a9188c656aa4b90133aaf1743b4bc`。因此v27有独立几何/质量结果可供比较，但仍不可晋升为硬可行经验。

后续差异审计确认v29输入遗漏v27中的USB差分对和0.15 mm异网Pad间距，不可用于受控归因。v30从完整v27输入只添加四条原理图注记关系及派生problem ID。新增Engine 0.3.5初始放置关系代价后，v31/v32在weight 5、同seed、同400步预算下运行。独立配对评估记录于ignored `local/board-challenges/analysis/rp2040-placement-paired-evaluation-v31-v32-relation-weight5-revalidated-2026-11-29.json`。注记关系距离均下降、候选姿态变化23和32个器件，已建模几何违规仍为0；HPWL、拥塞、差分对长度不平衡等目标存在权衡，硬可行数0。没有晋升经验或写入EDA。

weight 1.0配对v33/v34同为2候选×400步。两seed改变32/31个component pose，四条注记关系在两组中共8项距离评估里7项下降、1项增加0.337 mm；独立几何违规0、硬可行0。其他多目标指标按seed出现取舍，结果只支持此板的软目标敏感性分析。weight 0.2引擎v0.3.5配对结果两seed均位姿不变。实验输出记录effective optimizer defaults；权重实验均未晋升为全局经验。证据为ignored `local/board-challenges/analysis/rp2040-placement-paired-evaluation-v33-v34-relation-weight1-2026-11-29.json`及`rp2040-placement-paired-evaluation-v27-v30-relation-weight-default-resolved-config-2026-11-29.json`。

weight 1.0的v33/v34候选也完成只在生成后读取参考板的route统计，51网/313段/28孔映射。seed20365858的HPWL/reference比例从0.9776降至0.9377，HPWL高于对应参考线长的Net从16降至15；seed20261129比例1.1723变为1.1732，超出Net数30降至29。方向混合，均不表示能布通。完整回执`rp2040-placement-reference-route-evaluation-v33-top-only-relation-weight1-2026-11-29.json`与`rp2040-placement-reference-route-evaluation-v34-paired-notes-relation-weight1-2026-11-29.json`。

新增relation weight 1→5同输入配对评估，v34与v32只在优化器的relation_weight上不同。一个seed的HPWL/关系代价权衡偏向权重5，另一个seed偏向权重1，且权重5下部分注记距离变差。独立几何两组均通过，硬可行均0，不晋升全局参数。验证回执`local/board-challenges/analysis/rp2040-placement-parameter-pair-v34-v32-relation-weight1-to-5-validated-2026-11-29.json`。

本轮全量验证：Python 323项通过/1项环境相关跳过，固定EDA Action 115项通过，来源131/131、仓库链接/索引错误0，`git diff --check`通过。

## [2026-11-29] source | OpenEMG dual-board Pro archive

固定到 OpenEMG upstream commit `ac3a4a088102b794021170175038ea88257a282c`，登记硬件 CERN-OHL-S-2.0 许可、项目 README、AFE 双板说明、机械说明及 `.epro2` Git blob/SHA receipt。源归档 CRC 正常。Epro2 parser 修复后识别2块PCB、9页SCH、296 Device与231 Footprint；历史中2729条 bare-empty PAD_NET/其它记录折叠为1条摘要警告。Epro2→PCB-IR仍有1541条缺父Component的 PAD_NET结构错误。KiCad转换版 mainboard/AFE 均SCH incomplete，分别37/16个缺Net或NC pin；AFE有150项courtyard unknown和7393个Net差异，未构造布局输入或生成候选。静态回执`local/board-challenges/analysis/openemg-v001-dualboard-preflight-v2-2026-11-29.json`。

## [2026-11-29] implementation | active Footprint PAD and explicit NC reconciliation

OpenEMG调查确认，Epro2 PCB PAD_NET composite ID中的Pad ID `e3`等与当前实例引用的 Footprint PAD primitive ID 不同。通过 exact active Footprint UUID/PAD ID复核，主板1,359条原始PAD_NET里429条匹配当前Footprint PAD，另930条为无网且已从当前物理Pad模型标为stale；AFE原始2,628条里561条匹配当前Footprint PAD，另2,067条为无网stale。没有不匹配的非空网络记录。原始PAD_NET仍完整保留在raw/evidence/native payload，active/stale划分含精确原因。缺失PAD_NET逻辑号时从完全相同Footprint PAD ID取PAD `num`，身份不做模糊猜测。

PCB-IR端点通过相同 PAD primitive ID获得逻辑号。进一步发现主板 J401 Pin 3 的Symbol pin ATTR为`NO_CONNECT=yes`，且J401当前Footprint只有Pad 1和2；新IR保留显式NC及来源ATTR证据，不要求NC拥有物理Pad。NC Pin若同时连接wire/label或与另一Pin共锚点仍报错，普通未映射Pin也仍结构失败。专项NC回归4项通过。

固定源归档重跑后，PCB-IR结构错误0、源/保留记录72,649/72,649、native docs 824、opaque records 40,309。主板和AFE active pad匹配429/429与561/561。主板Schematic/PCB compare partial：10个缺失key、299个pairwise partition冲突、55个未决Pin；AFE partial：23个含糊key、674个pairwise partition冲突、16个未决Pin。两板semantic coverage仍unknown，AFE未获得布局输入。回执`local/board-challenges/analysis/openemg-v001-dualboard-padnet-reconciled-preflight-v5-2026-11-29.json`绑定归档SHA、上游commit、Pin-Net对照、IR完整性和实现源码SHA。

新建只读模式的本地公开EPRO2导入适配器：输入必须使用registered source ID，匹配sources snapshot SHA、commit、Git blob、archive SHA、CRC与路径边界；导入目标按归档SHA命名，写在`local/drawing/public-projects/`且使用offline-only native `importProjectByProjectFile`，不上传账户。blank Pro headless session当前为online，首次请求在本地client校验阶段退出，第二次由固定action在读取归档前以half-offline/offline条件拒绝，回执为`precondition_failed_no_project_created`且目标目录不存在。未访问原RP2040失败Board、未改任何EDA几何；切换Pro session模式仍需用户授权GUI操作。


## [2026-11-29] implementation | persistent guard for recovered Board import

对精确Pro headless会话执行固定只读状态和连通性读取。项目树仍确认 source Board/SCH 关联不变，焦点恢复目标仍为0组件/0物理Pad；新捕获的native PCB netlist仍为815字节且SHA-256与此前空网表一致。工具返回的本轮capture-receipt文件路径未在仓库磁盘出现，故只复用已存在、哈希验证相同的内容寻址netlist，并将新回执缺失记为未持久化。没有EDA几何写入。

审计发现旧 `associate_reference_layout_board.js` 在一次显式 `importChanges(layout_schematic_uuid, true)` 返回false后会再调用 `importChanges(undefined, true)`；其 `DrawingService`入口也没有对相同PCB的持久化一次性保护。已移除旧动作回退调用，为服务入口添加精确 target 的attempt/result文件、先检索既有 `resume-*`失败回执并拒绝复用，且把未知结果和失败结果持久化为不可重放状态。新增JS测试确认false后只发生一次导入调用，新增两项Python测试覆盖既有失败回执前置阻断和服务调用失败后的持久化防重放。当前RP2040目标在任何新调用前都会被旧`retry_allowed:false`回执阻断。MCP当前不暴露固定导入诊断动作，导入原因仍为unknown，G1仍未通过。

随后将现有`inspect_import_diagnostics.js`固定动作暴露为只读MCP工具`pcb_eda_import_diagnostics`。包装层先读取并核对活动项目UUID，再以空参数调用固定查询动作；目录和工具参数均不接受自由搜索词。新增测试覆盖精确项目门控、无自由搜索词及MCP配置/目录一致性。通过更新后的本地dispatcher对当前项目查询六个固定词，0条命中；这不证明没有其它导入诊断。活动桌面MCP进程不热加载新入口，需下次加载仓库插件后可直接调用。证据`local/board-challenges/analysis/rp2040-g1-import-diagnostic-recheck-v2-2026-11-29.json`。

用当前持久化`retry_allowed:false`回执和精确目标参数直接检查新适配器入口。将底层`invoke_script`替换为调用即失败的sentinel后，前置保护先返回“attempt already consumed”，调用次数0。回执`local/board-challenges/analysis/rp2040-g1-retry-guard-live-preflight-2026-11-29.json`绑定目标失败回执SHA、DrawingService和固定action源码SHA。这是服务层防重放验证，不是新的EDA导入尝试。

## [2026-11-29] verification | authorized RP2040 Pro project continuation

用户授权后，使用固定 Pro KiCad 导入动作将公开兼容包上传至新建账户工程。只读项目树确认导入源 Board、PCB 与 SCH 页相关联。SCH原生网表包含37器件和202 Pin；源PCB读回34器件、215个物理Pad且Pad-Net字段均为空，不能作为布局输入。

在同一新工程中尝试固定的新布局Board工作流。独立SCH副本的连接指纹与源SCH相同，覆盖37器件/202 Pin。Action未返回完整器件导入和初始保存检查点，transport状态为`unsupported`。写前项目清单及只读恢复识别了新增Board/PCB/SCH；新增PCB仍为0器件、0物理Pad和815字节空声明网表。内容寻址的配对实时模型确认源PCB为34器件/215物理Pad且215个Pad的Net字段均为空，并确认新目标为0器件/0 Pad。原始Board仍保留。六个固定日志词未匹配，原因未确定。没有重复导入，没有候选位姿、DRC或路由写入。证据仅存ignored `local/drawing/references/`、`local/drawing/board-creations/`、`local/eda-snapshots/`及`local/board-challenges/analysis/rp2040-g1-public-v3-live-board-models-2026-11-29.json`，完整边界见`docs/g1-placement-engine.md`。

OpenEMG preflight v4修正了先前按文件名字典序呈现的尝试顺序。基于已保存attempt文件时间，路径预检拒绝发生于Pro调用之前，随后Pro才以online模式拒绝本地EPRJ3导入。v2/v3保留为历史回执，新顺序见ignored `local/board-challenges/analysis/openemg-v001-dualboard-preflight-v4-2026-11-29.json`。该修正未改变OpenEMG的本地导入结果或创建工程。

续接后全量回归通过331项Python测试、1项环境相关跳过、116项固定EDA Action测试、136/136来源快照哈希和仓库链接/索引检查；`git diff --check`通过。G1仍无硬可行候选，也没有真实EDA布局写入。

## [2026-11-29] diagnosis | broadened Pro import log query

固定只读诊断词扩为10项，仍在核验精确RP2040账户项目后执行。日志返回两条项目导入成功和打开工程的信息事件，没有`importChanges`或原理图导入错误记录。结果只缩小可见日志范围，不能解释新PCB为何保持空白。回执为ignored `local/board-challenges/analysis/rp2040-g1-public-v3-pro-import-diagnostics-v2-2026-11-29.json`。固定Action回归测试63项通过。

重新核验RP2040单页PDF的SHA和上一轮渲染缩略图SHA。PDF文字含四个安装孔标记，但没有孔中心尺寸、机械基准、USB插入净空或连接器边缘朝向。两个JPEG预览均显示原理图/BOM页。没有将参考PCB坐标用于布局输入，也没有修改硬约束签核状态。回执为ignored `local/board-challenges/analysis/rp2040-mechanical-source-review-v2-2026-11-29.json`。

## [2026-11-29] implementation | sourced PCB copper-edge hard gate

KiCad项目对`min_copper_edge_clearance=0.3 mm`有明确设置。审计发现旧Placement IR把`edge_clearance_mm`应用于封装Courtyard，但求解器硬违规和独立verifier没有将铜焊盘实体纳入同一条铜到板边距离。新增`minimum_copper_edge_clearance_mm`来源字段、求解器完整/增量检查及独立核验；若来源缺值，输入builder会把它记为unknown，不会默认通过。增加测试覆盖超界、精确边界、增量一致性、独立复核和KiCad字段传播。

从原始v33/v34分别只添加该来源硬规则得到v35/v36，并运行相同seed/迭代配置。四个候选的pads-to-Edge.Cuts违规均为0；候选姿态SHA与之前候选逐项相同，独立质量结果相同。随后将求解器与独立verifier边界距离从只看Pad顶点扩充为所有Pad/Edge边段的最短距离，以覆盖凹角附近“板边顶点到Pad边段内部”的最近点，并新增双实现回归。更新后的独立复核回执为`rp2040-placement-verification-v35-top-only-copper-edge-reverified-2026-11-29.json`和v36对应文件，汇总审计为`rp2040-placement-copper-edge-rule-audit-v35-v36-reverified-2026-11-29.json`。3项阻断/候选和0硬可行数未变，未写EDA。此硬规则只覆盖已建模焊盘铜，不覆盖目标板走线/过孔/铜区。

本轮扩展只读Pro日志查询到10个固定词，新增两条记录说明公开工程导入成功且后来被打开。没有找到`importChanges`或原理图导入失败事件。日志结果和前后边界保存在`rp2040-g1-public-v3-pro-import-diagnostics-v2-2026-11-29.json`。

## [2026-11-29] verification | copper-edge hard gate and exact-target diagnostics

在Diagnostics固定动作的词表中加入当前账户工程、空PCB和复制SCH的UUID。精确核验活动Project和Board关联后运行只读搜索，仍只匹配公开Project导入成功及随后打开的两条日志。该搜索没有定位SCH→PCB导入原因。回执`local/board-challenges/analysis/rp2040-g1-public-v3-pro-import-diagnostics-v3-2026-11-29.json`绑定工程库存哈希、对象UUID和固定Action SHA。

完整回归通过343项Python测试、1项环境相关跳过、116项固定EDA Action测试、来源快照136/136、仓库链接/索引检查和`git diff --check`。凸/凹板边与Pad边段最近点回归均通过。

## [2026-11-29] implementation | OpenEMG active PAD_NET reconciliation

在确认证据中发现`.epro2`把PCB pad associations分为当前Footprint PAD instance IDs与数量更大的历史 PAD_NET child IDs。修正后的parser按exact active COMPONENT/Footprint/PAD ID关联；只把未匹配的空网PAD_NET归为stale且保留原记录、哈希和原因。非空且未匹配的网络仍留在 active 路径并会使IR失败。对缺pad number的PAD_NET按exact current footprint pad ID读回逻辑编号。原生档案的72,649条记录仍全部保留。

OpenEMG 6层mainboard原始 PAD_NET1359条，active current-footprint pad429条、stale empty930条；4层AFE原始2628条，active561条、stale empty2067条；非空但未匹配记录0。PCB-IR由1,541 structural errors降为0，转换源记录/保留记录72,649/72,649。发现mainboard一个遗漏footprint pad是源SYMBOL `J401` Pin 3的明确`NO_CONNECT=yes`，且footprint只有1、2号Pad；IR保留NC和ATTR证据，要求未连接NC，普通missing pad仍失败。NC回归包括明确NC放行、无NC拒绝、NC却接wire时拒绝。

结构正确不等于可摆放。双板SCH/PCB比较均partial。AFE有16 unresolved schematic pins、23 ambiguous keys和674 pairwise partition conflicts；mainboard有55 unresolved pins、10 missing keys和299 partition conflicts。Opaque native records 40,309，semantic coverage仍unknown，未构建任何布局输入或候选。续存回执v7补充源NC Symbol/ATTR哈希、Pin实例号和物理Footprint Pad号码，绑定当前parser/adapter/IR源码SHA，路径为ignored `local/board-challenges/analysis/openemg-v001-dualboard-padnet-reconciled-preflight-v7-2026-11-29.json`，v2-v6保持为历史回执。G1仍未通过。

OpenEMG适配修复后完整回归通过343项Python测试、1项环境相关skip、116项固定EDA Action测试、sources 136/136、仓库链接/索引0错误及`git diff --check`。

随后对AFE冲突继续分解。150个单引用组件的Unique ID/Device UUID全部一致，36个instance Footprint override中35个与SCH所选库Footprint同标题、pad编号集合相同，但实例几何不同。522个可比较Pin键中387个具有唯一网名，发现6个直接别名/PCB Net差异：C7.1/.2、R4.1、R5.2、FPC1.29、FPC3.29；另外135个可比较键属于无唯一别名的derived net。net分区的674个pairwise冲突依照现有数据可分类为265个SCH同网/PCB分网和409个SCH分网/PCB并网。证据v4保存在`local/board-challenges/analysis/openemg-afe-net-partition-identity-audit-v4-2026-11-29.json`，没有裁定修正哪一边或生成布局输入。

AFE进一步拆解674个pairwise conflict：265对是原理图同一net被PCB拆成不同nets，409对是原理图不同nets在PCB合并。所有150个同引用实例的Unique ID及Device UUID一致，Footprint UUID有36个instance override，35个override标题/Pad编号集合相同但36个实际pad primitive geometry有变化。另有6个具唯一网名的Pin键直接不同：C7.1/.2、R4.1、R5.2、FPC1.29、FPC3.29。无法用reference/Device误配解释，且没有Device library内部Pin-to-Pad map来判断source net差异应否按实例Pad纠正。v4审计绑定source SHA，保存在ignored `local/board-challenges/analysis/openemg-afe-net-partition-identity-audit-v4-2026-11-29.json`，AFE仍不具布局输入资格。

v6 pairwise sensitivity审计从同一 archive SHA和schema comparer predicates重算。674冲突中，split=265/merge=409；剔除6个明确网名不一致的Pin key后为272（split=1/merge=271）；剔除21个单端、无网名SCH key后为594。该去键只用于影响度诊断，不是网络修复。AFE详细diff仍 partial，缺Device pin-pad crosswalk，未写布局。v6回执为ignored `local/board-challenges/analysis/openemg-afe-net-partition-attribution-v6-2026-11-29.json`。

Pro doctor在线可连接，但当前CLI session list为空。官方`open --headless true`返回exit 3并报告command space not ready，loopback bridge health不可达。未尝试操作现存GUI窗口或其工程，因为本项目`AGENTS.md`要求控制目标UI前取得用户明确授权。

## [2026-11-29] implementation | source-bound USB endpoint relations

从 Raspberry Pi 官方 RP2040 硬件设计指南抽取芯片专属布局建议。指南对 USB 90 Ω 估值限制为1 mm板、0.8 mm线宽、0.15 mm线距和连续地参考，未将其移植为四层候选的硬规则。原理图中 R3/R4 “靠近 RP2040”的 note 与拓扑确认的 27 Ω 两端网络一致后，输入构建器自动将软关系绑定至电阻芯片侧 Pad 和 RP2040 USB_DP/USB_DM 精确 Pad；拓扑或Pad身份不唯一时回退为组件中心软关系，不生成硬约束。

通过标准输入构建器生成 v40、2候选×400步，同 seed 中心距对照。一个 seed 变动5个器件位姿，另一个不变；两组均独立几何违规0、全局硬可行0。HPWL代理近乎不变，USB pair imbalance 小幅改善，其中一个seed的R4端点距离增加0.392 mm。实验登记为`recorded_no_promotion`。参考板比较仅在候选之后运行，映射51 Nets、313段和28孔，不证明布通。固定EDA会话与online状态本轮未就绪，未写入PCB。

专项验证：standard builder来源比较34器件/202逻辑Pin/219物理Pad，Net声明差异0；Python全量回归358通过/1环境跳过，JS EDA Action 116通过，sources 138/138及仓库链接检查通过。

## [2026-11-29] implementation | normal-builder USB Pad relations

The official Raspberry Pi RP2040 guide and S1 BOM are registered as source snapshots. `build_kicad_placement_input()` now automatically turns the exact R3/R4-to-RP2040 schematic note into MCU-side resistor Pad to USB_DP/USB_DM controller Pad soft relations when the topology is unique. The v40 source comparison passed for 34 PCB components, 202 logical Pins, and 219 physical Pad instances with zero declaration issues. A same-seed, 400-step center-distance control changed five poses for seed 20261129 and none for seed 20365858. Both treatment candidates have zero modeled geometry violations, yet no candidate is globally hard-feasible. Total HPWL rose 0.712 mm on the changed seed and was unchanged on the other. R4 Pad distance increased 0.392 mm. The pair evaluator and experiment recorder therefore keep `recorded_no_promotion`. The held-out comparison maps 51 Nets, 313 segments, and 28 vias after generation. No routing or EDA layout is inferred.

## [2026-11-29] verification | RP2040 official guide and normal USB Pad-relation builder

Added the Raspberry Pi RP2040 Hardware Design Guide as a source snapshot and reviewed the power/USB/crystal pages in a six-page contact sheet. Its USB 90 ohm example is restricted to the 1 mm two-layer reference, 0.8 mm traces, 0.15 mm spacing and uninterrupted ground. No four-layer impedance hard rule was taken from it. The source guide and S1 BOM are registered with SHA-256.

The standard placement-input builder now follows the explicit R3/R4 proximity note through unique RP2040 USB_DP/USB_DM Pins, the series resistor's MCU-side connected Net and the external USB connector. It emits soft exact Pad-group relations when that topology and Pad mapping are unique. The USB source Net identity, two endpoint component references, note UUID and schematic SHA are retained. No numeric distance is inferred. Ambiguous topologies keep the existing generic soft relation. Regression verifies normal input construction, physical Pad bindings and rejection of unsupported Net endpoints.

The standard builder regenerated the 34-component/51-Net RP2040 problem and rechecked 34 PCB components, 202 logical Pin numbers and 219 physical Pads with zero comparison issues. A two-seed 400-iteration comparison with component-center notes changed five poses for one seed and none for the other. Modeled geometry violations stayed zero and hard-feasible count stayed zero. The changed candidate's total HPWL rose 0.712 mm, and one R4 endpoint distance grew 0.392 mm. Experiment disposition is `recorded_no_promotion`; no EDA write occurred. Reference-route metrics are post-generation only.

Validation passed 359 Python tests with one environment-dependent skip, 116 fixed EDA Action tests, 138/138 local source snapshots, zero repository link/index errors and `git diff --check`. Official CLI recheck still has no session and reports `connected=false`.

## [2026-11-29] experiment | USB endpoint relation-weight sensitivity

Normalized placement schema 1.3 adds a relation-specific positive weight for soft near relations, defaulting to 1 for older/current inputs. Scoring, greedy initialization and simulated annealing use the same per-relation objective multiplier; hard gates remain separate. The standard RP2040 builder input was paired against a treatment changing only the R3/R4 chip-side USB Pad relation weights from 1 to 3. Two seeds at 400 steps changed 27/26 component poses. Exact R3/R4 controller-pad distances all decreased by 0.51–16.54 mm. Weighted HPWL rose 51.66/38.02 mm and coarse congestion rose 7.41/5.64. Differential-pair imbalance changed in both directions. Independent modeled geometry had 0 violations; global feasible candidates remained 0. Post-generation reference comparison mapped 51 Nets, 313 segments, 28 vias and did not establish routability. Experiment disposition is `recorded_no_promotion`; evidence is `rp2040-placement-paired-usb-endpoint-weight1-vs3-v40-v42-2026-11-29.json` and `rp2040-placement-experiment-usb-endpoint-relation-weight3-v42-2026-11-29.json`.

## [2026-11-29] experiment | relation-specific USB Pad objective weight

Placement schema 1.3 adds `objective_weight` on soft near relations, defaults to 1, and applies the same positive multiplier in initial placement, annealing and independent quality recomputation. A controlled RP2040 pair raises only the exact R3/R4-to-USB_DP/DM Pad-note relations from weight 1 to 3; other 23 relations and hard gates remain unchanged. Both seeds lower all four measured USB Pad distances, while weighted HPWL rises 51.66/12.26 mm and congestion rises 7.41/0.59. Independent modeled geometry has zero violations, but hard-feasible count remains zero. The held-out route comparison remains post-generation only. This weight is a single-board experiment and was not promoted. Receipt `rp2040-placement-parameter-pair-usb-pad-relation-weight1-vs3-v40-v42-2026-11-29.json`; experiment `rp2040-placement-experiment-usb-endpoint-relation-weight3-v42-2026-11-29.json`.

Current regression passed 362 Python tests with one environment skip, 116 fixed EDA Action tests, 138/138 sources and repository link/index check.

## [2026-11-29] verification | schema 1.3 relation weights

Full validation after adding per-relation weight support passed 363 Python tests with one environment-dependent skip, 116 fixed EDA Action tests, 138/138 source snapshots, zero repository link/index errors and `git diff --check`. Legacy schema 1.2 relation inputs default to weight 1.

## [2026-11-29] verification | resumed RP2040 Pro state and connector source scope

The already activated Pro 4.1.100 user session remains alive. The imported public-project schematic passed an exact source comparison across 37 components, 202 logical pins and 51 Nets, with zero missing/extra pins, net-partition differences, net-name differences or No-Connect differences. The source PCB still has physical pads with blank Net declarations, the recovered layout PCB is empty, and that exact layout-board schematic-import attempt is non-retryable. No placement write, DRC, save or fresh-session reopen occurred.

The desktop remains locked. The MCP project-import action rejected the known workspace ZIP during local path validation, while the same path passes the workspace-local `DrawingService.safe` preflight. The request ended before slug lookup or upload and created no project. The 20 registered placement experiments contain 40 candidate runs and zero eligible candidates. Samtec product pages were captured only to cross-check BOM part identity. The associated series specification prohibits engineering/manufacturing project use without written consent, so none of its dimensions or mating data entered placement rules. The board-side Pad/courtyard audit continues to use the MIT-licensed source KiCad file. Full regression passed 363 Python tests with one environment-dependent skip, 116 fixed EDA Action tests, 141/141 source snapshots, zero repository link/index errors and `git diff --check`.

## [2026-11-30] verification | fresh read-only EDA target and v43 eight-seed set

A fixed read-only action confirmed the exact registered public-project session on JLCEDA Pro 4.1.100. The layout PCB still has zero components, zero physical Pads, and only Top and Bottom signal layers enabled. The latest 815-byte native PCB netlist confirms the empty target. The previously failed schematic import remains non-retryable. No board geometry was changed, and no candidate was written.

Generated eight exploratory v43 candidates using the existing verified 34-component/51-Net source input, with only optimizer candidate count, iterations and seed changed. Each candidate has three hard-gate violations from the unverified hard-rule pack and two unknown constraint groups. Independent checks found zero violations in modeled geometry classes for all eight. The independent objective evaluator reports seven Pareto candidates. A post-generation reference evaluator mapped all 51 Nets to 313 routed source segments and 28 vias with no unmatched copper primitives. Aggregate candidate HPWL/reference-track-length ratios range from 0.802 to 1.121, and 15–32 Nets per candidate exceed the corresponding reference track length. This remains a placement proxy and does not establish route feasibility. The experiment is recorded as `recorded_no_promotion`; source inputs, poses, and full route detail remain under ignored `local/board-challenges/analysis/`.

An exact native Device/Symbol/Footprint library crosswalk remains absent. The current system-library search and Device-package probes did not resolve it, so the isolated BETA Device-creation action was not invoked. The project-library creation request schema now requires exact symbol and footprint lookup-library identities. Its reviewed action uses the documented Symbol and Footprint-array association form and tests a multi-footprint result. The manifest and MCP tool catalog now expose matching Device probe, exact-name search and isolated creation entries. These code changes do not establish runtime Pin-to-Pad mapping.

A further fixed read-only library binding pass on the exact source PCB resolved 34/34 requested Footprints, 0/34 Devices, and 0/34 requested Footprints as bound to their source Devices. The pass reads Device/Footprint library records only. It did not capture or supply placed component coordinates to the optimizer. Its local receipt is `local/board-challenges/analysis/rp2040-live-source-library-binding-recheck-2026-11-30.json`. The headless focus was returned to the blank layout PCB with a fixed open action. No geometry changed.

## [2026-11-30] verification | full regression after catalog and association fix

Python regression passed 369 tests with one environment-dependent skip. JavaScript fixed EDA Action suites passed 120 tests. `tools/check_repo.py` reports zero link/index errors, local source verification passes 143/143 snapshot hashes, and `git diff --check` is clean. G1 remains incomplete with zero hard-feasible candidates and no EDA placement/save/reopen evidence.

## [2026-11-30] experiment | equal-budget optimizer search depth v44

The v44 exploratory input keeps the v43 challenge source, geometry, soft objectives, hard-rule status and unknown constraints. It changes the optimizer budget allocation from eight candidates at 400 iterations to four candidates at 800 iterations, keeping the total at 3,200. Four v44 seeds match the first four v43 candidate seeds. For every matched seed, weighted HPWL, total HPWL, soft-relation excess distance and the post-generation candidate-HPWL/reference-route proxy ratio improve. The congestion proxy improves on two seeds and worsens on two. All four independently pass the modeled geometry checks, while each retains three hard-gate violations and the v44 set has zero feasible candidates. The v44 reference evaluator again maps 51 Nets to 313 route segments and 28 vias. No route feasibility is inferred. The paired metrics receipt is `local/board-challenges/analysis/rp2040-placement-equal-budget-paired-comparison-v43-v44-2026-11-30.json`. The experiment recorder disposition remains `recorded_no_promotion`.

## [2026-11-30] experiment | coarse congestion weight sensitivity v45

The v45 treatment raises only `congestion_weight` from its 0.12 baseline to 0.48, using the same first four candidate seeds and a matched 1,600-step budget. Two seeds change 26 and 18 component poses, while the other two retain their v43 candidate poses. The coarse congestion score is exactly unchanged on all four seeds. Candidate HPWL and relation objectives change only slightly. The held-out reference proxy improves slightly on the two changed seeds and is unchanged on the other two. All candidates independently pass modeled geometry, but all retain three hard-gate violations, and the feasible count is zero. This treatment is recorded as `recorded_no_promotion`; the paired, pose-free comparison is `local/board-challenges/analysis/rp2040-placement-congestion-weight-paired-comparison-v43-v45-2026-11-30.json`.

## [2026-11-30] runtime test | isolated project Device association

A fresh exact U3 Symbol/Footprint crosswalk and the source-bound SCH Device/Footprint identities supported one uniquely named project-library association test. The documented Pro BETA `lib_Device.create` API was invoked once in the registered isolated challenge project and threw an `Error` whose message serialized as `[object Object]`. It returned no Device UUID. A subsequent fixed read-only exact-name query against the project-library selector found zero matches for the requested test name. The one-attempt journal is `local/drawing/device-creations/bf058480fdf24a9bbdf389068938dced/b85172b56a4b276b74f2fb3777e65d1d0fe000806026317730416d33bb9deff2.attempt.json`; its immutable classification supplement is `local/drawing/device-creations/bf058480fdf24a9bbdf389068938dced/b85172b56a4b276b74f2fb3777e65d1d0fe000806026317730416d33bb9deff2.assessment.json`. The library search receipt is `local/board-challenges/analysis/rp2040-g1-device-create-error-readback-2026-11-30.json`. No retry occurred. No board geometry changed. The API's documented association shape omits Pin-to-Pad mapping, so the test cannot satisfy the G1 electrical binding gate.

The added fixed diagnostic search queried the API name and reserved U3 prefix. It returned one unrelated `openProject` log row and no Device-create diagnosis. A new read-only PCB capture after the failed call again found zero components, zero physical Pads, the same 815-byte netlist hash, and Top/Bottom only. Receipt `local/board-challenges/analysis/rp2040-layout-target-post-device-test-readback-2026-11-30.json` binds the live PCB state to the local capture.

## [2026-11-30] verification | Device-create diagnostics and v45 congestion sensitivity

The fixed redacted EDA logger search for `lib_Device.create` and `G1_SOURCE_U3` returned one unrelated `openProject` row and no Device-create error detail. The exact project-library name query remains at zero matches, and the failed API attempt is not retried.

The v45 congestion-weight treatment uses the same four candidate seeds and 400 steps each as the first four v43 candidates. It raises `congestion_weight` from 0.12 to 0.48. Two seeds change poses, but the coarse congestion metric remains exactly the same on every seed pair. The reference HPWL ratio improves only about 0.0005 and 0.00014 for the changed seeds and is unchanged on the other two. Modeled geometry remains clean, but hard-feasible candidates remain zero. The recorder disposition is `recorded_no_promotion`. The paired receipt is `local/board-challenges/analysis/rp2040-placement-congestion-weight-paired-comparison-v43-v45-2026-11-30.json`.

An additional pose-bound diagnostic reevaluated the v45 candidate set and its post-generation reference HPWL ratios with 5.0, 2.5, 1.25 and 1.0 mm congestion grids. The optimizer proxy and independent evaluator matched exactly for every candidate/grid. Each grid separated all four candidate scores, but score scale changed by several orders of magnitude. The score-to-reference-proxy Pearson coefficient changed from 0.084 at 5.0 mm to -0.875 at 1.25 mm on only four candidates, so it provides no router calibration. Source and candidate hashes are retained in `local/board-challenges/analysis/rp2040-placement-congestion-grid-sensitivity-v45-2026-11-30.json`. A controlled optimizer search at each grid scale remains necessary before any grid choice or weight is promoted.

Corrected the action-result classification so an invoked API error is stored as `create_failed`, while a fixed-action identity rejection before the API call is `not_created`. Added the documented `project` library selector to the bounded read-only exact-name query. JavaScript and Python targeted tests cover both paths.

A fresh fixed connectivity capture after the failed Device-create call confirms the registered layout PCB remains empty with 0 components, 0 physical Pads, the prior 815-byte native netlist hash, and Top/Bottom only. The exact target-bound summary is `local/board-challenges/analysis/rp2040-layout-target-post-device-test-readback-2026-11-30.json`. The create attempt changed no PCB geometry.

## [2026-11-30] verification | final G1 continuation regression

Python regression passed 370 tests with one environment-dependent skip. JavaScript fixed EDA Action suites passed 122 tests. Repository link/index validation reports zero errors, local source verification passes 143/143 snapshot hashes, and `git diff --check` is clean. These results do not change the G1 acceptance gate.

## [2026-11-30] implementation | schema 1.4 RUDY-style wire-density estimator

The schema 1.4 placement input adds an optional `rudy_density_v1` objective while legacy schemas and new inputs retain `bbox_cells_v1` by default. Each connected Net contributes criticality-weighted HPWL distributed over its regularized endpoint bounding box. The score integrates squared summed wire density normalized by board area and squared total demand. The optimizer uses an x sweep and y segment tree with O(N log N) box updates; the independent evaluator recomputes the result from pairwise box intersections. Unit tests cover overlap concentration, dimensionless scale invariance, zero-span endpoints, schema choice and independent-score parity.

The source KiCad RP2040 recheck passes across 37 schematic components, 34 on-board Footprints, 202 logical Pins and 219 physical Pads. All component identity, Footprint, Pin/Pad-number, Net, NC and parser-diagnostic differences are zero. Five same-number duplicate Pad groups remain as distinct physical instances. This proves source-challenge declarations only and does not prove JLCEDA Device mapping or target-board import. The pose-free source receipt is `local/board-challenges/analysis/rp2040-source-schematic-padnet-recheck-2026-11-30.json`.

V47 compares bbox and RUDY estimators with the same four seeds, 400 steps, geometry, source hashes and hard gates. RUDY changes poses in three seeds and improves the post-generation reference HPWL ratio in two, worsens in one and leaves one unchanged. Both sets pass modeled geometry but retain three hard violations each. The estimator comparison is `recorded_no_promotion`; see `local/board-challenges/analysis/rp2040-placement-congestion-estimator-source-bound-v47-2026-11-30.json` and the experiment record `local/board-challenges/analysis/rp2040-placement-experiment-rudy-wire-density-v47-2026-11-30.json`.

V48 repeats the same-engine bbox-cell versus RUDY estimator comparison with the first eight identical seeds at 400 iterations each. Four of eight component pose sets change. The post-generation reference HPWL ratio improves for three changed seeds, worsens for one changed seed, and stays equal for the four unchanged seeds. All candidates independently pass the modeled geometry checks; each retains three hard violations, with zero feasible candidates for both estimator sets. The experiment record is `local/board-challenges/analysis/rp2040-placement-experiment-rudy-wire-density-v48-2026-11-30.json`, and the paired comparison with source and artifact digests is `local/board-challenges/analysis/rp2040-placement-congestion-estimator-paired-comparison-bbox-vs-rudy-v48-2026-11-30.json`. Promotion remains `recorded_no_promotion`.

Python regression passes 376 tests with one environment-dependent skip. JavaScript fixed EDA Action tests pass 123 tests. Repository link/index errors remain zero and sources pass 143/143 local hash verification. G1 remains incomplete.

A fresh target-bound fixed connectivity capture after the RUDY estimator validation confirms that the registered Pro layout PCB remains empty, with the same 815-byte native PCB-netlist SHA-256 and Top/Bottom signal layers only. No design geometry was written. Summary receipt `local/board-challenges/analysis/rp2040-layout-target-latest-readback-2026-11-30.json` binds the readback to its content-addressed capture.

The RUDY sweep integral was checked against a deterministic direct pairwise rectangle-intersection oracle for 1, 2, 10, 50 and 250 rectangles. All cases met `1e-10` relative tolerance; a 5,000-box stress run returned a finite result in about 0.33 seconds. Receipt `local/board-challenges/analysis/rp2040-rudy-sweep-integral-validation-2026-11-30.json`. The fixed create action's native API catch now preserves a small allowlist of structured error fields and redacts credential/path values. New JS coverage passes; the prior failed Pro attempt was not repeated.

## [2026-12-01] implementation and verification | adaptive placement allocation

Placement engine v0.3.12 adds deterministic adaptive annealing batches behind `adaptive_search_batch_size`, while retaining the default candidate trajectory. Engine tests pin the prior v0.3.11 JSON golden and verify segmented continuation, adaptive seed allocation, fixed total proposals, invalid-setting rejection and unknown-hard-constraint blocking. A four-seed RP2040 RUDY comparison spent the same 3,200 steps across uniform and adaptive arms. Uniform used 4×800. Adaptive batch size 50 allocated 550, 1,500, 900 and 250 steps. HPWL and RUDY proxy metrics were mixed, with two seeds better and two worse for each; independently verified geometry passed 4/4 per arm, but global hard-feasible count remained zero. The experiment is `recorded_no_promotion`.

The adaptive comparator verifies hash bindings, common seeds, initial coverage, per-seed actual steps and equal total budget, but does not replay each scheduling decision. This experiment used the existing normalized input before the separate GND-only connector-neighbor filter was added. The corrected RP2040 input still needs a new hash-bound build and evaluation.

The connector-to-controller soft relation inference now excludes shared Nets classified as supply or ground. Tests confirm the GND-only connector case does not produce a controller-nearness relation, signal-backed connector relations remain, and rail-support and USB note relations persist.

The new RP2040 source-bound input removes the J1/J2 controller soft-near relations and filters GND/+3V3 from the J3/J4 controller relationship evidence. The input-difference audit shows exactly two removed relationships and two narrowed relationships, with 21 other relation rows and all non-relation input fields unchanged. Component/geometry inventories, connectivity and hard-rule evidence remain identical. A same-engine/same-config uniform 4×800 four-seed pair lowers total and weighted HPWL on three candidates and leaves one unchanged. RUDY decreases on two, increases on one and is unchanged on one. All geometry checks pass independently, but hard-feasible count remains zero. The relation change is retained only as case-scoped evidence with `recorded_no_promotion`. Because the old pair evaluator had no source-near removal case, it was extended with narrowly validated removal and evidence-narrowing for unanchored derived relations. Its regression refuses removals of note, hard and exact Pad-anchored relations. Updated input, candidate, verifier, reference evaluator, pair comparison, experience record and hashes are ignored under `local/board-challenges/analysis/` with the `rp2040-placement-input-signal-neighbor-filter-` and `rp2040-placement-paired-signal-neighbor-filter-` prefixes.

A fresh fixed session list reports both Pro GUI and headless CLI sessions closed. Prior failed import/resume artifacts still prohibit replay of the empty target PCB. A read-only library audit locates 15/15 source Device/Symbol exact-name matches, but exact primary Footprint matches cover only 15/34 source instances and no complete Device Pin-to-Pad map was available. No Board creation or EDA write was attempted.

Python regression ran 425 tests with one environment-dependent skip. Fixed EDA Action tests passed 123/123, local sources passed 143/143 hashes, repository link/index checks reported zero errors, and `git diff --check` passed.

## [2026-12-02] verification | independent placement reopen source binding

The atomic placement path now carries the semantic PCB source SHA captured after native save into its independent fresh-session verification. Reopen must return the same valid SHA or the attempt is persisted as `recovery_required`. A regression preserves component, Pad, net, layer and outline readbacks while changing only the semantic source digest and confirms rejection. No EDA write was run.

The complete Python suite passes 466 tests with one environment-dependent skip. Fixed EDA Action suites pass 135/135, source snapshots pass 147/147, repository link/index checks report zero errors, and `git diff --check` passes. A read-only observation of the currently loaded MCP host still shows 37 tools and an old `inspect_environment` Action SHA, while the workspace contains the newer action. Its alive Pro 4.1.100 headless session has no selected project or focused document. No RP2040 `.eprj2` or `.eprj3` was found under the ignored local tree. The current RP2040 candidate set still has zero global hard-feasible candidates and two unknown hard-constraint groups, so G1 remains incomplete.

## [2026-12-02] implementation and verification | coordinated placement and no-coordinate preflight

Placement engine 0.3.13 adds a default 0.1 probability of proposing one rigid translation for two unlocked components sharing a declared Net. It computes both complete poses, checks their courtyards, keepouts, holes, pad clearance and board-edge geometry against the stationary components, rechecks touched hard relations, and updates both poses only after every check passes. A synthetic connected pair can move together and improve its score. An in-board translation that causes courtyard collision is rejected atomically. The parameter can be set to zero to replay the earlier candidate trajectory. Placement and DrawingService adapter tests pass.

A four-seed 4×800 comparison used the same normalized RP2040 input. Treatment v0.3.13 changed 33–34 component poses per seed versus v0.3.12. Total HPWL was better in three seeds and worse in one. Weighted HPWL improved in all four. Differential-pair imbalance improved in three and worsened in one. Functional-cluster dispersion improved in all four. Soft-relation excess distance worsened in all four. The coarse congestion proxy improved in three and edge-access cost improved in one. All eight treatment/baseline candidates independently pass their modeled geometry check, but both groups retain zero globally hard-feasible candidates and two unknown hard-constraint groups. The treatment is `recorded_no_promotion`; no EDA write occurred. The pose-free hash-bound comparison is `local/board-challenges/analysis/rp2040-coordinated-pair-v013-4x800-comparison-2026-12-02.json` with SHA-256 `9502db358891f398de9fcc8fa215b08aca34d9701e02775b7d0609703d3fbf17`.

Added `pcb_placement_candidate_preflight`, a read-only MCP entry that accepts an immutable experiment ID and candidate ID. It verifies artifact hashes and bindings, recomputes the full independent geometry and quality verification, checks experiment hard-gate summaries and returns no coordinates. It never calls EDA or makes a write plan. All four v0.3.13 treatment candidates returned `blocked`, with two unknown hard constraints and zero global feasibility. The source-evidence status remains unauthenticated.

An independent preflight security review confirmed that the entry cannot call EDA, expose poses, or accept candidate-coordinate arguments. It also records two limits explicitly. The local hash chain is unsigned, and the preflight does not replay optimizer provenance. Its modeled feasibility result must not be used by itself to authorize placement. The adapter's deterministic optimizer replay remains mandatory before EDA plan preparation.

Targeted preflight/MCP review passes 44 tests with one environment-dependent skip. No EDA write or project import was performed during the review.

A UUID-bound read-only open of the already registered RP2040 v3 Pro project returned `rejected` in the live blank CLI session. A second exact project lookup returned `unavailable` because the Pro API attempted to read `uuid` from a null user record. A follow-up inspect confirmed the session stayed blank. Receipts are `local/board-challenges/analysis/rp2040-g1-existing-project-open-recheck-2026-12-02.json` and `local/board-challenges/analysis/rp2040-g1-existing-project-slug-lookup-recheck-2026-12-02.json`. No account project or board geometry write was submitted.

Regression passes 475 Python tests with one environment-dependent skip, 135 fixed EDA Action tests, 147/147 source snapshots, repository link/index checks, placement/MCP Python byte-compilation, and `git diff --check`. The workspace and `.mcp.json` catalogs agree on 56 PCB tools. The app's running MCP host remains on its previous 37-tool catalog. G1 remains incomplete.

## [2026-12-02] bottom-side copper correction and supplemental mechanical case

An independent review found that the pad-clearance checker compared source outer copper layers without reflecting `F.Cu` and `B.Cu` for bottom-side component poses. Engine v0.3.17 now applies the side transform in the complete optimizer check, incremental gate, and separate verifier. Tests cover both a real overlap previously missed and a non-overlap previously rejected. v0.3.16 receipts remain readable and are rechecked under the corrected rule. The placement schema is unchanged.

The targeted placement/verifier/receipt suite passes 102 tests. The full Python suite passes 496 with one environment-dependent skip. Fixed EDA Actions pass 135/135, source snapshots pass 152/152, repository link/index checks report zero errors, and `git diff --check` passes.

Pinned AgentDeck V1 source was added as a supplemental RP2040 mechanical research candidate. Its docs specify a four-layer 95 × 95 mm board, 1.6 mm thickness, M2.5 mounting, no-copper keepouts and a parametric enclosure with a modeled USB plug/cable opening. Blender-only fit has no physical verification. USB impedance is an acknowledged compromise, stackup detail is incomplete, and thermal/PI targets are absent. Its roughly 100 components exceed the current 64-component atomic EDA write profile, while pin-to-pad and courtyard coverage still need validation. The source is not the active challenge and its component poses/routes were not supplied to the optimizer. Snapshots bind the upstream commit and distinguish CERN-OHL-S-2.0 hardware, MIT software, CC-BY-4.0 documentation, and excluded third-party materials.

The Pro CLI and bridge were rechecked read-only. One headless session is listed alive with no project path. CLI output streams do not close within the local limit, the loopback bridge is unavailable, and the visible Pro surface is blank. No import, project switch, write or reopen occurred. G1 remains incomplete.

## [2026-12-02] JLCPCB conditional four-layer USB calculator observation

Appended two official JLCPCB sources, the impedance-calculator user guide and calculator page. A read-only UI calculation for the public RP2040 challenge assumption used rigid 4-layer, 1.6 mm input thickness, 0.5 oz internal copper, 1 oz external copper, 90 Ω non-coplanar differential pair, L1 referenced to L2, and 0.15 mm spacing. Selecting `JLC04161H-7628 (Standard, 1.59 mm ±10%)` returned 9.74 mil / 0.247396 mm trace width and 5.91 mil display spacing. The selected table showed 7628 RC49% 0.2104 mm prepreg, 1.065 mm core, 0.035 mm outer copper and 0.0152 mm inner copper.

The guide says 4–8-layer results assume Nan Ya Plastics NP-155F, requires the ordered material to match for accurate impedance, and marks displayed values as reference-only. The calculator input thickness 1.6 mm differs slightly from the selected tab's 1.59 mm nominal finished thickness. This result is an explicit offline challenge assumption only, with no order confirmation, field-solver/target-board result, fabrication signoff or measurement. Full inputs and the result are hash-bound in `research/rules/jlc-impedance-calculator-result-2026-12-02.json`.

## [2026-12-02] exact Pad-position verification and candidate-origin gate

The JLCEDA placement adapter now derives expected physical Pad coordinates from source Footprint Pad centers, deterministic optimizer poses and a target-bound coordinate-frame receipt. The fixed Action checks all actual Pad coordinates after placement. Saved readback and fresh-session reopen repeat the complete per-pad check, retaining duplicate-number physical Pad multiplicity. Generic 20-operation edits cannot flip component side without exact source geometry; the complete source-bound candidate profile can.

The independent placement verifier now marks hard relations with unknown evidence as `unknown_hard_relation`, instead of returning a geometry pass while the optimizer rejects the candidate. The experiment recorder and candidate preflight now require exact deterministic full-candidate-set replay from normalized input before any candidate can become eligible for case-scoped review. Older registry records remain inspectable, while records without verifiable origin are excluded from effective promotion.

The fixed-hole RP2040 input was replayed under engine 0.3.17 with the same four seeds and 800 iterations each. All four optimizer hard-violation inventories and independent modeled geometry inventories are empty. Global hard feasibility remains zero with two unknown hard-constraint groups. A fresh preflight on the first seed replayed optimizer origin successfully, yet returned `blocked` and `eda_called=false`. The new immutable pipeline is `rp2040-fixed-holes-v017-4x800-20261202`; the experiment inventory contains 42 records, all with effective disposition `recorded_no_promotion`.

The full Python suite passes 501 tests with one environment-dependent skip. Fixed EDA Action tests pass 136/136, source snapshots pass 152/152, repository link/index checks report zero errors, and `git diff --check` passes. No live EDA placement, native save, or independent reopen was run.

## [2026-12-02] missing copper-layer mapping hard gate

An independent geometry audit found that an empty Pad copper-layer inventory could be interpreted as no same-layer overlap. A different-net pair with intersecting copper geometry could therefore pass both the optimizer and the separate verifier when one Pad's layer mapping was missing. Engine v0.3.18 now treats an empty mapping as unknown for a potentially copper-bearing Pad. Near a different-net Pad, the full candidate check, incremental placement gate and independent verifier report `unknown_pad_copper_layer`. Explicit NPTH and recorded non-copper-only layer sets retain their known no-copper treatment.

The regression fixture reproduces the prior false pass and covers full optimizer checks, incremental checks, and independent verification. Placement-engine and verifier tests pass 101/101. No placement schema changed, and the RP2040 source has not been written to EDA. Current GUI inspection found only an online, logged-out Pro start page with no open project. G1 remains incomplete.

## [2026-12-02] RP2040 source-derived outer copper keepout and provenance gate

The official RP2040 Minimal R3/S1 source footprint annotations and embedded zones define a 6 mm circular keepout centered on each of four NPTH holes. The actual KiCad zones cover F.Cu/B.Cu, disallow tracks/vias/pads/copperpour/footprints, and have placement disabled. The geometry extractor was extended to authenticate these fields by source hash, annotation, arc geometry and flag state. A second source preflight validates the original Raspberry Pi MIT source package, the Pro-compatible archive and its transformations, source schematic/PCB netlist declarations, exact normalized outline/Pad/Net/mechanical fields and KiCad project rules. It rejects legacy schema 1.5 and keeps source rule signoff false plus all target-specific conditions unknown.

The placement input is now schema 1.6. Its four fixed holes carry the source-derived outer-copper keepout and an extra unknown hard constraint because the two-layer source says nothing about copper on four-layer internal planes. The optimizer and independent verifier check the stated outer-layer scope while respecting bottom-side F.Cu/B.Cu reflection. A four-candidate 4×800 pipeline completed with zero independent modeled geometry violations, zero global hard-feasible candidates, three unknown hard constraints, and `recorded_no_promotion`. The 6 mm source keepout is therefore structural input for the next experiment, not a target-board or fabrication signoff. Candidate and verification receipts are stored under `local/board-challenges/analysis/` with prefix `rp2040-outer-keepout-v016-4x800-20261202`.

The official RP2040 Release 13 datasheet was also snapshotted and hash-registered. Its Table 658 gives seconds-averaged current for selected software conditions and cannot establish whole-board transient load, thermal dissipation, or PI acceptance. Its CC BY-ND/product-use terms restrict this source to the Raspberry Pi product context.

The equal-seed keepout ablation was independently reevaluated through `placement_pair_evaluator` after adding a narrowly scoped comparison mode that accepts only the exact source-derived outer-layer keepout delta plus the corresponding internal-layer-unknown gate. The treatment verifier shows 1/3/1/5 control keepout violations by seed and zero for all four treatment candidates. The run changes 34 poses in every pair. Weighted HPWL deltas are mixed and RUDY proxy improves on three seeds. The comparison binds both input/candidate/verification hashes and records the source-provenance smoke status. One first comparison invocation wrote its immutable receipt before failing while building its summary. The corrected evaluator produced the complete receipt under the `-v2` filename.

## [2026-12-02] Koppar LTE Modem supplementary challenge source

Pinned Koppar LTE Modem to commit 112cc3e7b8e837dd3ebaec7917814ccd45ad42df. Snapshotted its README, design review and CERN-OHL-P v2 license. Stream-hashed the KiCad 10 project, local library files and module model into a manifest without saving or parsing CAD source bodies. The source reports a four-layer RP2040 board, a JLC04161H-3313/1.6 mm scenario, and manufactured Rev B bring-up. The project remains supplemental because enclosure/access geometry, thermal/PI targets and Pro library mapping are absent. USB-C/SIM render models are third-party links outside the repo tree. Source IDs are case-koppar-lte-modem-readme, case-koppar-lte-modem-review, case-koppar-lte-modem-license, and case-koppar-lte-modem-kicad-manifest.

## [2026-12-03] Pinned local KiCad-to-EPRJ3 converter research

Archived selected documentation, license, package metadata and converter source files from EasyEDA's `kicad-to-easyeda-eprj3` repository at commit `c9ee416a8cf52bae403d70e8fabe6d6b08e52ddd`. The Apache-2.0 repository vendors two MIT-licensed core files, whose license text is included. The source archive SHA-256 is `71cef1cdfc06b9d284f4ec5fb70edf9db8581cbaaaae634720f61d655edfb238`; the byte manifest is `research/eda/snapshots/kicad-to-easyeda-eprj3-c9ee416-2026-12-03-v2/source-manifest.json`. No converter was run and no example CAD bodies were archived. Static review identifies local EPRJ3 generation as a potential path around the offline-only KiCad ZIP importer, while generated schematic/PCB Device UUID relationships, blank-board setup, source-reference geometry isolation and Pro 4.1.100 open behavior remain unverified. Source ID is `eda-kicad-to-easyeda-eprj3-converter`.

## [2026-12-03] RP2040 mounting-hole replay and native schematic-only EPRJ3 investigation

The repaired source-bound input locked MH1–MH4 to their source centers, 0° rotations and top side and bound each fixed NPTH to its exact physical-only component and Pad. A fresh eight-candidate, 400-iteration run passed source provenance, optimizer-origin replay and all eight independent modeled geometry checks with zero violations. Global hard-feasible candidates remain zero because rules are unverified and three hard constraints remain unknown. Input SHA-256 is `9faae38b411404e5e1386da66532c246736be8f4f48cf0b98bae89ffe3b2d0f9`; experiment artifacts are under ignored `local/board-challenges/analysis/rp2040-fixed-mounting-hole-lock-v0321-8x400-20261203.*`.

The complete converter archive hash was verified before execution. Converting only the MIT-licensed KiCad schematic produced an EPRJ3 with one empty Board record and no PCB geometry. Pro 4.1.100 opened it in half-offline mode. The managed native copy's project tree confirmed one Board, one SCH and no PCB. A new fixed `create_empty_pcb_for_schematic_only_board` action created and saved an empty PCB and independently read back zero components, physical Pads, Nets, tracks, vias and outline. A separate SCH-derived Board/SCH/PCB was then created while preserving the source Board. Both the initial and one receipt-gated recovery `importChanges` calls returned false. Read-only project-tree and native SCH-netlist comparison identified the exact new target and matched its 37-component/202-pin connectivity signature to the source without replaying import. The live target PCB remains empty. Its native source schematic netlist contains a Device for every convertible component and no Footprint property for any of the 37, consistent with the converter's documented blank SCH-side Footprint UUID limitation, though this was not confirmed as the API's explicit failure reason. Pro import diagnostics returned zero matches. Local compatibility-ZIP import previously submitted without a project UUID and remains non-retryable. The public-account import tool received no confirmed absent slug, so no upload was submitted. Detailed action and result hashes remain in ignored `local/drawing/board-creations/` and `local/board-challenges/native-project-attempts/`. No populated PCB layout, native Pad/Net comparison, DRC, placement write or independent target reopen was achieved.

## [2026-12-03] RP2040 bound EPRJ3 v2 and independent reopen

A second EPRJ3 variant passed embedded Device/Symbol/Footprint structural validation for 34 board components and opened in Pro 4.1.100 half-offline mode. After the source-verified J1 pin 4 No-Connect transfer, the independent-session verifier returned a passing schematic/PCB declaration comparison for 34 components, 202 schematic pin entries, 219 physical pads and one explicit NC. A later fixed open-project action and exact PCB readback succeeded after the service's earlier project-open rejection. An additive reconciliation receipt is preserved under ignored `local/drawing/board-creations/`. The original service failure receipt was preserved. Device API resolution remains 0/19, Footprint API lookup is 19/19, and generic Device Pin-to-Pad mapping remains unknown. The recorded verifier action hash differs from the current working-tree script hash.

Public-source review confirms source-board outline and mounting holes, J1's board-end datum and outer-layer hole keepouts. It does not confirm mating connector/enclosure access, the four-layer inner-copper hole policy, an ordered stackup, USB impedance/routing acceptance, or board-level thermal/PI limits. No candidate was written to EDA. The G1 preflight remains blocked by unsigned hard rules and three unknown constraint groups.

The fresh-project service now checks project state after an explicit fixed-action open rejection and performs one retry only after read-only inspection confirms an empty session. Transport failures and ambiguous outcomes remain non-retryable. Three focused tests pass. The full Python suite passes 573 tests with one environment-dependent skip, the fixed EDA Action suites pass 143/143, source snapshots pass 160/160, and repository link/index checks report zero errors. The recovery change has not run through the service-level EDA workflow because the registered copy points to a closed session. No files were committed.

## [2026-12-03] Strict G0 capture and KiCad placement-rule coverage audit

The app-loaded fixed `pcb_eda_capture_g0` action was rerun against the exact bound-v2 project, layout Board, PCB and schematic page from a live half-offline Pro CLI session. Its fresh run was copied into ignored repository-local `local/g0/runs/f57efc733fa8433f93d550544dfc37f0/`, along with the two content-addressed native netlists under `local/eda-snapshots/`. The strict comparison fails 34 Device/Footprint library bindings because Pro resolved 0/19 Device and 19/19 Footprint lookups. All component, schematic pin-net, native PCB/live physical Pad-Net and unexplained-NC difference counts are zero. This does not supersede the historical independent instance-level reopen pass, which did not resolve library items. Generic Device Pin-to-Pad remains unknown. A second alive CLI session shares the registered copy path but its fixed inspection times out, so the local service resume was not rebound or run against the shared project files.

The source provenance verifier now reports an additive rule-coverage matrix. It authenticates 19 KiCad board-rule fields, two net classes and 52 net-class assignment patterns. Three board predicates exactly map to placement inputs, while 16 source rule values remain unmapped to placement predicates. Net class clearance is represented by its global 0.15 mm minimum floor, and the two USB differential patterns are captured. The report remains `partial`, target applicability remains unknown, and global `source_hard_rules_verified` remains false. The focused source-provenance test suite passes 10/10. A new full-suite run is pending after this code change.

## [2026-12-04] ingest | USB-IF Micro-B 护套截面及 RP2040 指南许可

核读 USB-IF Rev 1.01 第 18 页图 4-5，登记直插 Micro-B 包胶横截面上限及适用条件。按该规范的内部复制条款，原件留在忽略目录。RP2040 设计指南第 2 页的 CC BY-ND 4.0 与产品用途条款已同步到来源清单和来源页。

## [2026-12-05] ingest | KiCad 9 board-rule phase disposition

保存官方 KiCad 9.0 PCB Editor Reference Manual 快照和哈希，核实 minimum track width、resolved spokes、arc approximation error 与 stackup-aware length tuning 的阶段语义。为 RP2040 挑战的19个源规则添加逐字段处置，区分当前放置谓词、路由/铺铜/DFM 后续检查、零值/配置项及2项未解 schema 语义。保持 source coverage `partial`、`source_hard_rules_verified=false` 与 target applicability `unknown`。该阶段审计不签核实际四层订单、机壳、内层安装孔铜策略、热或PI门槛。

## [2026-12-05] G1 experiment | v0.3.26 per-seed Pareto archive

完成两个来源认证的8×400同输入seed块，并以相同seed的v0.3.24结果做后生成参考比较。两个块合计仅5/16组姿态改变；聚合候选HPWL/参考走线长度比1组改善、3组变差、12组不变，平均变化+0.000589。结果不支持参数晋升，仍为`recorded_no_promotion`。16个新候选都通过建模几何与完整硬状态复算，但全局硬可行数仍为0。参考走线只作生成后的几何比较，不证明可布通。

## [2026-12-05] G1 audit | existing live Pad frame and crosswalk

只读复核当前目标的G0 Pad读回及旧几何回执。J1同号 Pad中心只能形成部分候选配对，两个源custom Pad仍无被接受的Pro形状/所有权映射。电气连接器Pad几何不能代替有外部装配语义的机械基准。此前J1 fit与方向回执绑定其他project，排除在当前目标验收之外。没有新EDA动作或设计写入，global frame与通用Pin-to-Pad映射仍unknown。

## [2026-12-06] G1 implementation | hard-near groups, exact reopen, and log replay

v0.3.27增加已知hard-near组及传递闭包的整组平移，保留锁定成员、完整硬检查和原有二元组轨迹。3组固定合法初态的合成ablation均降低加权HPWL，6个结果独立几何及评分通过；自主greedy初始化失败同样保留，不将固定初态算作自主构造验收。来源认证的真实1×400兼容管线与旧版同seed的位姿、目标和搜索计数一致，但全局可行仍为0，保持recorded_no_promotion。

修正保存重开复用session及末端路径/所有权漂移的误判风险，失败不晋升注册、不重放。附件触发的原生日志解析修正复用既有ticket/client/tombstone语义，严格拒绝歧义和未支持的文档删除；两份真实日志独立全量对照一致、源哈希未变。附件、案例清单和逐板审计仅存local。当前源码只读探测connected:false、session数0；没有真实候选布局写入、保存重开或G1通过证据。详见[G1报告](../docs/g1-placement-engine.md)。

独立审查发现并修复原有关系元数工作量低估，重复规则、成对运算和锁定对象完整评分逐项计费，全部限额不变。合并验证：Python运行646项，645通过、1项环境跳过；JS 154项通过；168来源哈希通过，仓库错误0，测试期间代码哈希不变。回执保存在ignored local/g1-continuation-20261206/。

## [2026-12-06] implement | G1 部分硬关系前向剪枝与隐藏会话恢复

引擎升级 v0.3.28/v12：初始化和局部验证立即检查 hard-near/same-side 已放子集，保留完整赋值语义及全部硬门槛，不增加枚举/回溯。独立复现旧版6次构造中4次失败；3 seeds×2 grids×3 candidates 的18个新候选均未提供可动初始坐标，全量hard、独立geometry和quality通过。更紧重叠关系仍可使greedy失败，失败回归与非完备性说明保留。MCP现有r²初始化预算经实际prefix pair计数复核覆盖，未改限额。真实来源1×400完整兼容管线与v11同seed完全一致，全局可行仍0，保持recorded_no_promotion。

已审查服务只执行一次官方headless冷启动，创建新隔离子副本并恢复连接。历史project身份不等同于新运行时身份，首次历史绑定拒绝如实保留；随后新登记project与live匹配、source/layout文档树及页关联独立核验通过。源/上游原件/子副本及登记manifest未变，既有会话未关闭，新任务会话保留。没有候选布局写入、导入或保存；严格Device/Pin-to-Pad、frame、工程硬规则与真实候选保存重开仍待验证。回执只存ignored local/eda-runtime/，不晋升G0/G1。

合并验证运行Python670项，669通过、1项环境跳过；JS154项全通过，168来源哈希通过，仓库错误0，测试期间代码哈希不变。验证在ignored local/g1-forward-pruning-20261206-r1/，独立实验在local/board-challenges/analysis/g1-autonomous-init-audit-20261206-r1/。精确哈希和证据边界见[G1报告](../docs/g1-placement-engine.md)。

## [2026-12-06] implement | G1 库namespace严格校验与失败回执

G0 composite保留组件外层Device/Footprint库namespace，同一UUID pair的冲突namespace在任何库查询前阻断，先保存结构化incomplete回执及已写model/native artifact哈希。strict action对显式hex owner要求同一项UUID+owner匹配，association复用同一规则；缺失owner和project selector不等价。修正最终错误UUID Device对象的truthy误判。mapping helper保留合法project selector并避免向geometry API传undefined；无显式owner的旧兼容仍不认证owner。

独立34个association交叉用例和6个假transport用例通过；冲突实读文件回执并确认只执行前3个固定动作，无库查询/compare。最终全量Python674项运行，673通过、1项环境跳过；JS177项全通过，168来源哈希通过，仓库错误0，测试期间代码SHA稳定。ignored验证回执在local/g1-library-namespace-20261206-r2/。

冻结10个执行源码、1个audit-only action与runner后，仅一次真实严格composite完成；8步骤加固定身份读回，mapping调用0。Device UUID命中0/19，Footprint UUID命中19/19但owner/同次双命中0/19，两类严格接受均0。比较fail、34个binding anomaly，其余声明差异0、4个额外Pad均解释；不能把旧UUID-only计数与新owner-aware计数等同。全部10项身份/源码/焦点/登记/manifest核验通过，6项artifact读回通过，原件/源/副本及登记未变，会话保留、焦点恢复，无几何/库/导入/保存/关闭。独立审查保留既有Footprint override不证明Device关联owner的边界。Pin-to-Pad、frame、工程硬约束与真实候选保存重开仍未通过，不晋升G0/G1。证据仅存local，回执和精确hash见[G1报告](../docs/g1-placement-engine.md)。

已注册官方类型快照仅称组件getter返回关联库信息，并未明确与library item的canonical所属库同义。当前字面namespace-owner校验是保守本地policy，失败应称对应关系未验证，不推工程损坏。另独立frame审查支持四孔共线属于未布局导入初态；没有完整来源绑定机械初始化/保存重开链，不移动孔、不据自造孔位冒充独立方向证据。

## [2026-12-06] ingest | 官方 Pro CLI 指南与 4.1.126 发布信息

实际读取并保存国内官方 AI CLI 指南、客户端下载页及 Pro 更新记录的不可覆盖快照，更新来源清单和 EDA 研究页。官方页面列出的 Windows x64 当前版本为 4.1.126，发布日期为 2026-12-04。指南强调版本能力以本机 `--help`、`doc api` 和 `doc format` 为准，并须分别检查 CLI 外层 `ok` 与 `invoke` 的 `value` 业务结果；异步刷新与超时后代码仍可能运行须纳入安全边界。当前客户端升级尚未验证；单铺铜重建路径仍仅对 Pro 4.1.100 有运行时验证。来源哈希/许可/定位见 [sources.json](../research/eda/sources.json)，摘要见 [EDA 研究页](sources/eda-research.md)。

## [2026-12-06] ingest | 便携音乐播放器候选硬件资料

保存并哈希核对 ESP32-S3 官方模组/硬件与 ESP-IDF I²C、I²S、SPI、SDMMC/USB 文档，USB-IF Type-C 发布页，Winbond NOR 产品/目录页及 TI 充电器、升降压和音频 DAC 手册，共 13 条来源。记录 ESP32-S3 模组内 Flash 不等于独立外接 Flash、W25Q128JV 数据手册 PDF 未取得、Type-C CC/电流广告未核、TPS63070 输出能力须依实际工况分析；TAD5242 仅为耳机/线路输出候选。产品型号、显示、电池、外壳、扬声器方案、库存均未冻结。未创建或修改 EDA 工程。来源定位及限制见 [清单](../research/music-player/sources.json)和[来源页](sources/music-player.md)，候选功能分块见[架构文档](../docs/music-player-architecture.md)。
