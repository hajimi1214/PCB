# PCB 当前状态

## State

G1 尚未通过。引擎 v0.3.28 在 greedy 初始化时立即检查 hard-near/same-side 已放子集，防止不可修复的前缀冲突。3 seeds×2 grids×3 candidates 共18个合成候选均未提供可动初始坐标，全量硬检查、独立几何和评分通过。更紧重叠关系的构造失败继续保留；前向剪枝不是完备求解器。MCP 原有关系工作上界经实测覆盖，限额未变。

真实来源绑定的 v12 1×400 兼容管线完成，来源认证、optimizer-origin 重放和独立几何通过，与 v11 同 seed 的位姿、目标及搜索计数相同。全局可行仍为 0：来源硬规则未签核，三组目标约束 unknown，保持 recorded_no_promotion。合成自主构造、旧固定初态退火和真实输入兼容证据分别记录，均不构成真实板验收。

原生日志库绑定现支持 ticket/client 历史及 tombstone，严格拒绝歧义和未支持的文档删除。附件相关真实日志全量对照通过、原件哈希不变；附件和逐板审计仅存 local，不将公开可访问误认为已获挑战许可。

## Last ingest

2026-12-06：合并后 Python 670项运行，669通过、1项环境跳过；JavaScript 154项全通过；168个来源哈希通过，仓库链接/索引错误0，测试期间代码哈希不变。回执在 local/g1-forward-pruning-20261206-r1/，独立实验在 local/board-challenges/analysis/g1-autonomous-init-audit-20261206-r1/。经已审查服务创建新隔离子副本并仅一次官方 headless 冷启动，连接已恢复；新登记与运行时 project 一致，source/layout 文档树和页关联核验通过，历史 project 身份保留为不同。源与副本启动及只读检查前后字节均未变，没有候选布局写入或会话关闭。详情见 [G1 报告](../docs/g1-placement-engine.md)。

## Active themes

- [G1 自主布局引擎](../docs/g1-placement-engine.md)
- [有限绘板与恢复](../docs/drawing.md)
- [PCB-IR 与证据边界](../docs/pcb-ir.md)
- [规则研究](sources/rules-research.md)

## Open items

- 完成来源规则适用性签核；补齐连接器/机壳访问、目标四层内层孔区、订单叠层、热与 PI 的工程输入。未知硬约束继续阻断。
- 严格 Device API 仍为 0/19，通用 Pin-to-Pad、两个 custom Pad 映射及目标坐标方向未验证。当前四孔共线；须取得三个具名、非共线、绑定来源与实时目标的机械基准。
- 对已恢复连接且文档树已核验的新隔离副本完成严格 Device/Pin-to-Pad 与 frame 核验，再对全局硬可行候选执行完整原子组、保存及独立会话重开逐项比较；当前没有满足门槛的候选或真实布局验收。
- greedy 在更紧重叠关系下仍可失败；精确 outline datum 的整组切向搜索未实现。经验记录存在，但合格经验晋升、消费与真实反馈改进尚未完成。

## Conventions

用户 CAD 与逐板材料只放 local/；参考坐标和走线不得进入优化器。来源认证、声明网表、建模几何、布通、DRC、制造和功能证据分别核验。保留既有未提交文件；不推送 main，不降低 G1 验收标准。
