# PCB 当前状态

## State

G1 自主布局引擎仍未通过。MH1–MH4 现由来源姿态锁定并与 NPTH Pad 一对一绑定。修正后的 8×400 候选全部通过独立建模几何检查和来源认证/优化器重放，但全局硬可行候选为 0，来源硬规则未签核且三组硬约束未知。

Pro 4.1.100 半离线测试副本的独立重开实例级比较通过，34 器件、202 SCH pin、219 Pad、1 NC。最新严格 G0 复合比较仍因 Device API 0/19 而失败，34 组 Device/Footprint API 检查未解析，网络与原生网表/物理 Pad 声明差异为零。通过项目库 `project` 选择器只读捕获 19/19 个精确 Device 包，Device→Symbol/Footprint UUID 关联均与目标匹配，但包中没有 Device 级 Pin-to-Pad 表，通用映射仍 unknown。回执和包哈希清单在 ignored `local/g0/runs/458c416521d0434087b4c35e19f39a29/` 与 `local/eda-snapshots/`。

来源规则覆盖已把 `min_through_hole_diameter=0.25 mm` 加入布局硬谓词，19 个 KiCad 板规则字段中现有 4 项映射、15 项未映射。91 个带钻孔的 Pad 的最小 PTH drill 为 0.25 mm。新鲜 8×400 候选实验 8 个均通过独立建模几何检查，零全局可行候选，来源硬规则仍未签核、3 组目标硬约束仍 unknown；未调用 EDA，状态为 recorded_no_promotion。新输入 SHA-256 `8d6bcd7f1d3c9bbf72ee272fa24f430ddd5ad79bee017df621e1321cda564bf8`。新 MCP 安装清单含只读安装孔捕获入口，当前宿主工具清单仍需 reload。详见 [G1 布局引擎进展](../docs/g1-placement-engine.md)。

## Last ingest

2026-12-04：核实 USB-IF Micro-B 插头包胶最大宽 10.6 mm、高 8.5 mm，尚缺机壳开口、轴向包络与公差，不能据此签核插入净空。Raspberry Pi 官方 Minimal KiCad 包没有外壳 CAD 或板到机壳基准。公开的四层 RP2040 外壳案例尺寸、安装孔和 USB-C 接口都与本挑战不同。RP2040 指南的 VREG_IN/VREG_OUT 各 1 μF 是芯片级去耦建议，未给出板级温度、纹波、瞬态或 PI 验收目标。新 RP2040 输入把 J1 Pad 7/10 的局部角度归一到 0°，输入 SHA-256 为 `218bc1772c045e378e45643cc2f4b5adcca2270162c467948bc5d6efa9184219`，独立来源认证通过。角度不是原先输入认证失败的唯一差异，旧 v1 还把四个 NPTH 焊盘的空编号写成空字符串，v2 已改为源数据的 null。Pro 对称板框仍有四种都吻合的轴向解，已执行描框计划的点序只证明计划坐标约定。当前四个目标安装孔中心共线且不能拟合源板，真实坐标方向仍未知。固定动作现要求闭合板框并已在既有独立 Pro 会话只读验证。Pad 几何复放有 2 个自定义源焊盘不支持，9 个重复焊盘需中心消歧。v2 输入的新 8×400 离线实验已完成，8 个候选全部独立几何通过、零全局可行，来源规则仍未签核、3 组硬约束仍 unknown，状态为 `recorded_no_promotion`；未调用 EDA 或写布局。USB-IF 原始规范只按内部复制许可存于忽略目录。详见 [G1 布局引擎进展](../docs/g1-placement-engine.md)。

2026-12-03：完成 RP2040 绑定工程 v2 的 Pro 导入和独立会话重开复核。最新只读孔位比较表明目标当前四孔几何不能与源孔位拟合成单一坐标变换，因此目标坐标框架未建立。19/19 Device 包已从 Pro 项目库捕获并核验嵌入关联，通用 Pin-to-Pad 仍 unknown，Device API 仍 0/19 unresolved。公开来源复核未找到更新的 Amphenol 厂商图纸，仍无法确认插头/机壳包络、四层内层孔区、订单叠层、热与 PI 门槛。没有布局写入。详见 [G1 布局引擎进展](../docs/g1-placement-engine.md)。

2026-12-03：固定并归档 easyeda/kicad-to-easyeda-eprj3 commit c9ee416a8cf52bae403d70e8fabe6d6b08e52ddd。已从完整哈希校验归档补齐模板文件，并仅转换原理图，成功由 Pro 打开 EPRJ3。创建空 PCB 的真实固定 action 通过并保存；SCH 派生目标导入连通组件失败，原因未获 EDA 明确诊断。源原理图原生网表显示 Device 存在但 Footprint 属性 37/37 缺失。账号项目精确不存在性未能确认，因此未上传公开包，没有创建云项目。完整实测记录见 [G1 布局引擎进展](../docs/g1-placement-engine.md)。

2026-12-03：修复 RP2040 固定安装孔到物理组件/Pad 的一对一绑定及姿态锁定。机械提取 schema 1.2 记录源 footprint 角度/层，来源认证重算并检查 MH crosswalk、Pad 原点、中心、旋转、side 和锁定姿态。优化器与独立 verifier 对绑定 NPTH drill 去重。新短预算候选来源认证及 optimizer-origin preflight 通过、独立几何零违规、四孔位姿与源一致。只读 preflight 因来源硬规则未确认、存在未知约束且全局不可行而保持 blocked，没有返回姿态数据，也未运行 EDA。新输入 SHA-256 `a12e784b69bc29bf4b01c750bf43f162787b383c8be01f0cd905343c2a9d68e0`，候选 `b63ee1319b0e1ca107a1`，seed `20261202`。完整 Python 回归 547 项通过、1 项环境跳过；来源 160/160，仓库链接/索引错误 0，diff check 通过。详情见 [G1 布局引擎进展](../docs/g1-placement-engine.md)。

## Active themes

- [G1 布局引擎](../docs/g1-placement-engine.md)
- [KiCad 到本地 EPRJ3 转换器研究](sources/eda-research.md)
- [有限绘板流程](../docs/drawing.md)
- [PCB-IR 与规则体系](../docs/pcb-ir.md)

## Open items

- 解决连接器插入/机壳访问、四层内层安装孔铜区、目标订单叠层与 USB 阻抗/布线、板级热与 PI 约束，并确认来源硬规则。
- 使用至少三个具名、非共线且与注册源和目标实时 Pad 读回绑定的机械基准，唯一确定坐标轴向和偏移，再生成目标绑定回执。当前四个目标安装孔中心共线，禁止用对称板框或调用方自报值替代。
- 在真实目标上写入全局硬可行候选，保存并由独立会话重开逐项比较器件位姿。当前无候选满足门槛，未执行布局写入。
- 复测新增的 fresh-project reopen 恢复代码。当前本地副本登记仍指向已关闭 CLI 会话，较新的独立复核只形成 reconciliation 回执，服务级 G0 完成回执尚未生成。

## Conventions

用户 CAD 与逐板材料只放 local/。参考 PCB 的元件坐标和走线不得作为布局器输入。来源、规则、DRC、布通、制造与功能证据分开核验。未知硬约束不视为通过。保留全部既有未提交修改。
