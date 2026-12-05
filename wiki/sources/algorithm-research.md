# PCB 算法、开源 EDA 与 AI 研究来源

本批次包含算法基础文献、PCB 自动布局/布线论文、AI 设计系统预印本、KiCad 官方资料及 Freerouting 工具说明。每项证据等级、版本、来源局限与本地哈希见[机器可读来源登记](../../research/algorithms/sources.json)，综合研究见[算法与工具边界](../../research/algorithms/findings.md)。全文及开放获取 PDF 保留在 Git 忽略目录，公开仓库只保留 URL、摘要、证据定位与原创总结。

## 证据概览

- **经典算法书目**：Lee maze routing、A-star、PathFinder negotiated congestion。Lee/A-star/PathFinder 本批仅核对了出版元数据和题名。它们用于算法定位，未作 PCB 实验性能引用。
- **PCB 放置研究**：新增了 KiCad-Autoplace 的 MIT 源码案例，包含重叠硬门、crossings/HPWL 分数秩聚合及真实路由 finalist 重排。2024 多约束 B*-tree/模拟退火论文，以及 2026 pad 对齐、force-directed placement 和 legalization 论文仍只读取索引摘要，其指标没有独立复核。2024 多约束 B*-tree/模拟退火论文，以及 2026 pad 对齐、force-directed placement 和 legalization 论文。两项本次只读取索引摘要，论文指标未独立复核。
- **PCB 自动路由与学习**：CADET、PCBWorld、PCBRouteAgent、RAC、OmniLayout、OmniRouting、Whole-Route 读取了 arXiv 全文。2024 ACO、D3QN、SER-NET、2026 ST-GAT 只读取摘要索引。测试板数、层数、规则和 checker 各不相同。
- **器件级专用方法**：Whole-Route DDR bus 联合求解、任意角度长度匹配、component-centric RL placement 与 kicad-pycbnew 几何生成均已核正文献全文。它们定位在特定接口或板类。
- **AI schematic generation**：PCBSchemaGen 读取预印本全文和项目 README，关注 pin-level 结构校验与修复，范围是 schematic 结构。
- **EDA 工具**：读取 KiCad 10 PCB Editor/CLI 文档、KiCad IPC 入口、KiRouter 一份源文件，以及 Freerouting、PCBWorld、CADET README。没有在本机安装或调用这些软件，也没有验证与 JLCEDA 的互操作。
- **工具协议**：记录 MCP server tool schema 文档。MCP 定义工具调用契约，不提供 PCB 工程语义校验。

## 可迁移方法

全文论文的共同启发是约束关系显式化、局部几何交给专业实现器、结果由独立 checker 判断，并把失败反馈返回到高层计划。自动布局/布线研究需要同时报告可行率、连接完整性、DRC、线长、过孔和运行成本。详细依据及局限见[算法研究正文](../../research/algorithms/findings.md)。

这些来源没有建立本仓库的自动布局能力，也没有验证 JLCEDA 原生 router 成功完成一块四层 MCU 板。
