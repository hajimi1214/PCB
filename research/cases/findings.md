# 开源硬件案例与自动化工具研究

研究日期：2026-11-21（Asia/Shanghai）。目标：嘉立创 EDA 专业版、四层 MCU 控制板。这里只记录实际读取的公开材料；来源、时间、文件 SHA-256 及许可见 [sources.json](sources.json)。完整网页/工程文本保留在本地 `snapshots/`，不随仓库发布。未安装、运行或联调这里列出的第三方工具。

## 1. 已读取的硬件，不把两层示例说成四层

### Raspberry Pi RP2040 Minimal Design Example R3

官方设计包：<https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip>。本地副本包括 KiCad 原理图、PCB、工程设置、许可证、BOM 和一页原理图/BOM PDF。该包的当前源文件具有以下可复核内容：

- PCB 标题 `RP2040 Minimal Design Example`，版本 R3，日期 `2026-07-03`。
- 生成器 KiCad `10.0`，PCB 文件版本 `20260206`；板厚 `1 mm`。
- 铜层只有 `F.Cu` 与 `B.Cu`。**这是两层工程**，不是四层案例。
- 对 PCB 全文件做 S-expression 结构解析，得到 34 个 footprint、313 个 segment、28 个 via。此处计数是结构检查，不是 DRC 结论。
- U3 是 RP2040；焊盘 46 / 47 的引脚功能分别为 `USB_DM` / `USB_DP`。它们接到 `Net-(U3-USB_DM)` / `Net-(U3-USB_DP)`，不应仅按网络名称里有没有 `D+`/`D-` 来识别差分对。
- U2 是 W25Q128JVSIQ。焊盘 1→`/QSPI_SS`、2→`/QSPI_SD1`、3→`/QSPI_SD2`、5→`/QSPI_SD0`、6→`/QSPI_SCLK`、7→`/QSPI_SD3`；4→GND、8→+3V3。
- U3 的焊盘号 57 有多个物理实现，同接 GND。一个逻辑引脚可能对应多个物理焊盘，不能要求每个“位号+焊盘号”只出现一次。

依据：[case-rp2040-pcb]、[case-rp2040-schematic]、[case-rp2040-project]。提取详情保留 `snapshots/hardware-extract-rp2040.json`；可用 [inspect_hardware.py](inspect_hardware.py) 重算。

### J1 Micro-USB 连接器机械图

公开挑战 BOM 将 J1 标为 Amphenol 10103594-0001LF。取得该料号的 Amphenol/FCI Rev A 机械图后，核对了产品号、推荐 PCB 焊盘图形和 `PCB END` 基准。图中的信号端子间距 0.65 mm、宽 0.40 mm、长 1.75 mm，与哈希绑定布局输入中 J1 的五个信号焊盘逐项吻合。该图补足了封装和板端基准证据，但没有完整插头插入净空、外壳边界、装配旋转范围或四个安装孔相对机壳基准，仍不能据此签核布局朝向或机械适配。[case-amphenol-10103594-mechanical-drawing]

2026-12-01 对当前 LCSC 料号页做在线复核，页面仍链接相同一页 2010 Rev A 图纸，下载文件 SHA-256 与本地注册快照完全相同，没有找到更新的制造商托管图纸。[case-amphenol-10103594-product-page]

J1 的精确 KiCad 封装在 `Cmts.User` 层包含名为 `PCB Edge` 的文字和一条从 (-3.5, 1.7) mm 到 (3.5, 1.7) mm 的局部直线。当前放置引擎从封装中提取该基准并按封装焊盘位置推导板内侧。受控放置实验把 Amphenol 推荐 PCB 图纸标注的 ±0.05 mm 模式公差解释为该线与直板边的对齐公差。该数值是本案例的条件性机械约束，仍需结合图纸版本和机壳装配资料复核。独立几何检查允许连接器 courtyard 从该边按实际封装局部外伸，同时检查其余封装边界仍在板内。该约束不提供插头或机壳插入净空，也不确定四个安装孔的机壳基准。

对 R3/R4 到 RP2040 USB 数据端点的 Pad 级软关系做同 seed 权重扫描后，weight 3 能缩短该端点距离，但会增加 HPWL/拥塞代理。该单案例结果保留为诊断，不晋升为默认策略，也不能替代 USB 阻抗/路由验证。[rp2040-usb-endpoint-relation-weight3]

Raspberry Pi 官方《Hardware design with RP2040》指南补充了芯片专用布局建议。2.1.2 节建议每个 RP2040 电源脚使用 100 nF 去耦并靠近供电脚，同时展示因 QFN 扇出而合并相邻引脚电容的设计权衡。2.1.3 节要求 VREG_IN 与 VREG_OUT 附近分别放置 1 μF 电容，并满足电容 ESR 条件。2.3 节建议保持 XIN/XOUT 晶体回路短，并说明推荐 ABM8-272-T3 及其负载电容/驱动限制。2.4.1 节建议 R3/R4 27 Ω 串联终端靠近 RP2040。当前输入已有原理图注记产生的软关系。现将这些电阻的关系锚到电阻芯片侧 pad 与精确 USB_DP/USB_DM Pin pad，而非元件中心。它们仍是软目标，没有从“close”推导硬距离。该指南的 90 Ω 估算只针对 1 mm 板、0.8 mm 线宽、0.15 mm 线距且下方全程为连续地的示例，因此不作为 4 层目标板的阻抗签核或布线硬规则。完整来源元数据见 [case-rp2040-hardware-design-guide]。

### 公开机械资料范围复核

Raspberry Pi 官方指南 Figure 11 在印刷页 13 展示 Minimal R3 原理图和四个安装孔标注 `FD2.75mm / SM3.15mm / KO6mm`，未给安装孔中心、板框机械尺寸或机壳基准。印刷页 14 明确该 Minimal 示例是双层、只在顶面放置器件。指南印刷页 29 的 USB 下方钻孔和铜 keepout 说明针对 Pico/Pico W 模组载板，不能套到独立 Minimal R3/S1 板。ZIP 中的同名单页 PDF 也是原理图/BOM，没有补充机械图。[case-rp2040-hardware-design-guide] [case-rp2040-pcb]

Samtec 当前 TSW 产品页确认 BOM 中 J2 的 2 针单排与 J3/J4 的 36 针双排 `.100 in` 通孔料号，列出系列 post/OAL 产品属性及候选 mating-product 型号。BOM 没有指定实际配套插座、电缆或机壳。官方 Series Print 和产品规格里的工程使用限制未获书面许可前，不将其中的几何或配合尺寸转为当前板硬约束。[case-samtec-tsw-102-07-g-s-product-page] [case-samtec-tsw-118-07-l-d-product-page] [case-samtec-tsw-series-product-spec-restricted]

因此，公开来源可以进一步确认板上封装与连接器器件身份，但仍没有完整插入空间、安装孔机壳坐标、外部装配朝向或当前四层目标叠层/USB 阻抗、热和 PI 签核资料。公开资料检索没有消除这两个未知硬约束组。

同一输入、seed 和预算下，只把 R3/R4 这两条 Pad-anchored 软关系权重从 1 提到 3，会把两组候选的四个 USB 芯片侧端点距离都缩短，但使 HPWL 和拥塞代理恶化。这个单板结果仅证明权重可控地影响搜索，不支持提高默认权重，也不证明可布通。[rp2040-usb-endpoint-relation-weight3]

包内许可证为 MIT，`Copyright (c) 2026 Raspberry Pi Ltd`，并声明参考设计和尺寸不作保证，实际封装/尺寸需对照厂商资料与实物核验。[case-rp2040-license]

**可复用方向：**在用户未确定具体 MCU 时，这是有来源、较小且包含 USB/外部 Flash/调试接口的候选基准。可从该原理图建立自有嘉立创专业版工程，单独设计四层方案，然后比较电气连接与约束；不能宣称原有两层布局或规则已经验证了新四层板。新工程应保留来源与 MIT 声明。若用户选择其他 MCU，以其具体数据手册/封装/设计指南为准。

### OLIMEX ESP32-PoE B1

官方仓库：<https://github.com/OLIMEX/ESP32-POE>。本次取得 B1 对应旧版 KiCad 原理图及 PCB，来源 Git blob 已记录，仓库树 SHA 为 `deb38a377d50eadb04ddc7118a17a5ae58b1ee53`。

实际 PCB 结构为两铜层、1.6 mm 厚、123 个 module、133 条 net 声明（包括编号 0 的空网）、2429 个 segment、176 个 via。可找到 ESP-WROOM-32（U9）、LAN8710A（U4）、+5V、+3V3、GND、UART、RMII 等网络。

它对插件有三项很具体的启发：

1. U4 在 `B.Cu`，导入导出时必须区分器件位置/旋转/镜像，不能以顶视图坐标直接替代底面器件变换。
2. U4 多个编号 33 的物理焊盘同接 GND。散热焊盘、焊盘内孔、重复电气焊盘需要保留“逻辑引脚→物理焊盘集合”，不能简单去重。
3. `USB-UART1` 含无编号 NPTH 和同号外壳焊盘；NPTH 机械孔不能被分配电气网络，外壳焊盘应保持原网络属性，不能默认全部等于 GND。

依据：[case-olimex-b1-pcb]；原理图已取得，但尚无全板原理图连通性解析器，因此不声称完成原理图/PCB 电气一致性验证。[case-olimex-b1-sch]

官方 README 分开规定：硬件 Apache-2.0、软件 GPL3、文档 CC BY-SA-3.0；根 LICENSE 只证明 Apache-2.0 文本，不能据此给仓库所有内容统一贴 Apache 标签。[case-olimex-readme]、[case-olimex-license] 本项目研究其映射边界，不直接拷贝 PoE 电源或整板布局。复杂 PoE、RF 与隔离相关设计不适合作为第一块简化 MCU 验证板的默认功能。

## 2. 四层 MCU 设计的厂商证据

已实际读取 Espressif ESP32-S3 官方 `PCB Layout Design` HTML。它推荐四层，并明确第二层保持完整 GND、第三层电源及少量信号时仍要保证 RF/晶振下方参考地、底层少量走线；还允许在条件满足时使用两层。这说明“给板子设成四层”与“参考平面/回流设计正确”是两件事。[case-esp32-s3-layout]

可转为带适用条件的规则：

- ESP32-S3 USB 差分阻抗目标为 90 Ω±10%；尽量减少换层，必要换层处加入一对接地回流过孔，保持下方连续参考面。实际线宽/间距必须结合制造商指定叠层求解，不能从目标阻抗直接猜一个固定 mil 数。
- 芯片裸片/裸芯片外围设计与成品模组底板设计分开处理。模组天线净空、板边位置和外壳影响，与主板普通数字地规则不同。
- RF 走线目标 50 Ω，避免分支/换层；官方还列出晶振、RF、Flash/PSRAM、去耦及干扰处理。部分做法与特定封装/匹配结构有关，不能提炼成所有 MCU 的硬规则。
- USB、RF、晶振与电源线路分别生成约束与检查项；不能因为全板 DRC 清零，就宣称阻抗、射频或供电完整性通过。

本次未取得或验证四层 MCU 的实际嘉立创工程，也未做 SI/PI、阻抗仿真或实板测试。以上是厂商文档规则，工程效果仍需相应证据。

### 多层实物工程补充：HackRF One（4 铜层，MCU + RF）

在用户指定后追加查找并实际读取 Great Scott Gadgets 官方 HackRF One PCB 与 MCU 层次原理图。对应官方 README 明确写为四层、1.6 mm，层序为 front `C1F`、内层 `C2`、内层 `C3`、back `C4B`。PCB S-expression 中相应铜层为 `F.Cu`、`In1.Cu`、`In2.Cu`、`B.Cu`。源工程版本 `20211014`，板厚记录 `1.6116 mm`。

2026-11-22 又从同一官方 Git 树下载并以 Git blob SHA-1 校验 root、baseband、frontend 三张 KiCad 原理图、工程设置、缓存/自定义符号和库表。工程完整性检查已扩展到可导入包；这一步仅确认文件来自记录的 blob，尚未证明嘉立创能完整导入或全层次网表映射正确。

`snapshots/` 中 PCB 顶层结构解析出 437 个 footprint、3817 条 segment、498 个 via、380 个 net 定义、9 个 zone。segment 分布为 F.Cu 2848、B.Cu 925、In1.Cu 29、In2.Cu 15。区域包括 In1.Cu 的 GND，以及 In2.Cu 的 VCC、VAA。这是真正含内部铜层走线和网络铜区的多层工程证据，不仅是项目说明文字。[case-hackrf-one-pcb]

README 还列出该板当时的叠层：外层铜 0.035 mm、内层铜 0.0152 mm；介质 0.2104/1.065/0.2104 mm，7628 prepreg，Er=4.6±0.1。README 记载其 50 Ω±5% 设计与 11.55 mil microstrip。它可以验证多层工程数据结构能否完整解析（层号/层名映射、跨层对象、分层 net/zone、工程版本/栈厚）并展示这些值如何依赖一份具体叠层。[case-hackrf-one-readme]

这是宽带 SDR 射频设备，含 LPC4320 MCU，不是初始 MCU 控制板的布局范本，也不代表这些古早制造备注适用于当前嘉立创订单。只把它用作**多层数据结构解析与层序映射回归用例**；器件布局/射频设计另按相应芯片和天线要求复核。其 README、PCB、MCU 原理图与许可证使用各自的 Git blob SHA-256/抓取记录固定溯源。[case-hackrf-one-mcu-sch] 仓库许可证为 CERN-OHL-P v2。[case-hackrf-one-license]

### 层数误判负例：Adafruit Feather STM32F405 Express

实际读取 Adafruit Eagle `.brd` XML，而非只看网页产品介绍。此文件的 `layerSetup` 为 `(1*16)`；板文件虽声明 Eagle 的 1 到 16 层编号范围，实际走线 wire 仅分布于 1 与 16 层各 588、227 条（加 1 个双面各一的铜区）；当前板实际是**两层**。README 和 PCB 确实包含 STM32F405R、USB-C D+/D− 和实际功能外设。[case-adafruit-f405-pcb]

这提醒插件不能用“格式支持 16 层”或图形图层表中出现内层名称来推断实际叠层。每个 EDA 格式都应同时解析：板文件当前启用的层序/叠层定义、实际铜图元所在层、必要时板层配置；若不同来源互相冲突，就标记不确定并停止自动映射。Adafruit 许可证为 CC BY-SA 3.0，复用工程内容应保留署名及相同方式共享条件。[case-adafruit-f405-license]

## 3. 工具选择与嘉立创适配界限

| 工具 | 实际读取证据 | 能为本项目提供什么 | 目前不能承诺什么 | 许可 |
|---|---|---|---|---|
| 嘉立创 EDA 专业版 | 由 EDA 研究分支单独核验 | 应作为主编辑器与最终原生 DRC/导出环境 | 本分支未连接用户专业版实例 | 见 EDA 研究 |
| KiCad CLI | 官方 9.0 CLI 手册 | 格式转换研究的旁路、可机器读取的 DRC/ERC/制造文件生成模式 | 不是嘉立创专业版 DRC；未安装/运行；9.0 文档不能证明可读取 KiCad 10 文件 | 文档 GPL v3+ 或 CC BY 3.0+ |
| Freerouting | 官方 README、LICENSE | 本地候选布线引擎、DSN→SES、CLI 与 MCP 参考 | 未证明专业版的 DSN/SES 无损往返，不能替代布局/约束/SI/PI | GPL-3.0，服务条款独立 |
| tscircuit | 官方 README、LICENSE | 把元件/网络/布局写成代码的产品参考，制造文件导出模式 | 未证明能双向编辑嘉立创专业版原生工程 | MIT |

KiCad 的 `pcb drc` 支持 JSON、`--schematic-parity` 和 `--exit-code-violations`。最后一个选项启用时，文档规定无违规返回 0，有违规返回 5；不加它时，不能凭进程成功退出就证明板子合格。`sch erc`、Gerber、Excellon 钻孔等也有 CLI 命令。这是一种可借鉴的验收接口设计，仍需嘉立创自己的规则结果作为主证据。[case-kicad-cli-9]

Freerouting 官方 README 明确输入 `.dsn`、输出 `.ses`，`-de`/`-do` 指定输入输出。读取时的 README 已列 MCP 与本地执行模式。因而“有 MCP”本身不是本项目的差异，差异应是**可靠理解原理图/约束，控制专业版，保留设计意图并验证结果**。若研究使用 Freerouting，先做包含板框/禁布区/层/网络类/锁定线路/过孔的往返测试，再考虑接入；自动布线结果需要原生 DRC 及约束检查。[case-freerouting-readme]、[case-freerouting-license]

tscircuit 以 React/TypeScript 表达元件、pin 与 net；README 给出预览及 Gerber、BOM、坐标导出能力。这适合参考“结构化电路中间表示”和可重复生成的体验，但 Gerber 是制造输出，不足以证明专业版中元件、规则与网络均可编辑、无损保留。[case-tscircuit-readme]、[case-tscircuit-license]

## 4. 第一阶段应具备的测试，而非口头“会画板”

下面是建议验收用例；本次没有执行这些 EDA 行为测试。

| 用例 | 输入/触发 | 期望证据 |
|---|---|---|
| 小型 MCU 端到端 | 用户确认的原理图、板框、叠层、封装与电源要求 | 专业版可编辑工程；网络/引脚映射差异为空；原生 DRC 结果可追溯；导出制造资料 |
| 重复物理焊盘 | RP2040 U3 的多个 57/GND，或 OLIMEX U4 的多个 33/GND | 所有物理焊盘保留，网络一致，无错误去重/短接 |
| 机械孔与外壳 | 无编号 NPTH、同号屏蔽壳焊盘 | 机械孔保持机械属性；屏蔽焊盘保留网络，不擅自归地 |
| 引脚换接 | 在测试副本中交换 QSPI_SD0/SD1 或 USB D+/D− | 原理图到 PCB 一致性检查能报差异，并指出器件/焊盘/网络；不能只做网名数量比较 |
| 底面器件变换 | 把测试器件放到底层并改变旋转 | 保存/重开后坐标、角度、层、镜像和引脚方向一致 |
| 四层参考面 | USB 下方故意放参考面割缝，或在关键处换层且没有回流过孔 | 规则审查指出连续性/回流问题；注明这类检查是否为几何启发式；不冒充 SI 仿真 |
| 原理图增量 | 已布线工程增加/修改一个元件或网络 | 通过专业版更新机制仅改变必要对象，保留锁定器件/线路与已有设计意图 |
| 叠层变更 | 修改板厚、介质厚度或铜厚 | 原阻抗结论失效并重算/重新确认，不沿用旧线宽结论 |
| 工具故障 | 缺版本、超时、API 返回空、DRC 未实际运行 | 状态为失败/未验证；不得返回“设计通过” |
| 输出复核 | Gerber、钻孔、BOM、坐标导出 | 板框闭合、层序/数量、PTH/NPTH、原点/单位/底面角度、器件数量一致；专业版重新打开设计不丢对象 |
| 多层源格式解析 | HackRF KiCad 20211014 四铜层文件，C1F/C2/C3/C4B 映射 | 解析为 F.Cu/In1.Cu/In2.Cu/B.Cu，统计实际内层 segments/zones 与层名/Net 一致；不能将源板上的堆叠厚度默认为订单栈叠 |
| Eagle 实际层数 | Adafruit STM32F405 `.brd`，`layerSetup=(1*16)` | 识别为仅 1/16 层实际铜走线的两层板，证明不能将 16 这个 Eagle 层范围误读成 16 层制造叠层 |

### OpenEMG 公共 Pro 工程候选预检

依据固定 commit 的 OpenEMG 上游 README、硬件许可证、AFE 工程说明和 enclosure 说明快照：[case-openemg-project-readme]、[case-openemg-hardware-license]、[case-openemg-afe-project-readme]、[case-openemg-enclosure-readme]、[case-openemg-pro-epro2-artifact]。公开发布了 EasyEDA Pro `.epro2` 双板归档、四层 AFE KiCad 转换工程、制造文件和硬件许可。上游 README 将主控板标注为 6 层、AFE 标注为 4 层，并报告设计/人工审核状态；这些声明不替代本项目自己的连接、机械和几何预检。

固定 commit 的 `.epro2` ZIP CRC 检查通过。解析器对 Pro 日志中的裸空 PAD_NET payload 曾报错；将其保留为显式空字符串 tombstone 候选后，归档可解析，并把 2,729 条同类历史记录合并为一条警告。后续对当前 COMPONENT、实例 Footprint UUID、Footprint PAD primitive ID 与 PAD_NET composite ID 的精确关联识别出 stale 空网 PAD_NET。1,541 项旧 orphan 结构错误已通过 active/stale 区分修复，且未丢弃任何原生记录。未匹配的非空网 PAD_NET 保持活动并导致结构错误，缺失 PAD number 仅从完全匹配的 Footprint PAD primitive ID 解析。

OpenEMG 的 .epro2 当前生成 72,649/72,649 记录保留通过、PCB-IR structural error 为 0。6 层主板当前有128个组件、429个活动物理 Pad；4层 AFE 有150个组件、561个活动物理 Pad。六层板 1,359 条 raw PAD_NET 中930条被留作 stale 空网历史项；AFE 2,628 条中2,067条为 stale 空网项。AFE 的 schematic-to-PCB 声明比较仍 partial，16个原理图 Pin 未决，23个键存在歧义，并有674个连接分区冲突。实例身份比较的150个 Unique ID 和 Device UUID 均匹配；36个 Footprint instance UUID 与原理图声明不同，需要器件 Pin-to-Pad crosswalk 源来作最终解释。未经证实的映射未用于修复连接，也未生成布局输入或候选。当前哈希绑定分析见忽略目录 `local/board-challenges/analysis/openemg-v001-dualboard-padnet-reconciled-preflight-v7-2026-11-29.json` 与 AFE 分区记录。

KiCad AFE 转换版的 150 个板上器件有 16 个逻辑 Pin 缺少 Net 且无显式 No-Connect。PCB 对照仍有 150 个 SCH/Board 器件身份差异、150 个 Footprint 身份差异和 7,393 项 Net 差异；150 个 Footprint 均没有当前提取器能识别的 courtyard。主控 KiCad 转换版还存在 37 个未决 Pin 和开口 Edge.Cuts 边界。它们不能作为当前 G1 placement input。哈希绑定聚合预检和完整诊断仅保存在 ignored `local/board-challenges/analysis/openemg-v001-dualboard-preflight-v2-2026-11-29.json`。

官方 Pro 本地归档转换动作要求 blank 且 half-offline/offline 的 Pro session。当前空白 headless session 的固定动作返回 `online=true`，因此在读取归档前拒绝导入，EPRJ3 目标目录不存在。结果记为 `precondition_failed_no_project_created`，`retry_allowed=true`，归档未上传账户。只有把 Pro session 切换到要求的本地模式后，才能继续检查 Pro 实际导入的双板网表、Device/Footprint 绑定及独立副本布局能力。

比较指标应至少分别记录：引脚级网络一致性、未连线/短路数量、DRC 违规与已批准豁免、关键约束覆盖率、证据来源、人工返工量。线长/过孔数量属于质量指标，不足以替代电气和制造约束。高质量通过不能仅由“线都连上了”决定。

## 5. 本阶段留下的问题

1. 用户尚未指定 MCU 型号、封装、原理图与具体专业版版本；RP2040 只是候选参考，不能替用户确定产品电路。
2. 四层实际叠层、阻抗及制造能力以计划订单为准；不从开源板反推当前嘉立创可制造边界。
3. 两个 MCU 控制板参考（RP2040 与 OLIMEX ESP32-PoE）是两层；HackRF 是已核实的四层 MCU+RF 工程，但只适合作为多层结构解析/层序回归，不应拿来直接替代四层 MCU 控制板方案。任何从两层改成四层的设计都要明确“复用已核对原理图、重新设计层叠和布局”，并补充专业版原生工程及完整验证证据。
4. 源格式版本必须绑定。本次官方 RP2040 示例已经是 KiCad 10；读到 KiCad 9 CLI 手册不能推出本机有兼容工具。
5. 所有第三方内容的完整快照仅本地研究保存；远程仓库保留原创总结、短证据、摘要与 SHA-256。实际将源设计/代码纳入插件时再按明确的许可证保留声明。

## 来源索引

各 `[case-…]` 为 [sources.json](sources.json) 中唯一 ID。该文件逐条记录实际快照路径、原始 URL、SHA-256、抓取时间、具体主张和局限；案例计数可用 [inspect_hardware.py](inspect_hardware.py) 在本地快照上重算。完整下载文本位于 `snapshots/`，缺少快照的全新克隆仍可通过这些 URL 和内容哈希核对资料来源。

### Samtec TSW 连接器资料使用范围

RP2040 BOM 将 J2 列为 Samtec TSW-102-07-G-S，将 J3/J4 列为 TSW-118-07-L-D。对应 Samtec 官方产品页只用于核对料号。Samtec SSW/TSW 系列规格书第 6 页限制该资料作工程、制造或其他项目用途，除非获得书面许可。该 PDF 仅本机留存为许可限制记录，未将尺寸、配合公差或机械性能用于 G1 求解器、规则包或候选晋级。

连接器外部配合件、插入/电缆空间、机壳净空、安装孔与机壳基准以及整板装配朝向仍未知。允许用于当前案例几何提取的焊盘和 courtyard 继续来自 MIT 许可的 Raspberry Pi/KiCad 源工程，并只描述板上 footprint 几何。该来源不能替代外部配合和机壳约束。记录为 [case-samtec-tsw-102-07-g-s-product-page]、[case-samtec-tsw-118-07-l-d-product-page] 和受限的 [case-samtec-tsw-series-product-spec-restricted]。

对哈希绑定输入中的源 PCB 局部 geometry 独立汇总后，J2 为两个 plated through-hole Pads，courtyard 为 5.08 × 2.54 mm；J3/J4 各为 36 个 plated through-hole Pads，courtyard 为 45.72 × 5.08 mm。该观察只验证板上 footprint，未把焊盘号阵列推断成用户未指定的 mating connector 方向。详细摘要与源哈希位于 ignored `local/board-challenges/analysis/rp2040-connector-footprint-source-audit-2026-11-29.json`。

### AgentDeck V1 RP2040 机械资料补充候选 — 2026-12-02

固定上游提交 `3fe3ce7d8ace344d536a906a8daf48a3563e52d6` 提供 95 × 95 mm 四层 RP2040 控制板、KiCad 原理图/PCB/工程、参数化外壳生成器、STL 与 Blender 组装模型。设计说明给出四层用途、1.6 mm 板厚、四个 M2.5 安装点和 3.0 mm 无铜净空。外壳生成器还记录了板到外壳壁的装配间隙与 USB-C 插头/线缆余量模型。参考资料只作为机械挑战候选，没有将原 PCB 的元件摆位或走线交给布局优化器。

该项目比当前 RP2040 Minimal R3 多提供了外壳和插头配合意图，但其配合仅通过 Blender 检查，外壳尚未打印或实物装配。USB 目标 90 Ω 在设计说明中被标为 1.6 mm 板上的已知阻抗折衷，未见完整压合参数、受控阻抗证明、热/PI 验收目标或板级测试。硬件和外壳按 CERN-OHL-S-2.0，文档按 CC-BY-4.0，软件按 MIT；第三方封装、3D 模型与厂商资料需分别遵循其许可。因缺少物理验证且原理图到板级映射还需独立确认，它只作为补充研究候选，不替换当前活动挑战。来源为 [case-agentdeck-v1-readme]、[case-agentdeck-v1-design]、[case-agentdeck-v1-enclosure-generator]、[case-agentdeck-v1-license-scope] 与 [case-agentdeck-v1-hardware-license]。

### Koppar LTE Modem 四层 RP2040 补充挑战 — 2026-12-02

固定上游提交 112cc3e7b8e837dd3ebaec7917814ccd45ad42df 的 README、设计 Review、CERN-OHL-P v2 LICENSE 和 KiCad 文件清单已哈希登记。README 描述 85 × 65 mm 的四层 KiCad 10 RP2040 控制板，指定 JLC04161H-3313、1.6 mm 为其制造场景，并报告 Rev B 已制造、组装和功能 bring-up。Review 记录 USB 90 Ω 类差分对、按该叠层估算的天线馈线阻抗、SIM 卡口的板边方向以及约 2 A 发射脉冲供电需求。这些是该项目条件下的作者资料和测量记录，不能直接作为当前挑战的工艺或器件规则。

README 引用 LCSC/EasyEDA 上的 USB-C 和 nano-SIM 3D 模型，文件没有包含在 KiCad 源树中，第三方使用条款需单独核实。仓库没有外壳 CAD、板到机壳基准、完整线缆/天线访问包络、温升测试或 PI 验收目标。Review 的早期 bring-up 记录写明该阶段尚未装 EC25 模块，后续 README 报告了模块安装后的功能测试，两个状态按日期分别保留。该来源没有 JLCEDA Pro Device/Footprint/Pin-to-Pad 交叉映射。

kicad-source-manifest.json 仅保存固定 commit 下 KiCad 源文件路径、大小和流式 SHA-256。没有读取或存档原理图/PCB 的坐标与走线内容，也没有把参考几何送入布局器。它保留为四层、RP2040、电源和实物验证的补充挑战候选，未替换当前活动输入。来源为 [case-koppar-lte-modem-readme]、[case-koppar-lte-modem-review]、[case-koppar-lte-modem-license] 与 [case-koppar-lte-modem-kicad-manifest]。

### USB-IF 直插 Micro-B 护套边界

Minimal R3/S1 选用的 Micro-B 插座可按 USB-IF Rev 1.01 图 4-5 核查标准直插插头的横向包胶尺寸。包胶宽度最大 10.6 mm、高度最大 8.5 mm。将其转为目标板布置约束还缺机壳基准、开口、线缆行程及装配公差。该图只供本地核读，来源记录保存官方归档路径与哈希。[来源和许可](../../wiki/sources/cases-research.md#case-usbif-micro-b-plug-overmold)

### SparkFun MicroMod RP2040 四层机械接口补充挑战 — 2026-12-04

SparkFun 的官方 EAGLE 源归档提供一块 22 × 22 mm 的四层 RP2040 模组和 keyed MicroMod M.2 卡边连接器。原理图、PCB、连接器封装和明确的 Device.connect Pin-to-Pad 映射均在同一归档中。PCB 源文件将层序写为 (1+2*15+16)，板框图明确标注 0.8 mm 和四层设计。官方尺寸图给出板框包络和连接器缺口，官方 hookup guide 说明该模组通过 M.2 安装到 carrier，并给出 MicroMod pinout。板框、层数和卡边接口可为布局问题提供比 RP2040 Minimal 更多的机械与分层输入。

本地 EAGLE 提取器读取了源原理图和源 PCB，器件 Device.connect 映射存在，所有已声明连接的 Pad-Net 与 Net 分区比较均无差异，但整体比较状态为 fail。原因是七个未连接的逻辑引脚和物理 Pad 没有显式 NC 记录，另有六个板上物理 Pad 不在原理图映射清单内。EAGLE 几何适配器也尚未提供完整、已验证的封装 courtyard。因此不能把该源直接宣称为完整的 placement 输入或网表通过。仅限本机的哈希绑定提取摘要为 ignored local/board-challenges/analysis/micromod-rp2040-eagle-source-check-v1.json。

该来源补足了板框、四层声明、板厚标注、M.2 卡边接口和封装级 Pin-to-Pad 源证据，但仍没有选定 carrier/外壳及装配方向、容差堆叠、当前订单压合结构、受控阻抗测试、热验收或 PI 验收条件。SparkFun 产品页在检索时标注该产品已退市。该板可作为机械/多层/EAGLE 解析的补充 challenge，不替换电气比较更干净的当前 RP2040 Minimal 输入。来源为 [case-sparkfun-micromod-rp2040-eagle-design-files]、[case-sparkfun-micromod-rp2040-board-dimensions]、[case-sparkfun-micromod-rp2040-hookup-guide] 与 [case-sparkfun-micromod-rp2040-product-status]。
