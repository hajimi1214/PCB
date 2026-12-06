# PCB 当前状态

## State

G1 尚未通过。引擎 v0.3.27 增加已知 hard-near 多器件组及传递闭包平移，保留完整硬检查与无新增组时的旧轨迹。MCP 按整组几何、关系成员/成对运算、两次优化和独立复核计费，限额不变。保存重开拒绝复用旧 session，并复核最终路径、唯一性及 CLI/headless 所有权。

真实来源绑定的 1×400 兼容管线完成，来源认证、optimizer-origin 重放和独立几何通过，与旧版同 seed 的位姿、目标及搜索计数相同。全局可行仍为 0：来源硬规则未签核，三组目标约束 unknown，保持 recorded_no_promotion。3 组合成退火 ablation 改善连接长度，但使用固定合法初态；自主 greedy 初始化失败已保留，不作自主构造或真实板验收。

原生日志库绑定现支持 ticket/client 历史及 tombstone，严格拒绝歧义和未支持的文档删除。附件相关真实日志全量对照通过、原件哈希不变；附件和逐板审计仅存 local，不将公开可访问误认为已获挑战许可。

## Last ingest

2026-12-06：合并后 Python 646项运行，645通过、1项环境跳过；JavaScript 154项全通过；168个来源哈希通过，仓库链接/索引错误0。测试期间代码哈希不变，回执在 local/g1-continuation-20261206/。当前源码只读 doctor 返回 connected:false，会话列表成功且为 0；没有 EDA 工程打开、导入、布局写入或会话关闭。运行回执在 local/eda-runtime/，离线候选与合成实验在 local/board-challenges/analysis/。详情见 [G1 报告](../docs/g1-placement-engine.md)。

## Active themes

- [G1 自主布局引擎](../docs/g1-placement-engine.md)
- [有限绘板与恢复](../docs/drawing.md)
- [PCB-IR 与证据边界](../docs/pcb-ir.md)
- [规则研究](sources/rules-research.md)

## Open items

- 完成来源规则适用性签核；补齐连接器/机壳访问、目标四层内层孔区、订单叠层、热与 PI 的工程输入。未知硬约束继续阻断。
- 严格 Device API 仍为 0/19，通用 Pin-to-Pad、两个 custom Pad 映射及目标坐标方向未验证。当前四孔共线；须取得三个具名、非共线、绑定来源与实时目标的机械基准。
- 恢复可验证的 EDA 连接后，先复核精确目标和 crosswalk/frame，再对全局硬可行候选执行完整原子组、保存及独立会话重开逐项比较；当前没有满足门槛的候选或真实布局验收。
- hard-near 自主构造仍有失败；精确 outline datum 的整组切向搜索未实现。经验记录存在，但合格经验晋升、消费与真实反馈改进尚未完成。

## Conventions

用户 CAD 与逐板材料只放 local/；参考坐标和走线不得进入优化器。来源认证、声明网表、建模几何、布通、DRC、制造和功能证据分别核验。保留既有未提交文件；不推送 main，不降低 G1 验收标准。
