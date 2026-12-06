# PCB 当前状态

## State

G1 尚未通过。引擎 v0.3.28 在 greedy 初始化时立即检查 hard-near/same-side 已放子集，防止不可修复的前缀冲突。3 seeds×2 grids×3 candidates 共18个合成候选均未提供可动初始坐标，全量硬检查、独立几何和评分通过。更紧重叠关系的构造失败继续保留；前向剪枝不是完备求解器。MCP 原有关系工作上界经实测覆盖，限额未变。

真实来源绑定的 v12 1×400 兼容管线完成，来源认证、optimizer-origin 重放和独立几何通过，与 v11 同 seed 的位姿、目标及搜索计数相同。全局可行仍为 0：来源硬规则未签核，三组目标约束 unknown，保持 recorded_no_promotion。合成自主构造、旧固定初态退火和真实输入兼容证据分别记录，均不构成真实板验收。

原生日志库绑定现支持 ticket/client 历史及 tombstone，严格拒绝歧义和未支持的文档删除。附件相关真实日志全量对照通过、原件哈希不变；附件和逐板审计仅存 local，不将公开可访问误认为已获挑战许可。

## Last ingest

2026-12-06：库校验保留live外层namespace；显式hex owner必须在同一返回项与UUID同时匹配，association同样检查，project仅是selector。冲突namespace在查询前阻断并持久化incomplete回执。无显式owner的旧UUID-only兼容不等于owner认证。最终Python674项运行，673通过、1项环境跳过；JS177项全通过；168来源哈希通过，仓库错误0，代码哈希稳定。验证在ignored local/g1-library-namespace-20261206-r2/。

已恢复连接的新隔离副本只重采一次严格G0：Device 0/19；Footprint UUID命中19/19，但owner和同次双匹配均0/19。比较fail，34个binding anomaly；其余声明差异为0，4个额外Pad均解释。全部10项身份/源码/焦点/manifest核验通过，6项artifact大小SHA读回通过。原件、源与副本及登记未变，会话保留、焦点恢复，没有几何/库/导入/保存/关闭。真实回执及精确hash见 [G1 报告](../docs/g1-placement-engine.md)。

同日另摄入三份官方来源：CLI 指南、国内下载页与 Pro 更新记录；4.1.126 于 2026-12-04 发布。能力以已安装客户端 `--help`、`doc api`、`doc format` 为准；`invoke` 还要核查 `value` 的业务结果。升级后单铺铜重建路径需单独验证，该入口目前只对 4.1.100 有运行时证据；4.1.126 的安装/能力尚未实测。详见 [EDA 来源与研究](sources/eda-research.md)。

新增 13 条便携音乐播放器一手来源快照及未冻结的候选硬件架构：ESP32-S3、独立 NOR Flash、microSD、USB CDC、单节充电/电源路径、I²C 显示接口、I²S 音频输出。W25Q128JV PDF、USB-C CC、器件库存和所有产品规格仍未确认；候选 TAD5242 仅支持耳机/线路评估。未建工程或改板。见[来源页](sources/music-player.md)与[架构页](../docs/music-player-architecture.md)。

## Active themes

- [G1 自主布局引擎](../docs/g1-placement-engine.md)
- [有限绘板与恢复](../docs/drawing.md)
- [PCB-IR 与证据边界](../docs/pcb-ir.md)
- [规则研究](sources/rules-research.md)

## Open items

- 完成来源规则适用性签核；补齐连接器/机壳访问、目标四层内层孔区、订单叠层、热与 PI 的工程输入。未知硬约束继续阻断。
- 严格Device与Footprint同次UUID+owner均0/19；组件关联namespace与item所属库等价未证，字面比较是保守policy，不是已证vendor合同或工程损坏。通用Pin-to-Pad、两个custom Pad映射及目标坐标方向未验证。四孔共线有未布局导入初态依据；仍须三个具名非共线的来源/目标基准，不可自行搬孔后冒充独立轴向测量。既有Footprint override不证明Device关联owner。
- 对已恢复连接且文档树已核验的新隔离副本完成严格 Device/Pin-to-Pad 与 frame 核验，再对全局硬可行候选执行完整原子组、保存及独立会话重开逐项比较；当前没有满足门槛的候选或真实布局验收。
- greedy 在更紧重叠关系下仍可失败；精确 outline datum 的整组切向搜索未实现。经验记录存在，但合格经验晋升、消费与真实反馈改进尚未完成。

## Conventions

用户 CAD 与逐板材料只放 local/；参考坐标和走线不得进入优化器。来源认证、声明网表、建模几何、布通、DRC、制造和功能证据分别核验。保留既有未提交文件；不推送 main，不降低 G1 验收标准。
