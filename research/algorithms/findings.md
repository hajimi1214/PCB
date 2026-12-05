# PCB 自动设计算法与工具边界研究

研究日期：2026-11-27。范围覆盖自动布局、布线、拥塞与可布线性、多目标质量、AI 与专业工具协作，以及开源 EDA 接口。来源摘要和快照哈希见 [sources.json](sources.json)。此页把文献及软件文档与本仓库实测分开，不将公开研究指标解释为 PCB 项目已经具备的能力。

## 证据等级

- **本仓库实测事实**：报告引用的本地代码、测试或运行记录。只有明确记录了实际目标软件版本和操作结果才算实测。
- **论文结果**：作者在论文列出的数据集、接口、指标和规则覆盖下报告的实验。预印本、作者摘要和全文分别标记。
- **工程方法**：从成熟 EDA 实践和算法性质归纳出的架构建议，仍须在本项目基准板验证。
- **待验证设想**：尚无本仓库数据证明有效的模型、打分、预测器、学习或自动决策。

## 经典算法与可迁移范围

Lee 式波前迷宫搜索和 Dijkstra 可在有限离散网格、固定障碍、非负路径代价下求得可达最短路，但网格分辨率和状态数会迅速增加。A-star 在代价下界可采纳时保留最优性，可用 Manhattan 或 octile 距离引导规则栅格搜索。PCB 需要把线宽、不同网络间距、层、过孔代价、拐角、keepout 和净类规则变成状态与代价，单纯把线段中心点避开障碍不足以保证铜间距。源：Lee 1961、Hart et al. 1968，以及 KiCad 路由器文档。

多端网络常以逐步连接的 Steiner tree 近似拆成端点连接，再反复 rip-up and reroute 释放被早期线路占用的资源。拥塞谈判算法会累计当前占用与历史惩罚，促使线路离开长期过载资源。PathFinder 是 FPGA 路由的代表，不是通用 PCB 结果。PCB 的连续几何、阻抗、回流、差分对和制造几何必须由 PCB 本身的约束及验证器补足。源：PathFinder 1995、KiCad PNS 源码。

KiCad 官方资料说明其 PNS 路由器提供 walk-around、push-and-shove、差分对及长度/偏斜调整。源码可见 shove、diff-pair、meander 等专用编辑模块。它体现的工程模式是让几何引擎直接处理碰撞与已有铜线，再将结果写回原生板模型。该实现对本项目是架构参考，不能假设能无损转接至 JLCEDA Pro。

## 自动布局与多目标优化

PCB 元件布局同时决定电气拓扑的几何成本和制造/装配合法性。输入必须包含器件封装与物理 pad、网表、板框/孔/禁布区、层叠、器件面、连接器方向、关键回路与器件约束。B*-tree 等表示、模拟退火、force-directed 全局放置、局部合法化、窗口优化都是候选组件。不同论文中的 HPWL 或面积代理不能直接代表最终实际布线。

2024 多约束论文摘要提出 B*-tree 与模拟退火，处理不规则轮廓和禁布区域。2026 年《Modern Automatic PCB Placement With Complex Constraints》摘要提出 pad 对齐退火、按电源流锚点做 force-directed 放置、窗口合法化，并报告工业设计数据上的指标提升。两者的全文、数据集与实验复现均未完成，因此这些数值不能作为本项目收益预测。

合理的目标组织顺序是先满足硬约束，再比较软目标。可硬约束项包括身份与 pin-pad-net 映射、封装/极性、板框及机械孔、不可违反的间距与器件规则、关键接口约束。软目标可包含关键回路长度、线长/过孔、层切换、拥塞、功能块聚集、参考层连续性风险、装配可达性及人工返工量。对不可交换的安全或电气条件，应使用约束或词典序，而不是靠一个总权重抵消违规。Pareto 候选保留目标之间的真实取舍，最终选择仍需实际布线和验证。

## 可布线性、拥塞与实际反馈

布局阶段的廉价预测可以将板空间离散为全局路由资源图，按候选通道容量估算多网需求。可选代理包括网包围盒、引脚出线方向、局部 pad 密度、候选层/过孔、关键网络通道预留、区域 overflow、拥塞峰值以及估计布线长度。HPWL 单独偏向直连和几何近邻，不能表达窄通道容量、推挤连锁、回流和特殊网规则。

代理分数必须通过同一引擎的真实路由结果校准，分 EDA 版本、栈叠、规则和板类别报告假阳性/假阴性。实际细节布线完成率、残余 ratline、partial 标志、详细 DRC、路由长度/过孔和关键网络约束检查构成多保真反馈。路由完成率是首要可行性指标，不能用短线或少过孔的局部结果掩盖未完成网络。KiCad 文档的 DRC 与路由器、Freerouting 的 DSN/SES 及本项目原生异步作业，展示了可借鉴的工具边界。

关键网络不可只按网络名或拥塞程度排序。需从接口协议、器件手册、供电树、实际电流路径、时序/阻抗、参考层和板厂叠层生成有来源约束。一个多目标方案可以减少拥塞，却仍可能损害差分关系、回流连续性或电源闭环，因此需要独立专项规则和实际 EDA 结果。

**PCBWorld** 是较成熟的开源研究环境范例。论文将 KiCad 原生操作和 DRC 包装为 headless、stepwise 环境，提供合成板和 679 个开源板，按完成连接、DRC、线长和过孔等八项引擎指标统一评分。仓库当前 README 标出 PCBWorld v1.2.2 和 KiCad 9.0.8，论文本身及 CADET 研究使用的版本可能不同。授权分为 BSD 环境与 GPL KiCad 引擎，开源板各自有许可。它为基准研究和 AI/路由器协作提供清晰接口，不能直接驱动 JLCEDA 工程。

**CADET** 将可执行的 KiCad 布线动作序列作为训练示范。作者从 142 块 D3-B 参考板构造 100,000 块零 DRV 双层合成板，行为克隆后再用 PPO 调优。在 141 块独立 D3-B 测试板上，论文报告 CADET@1 clean-pass 为 67.2%，同文 FreeRouting@1 为 65.6%，仅在 RouteDemos 上做 PPO 的对照为 38.0%。它支持“高质量原生 action demonstration + RL fine-tuning 值得实验”的判断。论文明确覆盖最多 100 pad、两层板，且 FreeRouting 的 routability 更高、过孔更少，所以结果不外推到本项目四层 MCU。

2026 年 Whole-Route 工作处理的是 BGA-to-BGA DDR 总线。它用 CP 联合决定所有 lane 的 crossing order/layer changes，以线性规划实现几何，再将规则审计失败作为 cuts/negotiated congestion 反馈。两个公开 DDR3 设计上作者报告若干子总线和完整 Zynq bus 可达到连接且 DRC-clean。它是值得评估的关键网专项架构，尤其是“全总线联合计划 + 生产 router 审计”的协调方式。作者的范围包含两块板，端点搜索采用局部估计，文中指出尚未做长度匹配，因而它不是通用 router。

## 近期 AI 研究与可采纳结论

PCBRouteAgent 以全局策略规划加 KiCad 原生 PNS 局部执行构成闭环，并在四组 PCBWorld 数据集上评分。其预印本报告 D2 128 块合成两层板、D3-A 99 块开源板、D3-B/D3-C 各 10 块开源板。作者报告 D3-C 的 clean-pass 为 40%，并展示所有连接已接通但 USB 差分对分别布线的案例。该结果说明路径完成及基础 DRC 仍需接口专项验证，也显示大型板表现下降。项目代码 README 要求 PCBWorld 基准、数据目录和外部模型 API，仓库没有运行它。

OmniLayout 与 OmniRouting 来自同一研究团队并使用相关的 1,681 个 EAGLE 开源设计语料。OmniLayout 以原理图/PCB 图像、结构化 netlist 和版图几何评估密集元件放置、路由可行性和关系保持。两篇工作都用自有解析/渲染/评测链。OmniLayout 使用 FreeRouting 做候选 placement 的后续布线，OmniRouting 使用作者自建 EAGLE XML 引擎与 clearance 检查。作者指标适合设计本项目的评测面向，尚不能替代 KiCad 或 JLCEDA 原生规则。

OmniRouting 预印本提出 1,681 个原理图耦合设计及连接、规则、功能和空间相似性指标。它特别区分文件可加载率、网级和 pad 级 DRC-clean 连通率、短路/未连接及专家路径相似度，并指出 DRC-only 也不足以表达路由走廊与全局决策。作者称将公开数据集，但本次没有确认实际发布内容、许可证和可执行评测器。论文表中模型与人类参考差距很大，适合用来规划项目的评估维度，不能作为可直接部署模型能力证明。

RAC 预印本把模型的职责定义为提交具名器件关系和设计意图，由求解器推导具体几何，再由独立校验器返回违反关系与修复证据。其 90.9% 平均 clean-pass 是作者定义的 98 个任务、六个随机种子、所列关系与校验器范围内的数字。作者同时指出效果受 realizer 与 verifier 正确性和覆盖率制约。该接口设计思想与本项目有直接架构参考价值，数字不等于通用 PCB 达标率。

PCBSchemaGen 研究原理图代码生成，用器件 datasheet 派生 schema 和 pin-level verifier 做有限预算的生成/修复。论文报告 227 个 real-IC schematic tasks、22 个电路域和一个开放原理图 held-out 集合。其 81.3% PCBBench Pass@1 说明确定性结构校验能成为生成修复回路的可靠 oracle。checker 面向结构、pin role 和特定 power predicates，论文说明 SPICE 功能、电磁兼容、热、高速 SI 仍在范围外，故该数字不代表 PCB layout/routing 通过率。

长度匹配属于全局 router 之外的专项算法。2024 obstacle-aware work 把增量路由区域分配和任意角度 meander extension 分开，并用动态规划与 multi-scale DTW 协调混合单端/差分组。它可作为有精确长度预算时的候选 post-route tuning 组件，需在目标层规则和协议上验证 skew、阻抗、过孔及拥塞。

2024 年 ACO、D3QN、SER-NET 和 2026 年 ST-GAT 资料在本批次只检索了索引摘要。它们覆盖长度匹配、局部观测学习、密集 IC escape 和多智能体图策略等细分任务。Component-Centric RL 论文全文使用九块内部板、固定主器件并在其周围离散放置被动器件，依靠 proximity reward 引导去耦位置。该实验与 MCU 功能块有相似子问题，但训练分布和假设都窄。这里的研究结果足以说明继续跟踪这些方法，完整产品决策仍需统一目标 EDA 和盲测板复现。

另一个 2026 RF 工作流预印本报告以 CST/ADS/KiCad 串起仿真、设计、DRC 和制造资料，并保留工程师规格、取舍和设计审查。论文明确原型仍待制造和测量，且人工复核发现仿真与最终几何偏差。可支持“模型编排专业工具、以机器检查和人工审查形成闭环”的方向，不能说明自治模型能够独立完成已验证硬件。

## 原理图、PCB、2D 与 3D 的联合表示

开源 EDA 可提供多种互补但不能互相取代的视图。原理图/网表适合建立 pin-net 图和器件语义，PCB 结构给出 pad 坐标、器件变换、铜层、走线、过孔、平面与区域，2D 渲染适合观察局部几何和层关系，3D 模型适合检查高度、接口、板边及装配包络。3D 模型链接缺失、坐标/比例错误或占位模型不会改变电气真值。图片和视图只能是有上下文的观测。

KiCad 10 文档提供 3D Viewer、STEP 导出、CLI DRC/ERC/网表/制造导出及 DSN/SES 接口。开发者文档将旧 PCB Python scripting 标为 legacy 并指向新的 IPC API。本项目尚未安装 KiCad、调用 IPC 或解析 KiCad 三维资产，文档能力属于外部可用入口而非仓库实现。

本仓库的 .epro2 解析器能保存 SCH 的器件、符号与连线记录，以及 PCB 的器件、库引用、物理 pad-net、网络、线、过孔、铺铜和层记录。它没有把 SCH 图形连接解析为可比较的端到端 pin-net 图，也没有将 PCB 铜几何作独立连通分析，没有 2D/3D 渲染或模型加载器。记录中有对象并不代表这些语义已被本地解析器理解。

工具层面，kicad-pycbnew 论文报告了将参数化、几何驱动设计编译到 KiCad 原生板文件的 Python API，并以探测器 readout 大板和自动化测试作为案例。它适合参考高精度可重复的几何构造接口，论文说明依赖 KiCad 9+ 文件支持，且本仓库未安装验证或测试 EAGLE/JLCEDA 输出。PCBWorld 则是行动级交互加 DRC feedback 的研究框架。两者分别代表“代码生成结构文件”和“agent 调用本机原生引擎”，不能据 README 或论文自动判定为兼容 JLCEDA 的 API。

## 研究取舍

建议采用确定性几何/约束引擎承担碰撞、合法化、路径搜索和具体参数实现。优先复用最终 EDA 的原生放置、布线、DRC 与导出，并以独立结构检查校验结果。值得进一步验证的学习方向是 CADET 式可执行动作示范训练，以及受领域先验约束的局部 placement agent。启动前需建立独立训练/验证/测试工程集、冻结 EDA/DRC 版本，并把失败反馈定位到具体关系。首轮实现评估仍应放在约束数据库、路线成本指标、路由结果采集、代理预测校准和可靠基准。

不建议把单一 HPWL、总线长、A-star、模拟退火、遗传算法、ACO 或 RL 当作完整 PCB 设计系统。每一种方法只覆盖组合优化的一环，完整效力建立在准确工程输入、障碍/制造规则、真实板几何引擎、独立 verifier、版本化事务与硬件验证之上。

## KiCad 原理图连接输入

Schematic-to-placement 适配需要先把库符号局部引脚坐标按实例旋转和镜像变换到图纸坐标，再按 wire、junction、label、power symbol 和显式 No-Connect 建立 pin-net 图。KiCad 的镜像标志是变换的一部分，不能把元件框的方向当作引脚编号或网络证据。实现后，必须把图纸得到的 `(reference, pin number, net)` 同评测板的每个物理Pad实例声明做独立多重集比较，核对器件实例 UUID、封装标识、重复物理Pad与机械孔，只有比较通过的网络模型才能进入布局输入。镜像语义来源见 [KiCad mirror source record](snapshots/kicad-schematic-symbol-mirror-2026-11-27.json)。这项比较验证声明连接映射，不验证铜几何、规则或功能。

## Open-source PCB multi-seed placement ranking implementation

On 2026-12-04, inspected the MIT-licensed KiCad-Autoplace repository at commit 12bb5556fc5c1db287285425aea49a1d79dc8ffa. It is a standalone KiCad plugin. Its multi-seed generator runs separate placements from copies of one board model. Candidate pre-ranking puts remaining courtyard overlaps first, then adds the mean fractional ranks of crossings and HPWL, followed by deterministic tie-breakers for sheet spread, pinch, decoupling proximity, and seed. The CLI can route a configurable finalist subset with FreeRouting and promote candidates by measured route-completion percentage. File hashes and source locators are in the opensource-kicad-autoplace-ranking-2026-v2 entry of sources.json.

The transferable evaluation pattern is to rank hard geometric legality before soft scores, normalize unlike proxy units before combining them, and make ordering independent of parallel completion order. Fractional-rank aggregation gives one scale-free compromise order. It does not retain a complete Pareto front. Routing finalist re-ranking only becomes transferable after calibration with a frozen EDA/router, rules, board class, and search budget.

The repository comments report 76 placements across four boards, a Spearman correlation measurement, and fewer forced wire bridges among selected candidates. This task inspected code, tests, README, and license but did not replay the experiment. Those figures remain repository-author claims. The plugin is not part of KiCad upstream. Its FreeRouting results were not rerun, and no JLCEDA interoperability is evidenced.
