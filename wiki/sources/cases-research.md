# 硬件案例与工具来源

本批次已实际读取的记录见 [来源清单](../../research/cases/sources.json)，综合结论见 [研究正文](../../research/cases/findings.md)。完整快照本地保存，公开仓库保留元数据、短证据和原创总结。案例用来建立解析回归和规则适用边界，并不表示嘉立创可直接导入。

## case-esp32-s3-layout

[Espressif ESP32-S3 Hardware Design Guidelines — PCB Layout Design](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32s3/pcb-layout-design.html)

读取时间：2026-11-21T08:07:16.136856+00:00。

具体主张：
- 官方推荐四层：顶层信号/元件，第二层完整地，第三层电源/少量信号并保证 RF/晶振下方地，底层少量信号。
- USB 差分阻抗 90 Ω±10%，尽量少换层，必要换层处配置一对地回流过孔，保持连续参考面。
- RF 走线目标 50 Ω，模组天线位置、净空和外壳影响需要独立考虑。

适用限制：
- 芯片/模组适用条件不可混同，不能把 ESP32-S3 个别线宽、净空和等长数值推广给任意 MCU。
- 未在本项目进行 SI/PI 仿真或射频实测。

本地证据：`research/cases/snapshots/esp32-s3-guide.html`；SHA-256：`92318f21920eb2fc7d2ea0dc158c27edaa735e467a45b0f4e648759feaccc7a6`。权利信息：Espressif 文档版权；仅本地研究快照，未确认可整体再分发许可证。。

## case-kicad-cli-9

[KiCad 9.0 Reference Manual — Command-Line Interface](https://docs.kicad.org/9.0/en/cli/cli.html)

读取时间：2026-11-21T08:09:15.101664+00:00。

具体主张：
- pcb drc 支持 JSON 报告、--schematic-parity 和 --exit-code-violations。
- 使用 --exit-code-violations 时发现违规返回 5，零违规返回 0。
- sch erc、PCB Gerber、Excellon 钻孔等导出可由 CLI 执行。

适用限制：
- 仅适用于 KiCad 格式和匹配的版本；不是嘉立创专业版 DRC 接口。
- 本次只读取文档，没有安装或运行 KiCad；不能声称已对下载工程执行 DRC。

本地证据：`research/cases/snapshots/kicad-cli.html`；SHA-256：`80aff1768f5a9eb7194c534b542e19260fe7132ccf82aa575b2ac2480bf6d408`。权利信息：GNU GPL v3+ 或 CC BY 3.0+，文档版权 The KiCad Documentation Contributors。。

## case-freerouting-readme

[Freerouting — README](https://api.github.com/repos/freerouting/freerouting/readme)

读取时间：2026-11-21T08:09:11.905083+00:00。

具体主张：
- 核心导入 Specctra/Electra DSN、导出 SES，支持 CLI/GUI/API。
- README 提供 MCP 路径及本地执行模式。
- CLI 的 -de / -do 分别指定输入设计与输出会话。

适用限制：
- 未验证嘉立创专业版能无损 DSN→SES 往返。
- 自动布线不会代替器件布局、层叠设计、阻抗、回流和最终 DRC。
- 远程 API beta、申请密钥及成本条件不能当成本地必备。

本地证据：`research/cases/snapshots/freerouting-readme.txt`；SHA-256：`f31de0dec1e4dee27e4f46ad8befa289697789a55c2cbdc9617d3cd236add17e`。权利信息：GPL-3.0，另见同仓库 LICENSE；API 服务条款独立。。

## case-freerouting-license

[Freerouting — GNU GPL v3 license](https://api.github.com/repos/freerouting/freerouting/license)

读取时间：2026-11-21T08:09:13.065121+00:00。

具体主张：
- 仓库 LICENSE 文本为 GPL Version 3。

适用限制：
- 开源工具许可证不等同于公开在线服务免费或无条件可用。

本地证据：`research/cases/snapshots/freerouting-license.txt`；SHA-256：`e1c0ad728983d8a57335e52cf1064f1affd1d454173d8cebd3ed8b4a72b48704`。权利信息：GNU GPL Version 3，需按具体集成与分发方式评估义务。。

## case-tscircuit-readme

[tscircuit — React for Circuits README](https://api.github.com/repos/tscircuit/tscircuit/readme)

读取时间：2026-11-21T08:09:14.200990+00:00。

具体主张：
- TypeScript/React 描述元件和网络，支持电路与 PCB 预览及制造文件导出。
- README 的电阻分压示例明确以 pin 与 net 表达连接，并给出 Gerber、BOM、坐标导出能力。

适用限制：
- 未核验嘉立创专业版原生工程双向编辑接口。
- 生成 Gerber 不能证明可编辑工程、器件映射、网络规则及布线在嘉立创内一致。

本地证据：`research/cases/snapshots/tscircuit-readme.txt`；SHA-256：`816864ac4c228f53abb7363a6f1dbf814d0c222eca32007f2c11680a4676a937`。权利信息：MIT，另见同仓库 LICENSE。。

## case-tscircuit-license

[tscircuit — MIT License](https://api.github.com/repos/tscircuit/tscircuit/license)

读取时间：2026-11-21T08:10:22.644679+00:00。

具体主张：
- 许可证授予使用、复制、修改和分发权限并要求保留版权与许可声明。

适用限制：
- 下游元件库、数据服务与其他依赖需各自核对。

本地证据：`research/cases/snapshots/tscircuit-license.txt`；SHA-256：`a5f5fb24026081322e48c6de970de4300dbc516fcddf02468d74b3978909f156`。权利信息：MIT，Copyright (c) 2024 tscircuit Inc.。

## case-olimex-readme

[OLIMEX ESP32-PoE — README](https://api.github.com/repos/OLIMEX/ESP32-POE/git/blobs/da9d68bc2eff66a164cebf9859826f8ae5cee5b4)

读取时间：2026-11-21T08:10:20.966644+00:00。

具体主张：
- 项目是带 Wi-Fi/BLE/Ethernet 和 PoE 的 ESP32 开发板。
- README 对硬件、软件、文档分别声明许可证，不能用根 LICENSE 覆盖全部资料。

适用限制：
- 包含 PoE 电源等复杂功能，不推荐完整照搬为第一块四层 MCU 验证板。

本地证据：`research/cases/snapshots/olimex-readme.md`；SHA-256：`420a6bcdddc0b7ef5fcb0f3bd6b60e15e184175c49d92e1c2dbc76ed3bdfee6c`。权利信息：硬件 Apache 2.0；软件 GPL3；文档 CC BY-SA 3.0。。

## case-olimex-license

[OLIMEX ESP32-PoE — Apache License 2.0](https://api.github.com/repos/OLIMEX/ESP32-POE/git/blobs/261eeb9e9f8b2b4b0d119366dda99c6fd7d35c64)

读取时间：2026-11-21T08:10:20.938119+00:00。

具体主张：
- 根 LICENSE 为 Apache 2.0，与 README 的硬件许可声明对应。

适用限制：
- 软件和文档分别按 README 所列许可证处理。

本地证据：`research/cases/snapshots/olimex-license.txt`；SHA-256：`c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4`。权利信息：Apache License Version 2.0。。

## case-olimex-b1-pcb

[OLIMEX ESP32-PoE B1 — KiCad PCB](https://api.github.com/repos/OLIMEX/ESP32-POE/git/blobs/943faf085f3b16eef4afc14ccbc1350e22915ffd)

读取时间：2026-11-21T08:10:21.441327+00:00。

具体主张：
- 实际解析两铜层 F.Cu/B.Cu，板厚 1.6 mm，123 个 module，133 条 net 声明包含空网。
- 实际解析 2429 个 segment、176 个 via。
- U4 的重复焊盘号 33 同接 GND；USB-UART1 有同号外壳焊盘与无编号 NPTH。

适用限制：
- 此工程是两层，不能当作已验证的四层案例。
- 未执行电气仿真、KiCad DRC 或嘉立创导入。

本地证据：`research/cases/snapshots/olimex-b1-pcb.kicad_pcb`；SHA-256：`b2b32abbbee77ef0e9eb36abd5a0e10534105dc51c111eb88f670143e7b33720`。权利信息：硬件 Apache-2.0；本项目仅研究，不直接作为新设计。。

## case-olimex-b1-sch

[OLIMEX ESP32-PoE B1 — Legacy KiCad schematic](https://api.github.com/repos/OLIMEX/ESP32-POE/git/blobs/ba9896b137fcd393b6b64bcb084aab49983887d1)

读取时间：2026-11-21T08:10:21.395722+00:00。

具体主张：
- 取得对应 B1 原理图文本，可与 PCB 中器件位号/网络核对。

适用限制：
- 尚未编写完整旧版原理图连通性解析器，未证明全板原理图与 PCB 电气一致。

本地证据：`research/cases/snapshots/olimex-b1-sch.sch`；SHA-256：`55461697848c71c2ed39e85998577b0a36c5d946e5a7013ac4d1531b32a102c6`。权利信息：硬件 Apache-2.0。。

## case-rp2040-pcb

[Raspberry Pi RP2040 Minimal Design Example R3 — PCB](https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip)

读取时间：2026-11-21T08:15:18.891440+00:00。

具体主张：
- 实际 PCB 为 KiCad 10.0 / version 20260206，日期 2026-07-03，板厚 1 mm，两铜层 F.Cu/B.Cu。
- 实际解析 34 个 footprint、313 个 segment、28 个 via。
- U3 RP2040 的 46/47 焊盘分别为 USB_DM/USB_DP；U2 W25Q128JVSIQ 的 1/2/3/5/6/7 对应 QSPI_SS/SD1/SD2/SD0/SCLK/SD3。

适用限制：
- 官方当前示例是两层；本项目目标四层重布局需独立验证。
- KiCad 9 文档不足以保证兼容这个 KiCad 10 源文件。

本地证据：`research/cases/snapshots/rp2040-RPI-RP2040-MINIMAL_R3-S1.kicad_pcb`；SHA-256：`f6c8e633a567ca884b269dc7ec934bebbce28534d0fdb84623a007840a01a471`。权利信息：MIT，包内 LICENSE.txt 明确，Copyright (c) 2026 Raspberry Pi Ltd。。

## case-rp2040-schematic

[Raspberry Pi RP2040 Minimal Design Example R3 — schematic](https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip)

读取时间：2026-11-21T08:15:18.893440+00:00。

具体主张：
- 取得同包对应 MCU、USB、QSPI 外部 Flash 和调试原理图文本。

适用限制：
- 仅查看文本关键内容，未运行 ERC 或完整网络提取。

本地证据：`research/cases/snapshots/rp2040-RPI-RP2040-MINIMAL_R3-S1.kicad_sch`；SHA-256：`b72204fe19d41573968c9c9178403c5ad20262923d339846dd24dffdd6306c25`。权利信息：MIT，包内 LICENSE.txt 明确，Copyright (c) 2026 Raspberry Pi Ltd。。

## case-rp2040-project

[Raspberry Pi RP2040 Minimal Design Example R3 — project settings](https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip)

读取时间：2026-11-21T08:15:18.891440+00:00。

具体主张：
- 取得与 PCB/原理图同包的 kicad_pro 工程设置，可用于版本/规则来源研究。

适用限制：
- 不能把该示例的规则值直接映射成当前嘉立创订单能力。

本地证据：`research/cases/snapshots/rp2040-RPI-RP2040-MINIMAL_R3-S1.kicad_pro`；SHA-256：`0d871e3c2f2c76fd2141c46c03371d295adff3d63da2477bc3840ed9aedfe6d6`。权利信息：MIT，包内 LICENSE.txt 明确，Copyright (c) 2026 Raspberry Pi Ltd。。

## case-rp2040-bom

[Raspberry Pi RP2040 Minimal Design Example R3/S1 — BOM](https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip)

读取时间：2026-11-29。源包 BOM 的 J1 行将 Manufacturer-PN 写为 10103594-0001LF，Manufacturer 写为 Amphenol。

适用限制：
- BOM 证明原设计选用料号，不证明当前生产修订、封装实物或整机机壳适配。

本地证据：`research/cases/snapshots/rp2040-RPI-RP2040-MINIMAL_R3-S1_BOM.xlsx`；SHA-256：`7388ee7e75a497553225aed9d118cdc4a150b8b552f87e86315d116795273287`。权利信息：随包 MIT 许可。

## case-rp2040-hardware-design-guide

[Hardware design with RP2040 — official hardware design guide](https://datasheets.raspberrypi.com/rp2040/hardware-design-with-rp2040.pdf)

读取时间：2026-11-29T09:20:39Z。35 页指南，revision history 最新项为 24 August 2026。

具体主张：
- §2.1.2 建议 RP2040 电源脚采用 100 nF 去耦且靠近电源脚，同时展示为 QFN 扇出共享相邻去耦电容的布局取舍。
- §2.1.3 要求 VREG_IN 和 VREG_OUT 各配置靠近的 1 μF 电容，并满足 ESR 条件。
- §2.3 建议 XIN/XOUT 晶体回路尽量短，给出 ABM8-272-T3 推荐及负载/驱动条件。
- §2.4.1 指出 27 Ω USB 串联终端 R3/R4 靠近 RP2040。90 Ω 估算仅针对 1 mm 双层板、0.8 mm 线宽、0.15 mm 间距及全程连续地参考。
- §2.4.2 描述连接器地脚的回流用途。

适用限制：
- 定性 proximity 建议仅支持软关系，不导出数值硬阈值。
- USB 几何估算不适用于本项目签核四层目标阻抗。目标叠层仍需计算和验证。
- 指南未提供本挑战安装孔机壳基准、该 USB 插头/机壳净空或外部 NCP1117 热校核。
- §3.5 的孔和 USB keepout 面向 Pico/Pico W 模组载板，不可套用于独立最小板。

本地 PDF 的 SHA-256 为 `51c4f430153fcdbf3209d9b3b41662c8527ff0150bc25777e3fcd6f5221a1c19`。第 2 页标明 Release 2，构建日期为 2026-08-20，标识为 `0444806419d7`。文档采用 CC BY-ND 4.0，版权归 Raspberry Pi Ltd，同页法律说明将资源使用限定于 Raspberry Pi 产品。本项目原件仅本地保存。

## case-usbif-micro-b-plug-overmold

USB-IF《Micro-USB Cables and Connectors Specification》Rev 1.01 的 §4.5.2 要求包胶满足对应图纸。第 18 页图 4-5 的正交视图给出直插 Micro-B 插头模塑护套最大宽度 10.6 mm、最大高度 8.5 mm。图注 3 要求遵守最大尺寸，具体外形为参考。Minimal R3/S1 的 J1 是此类插座。将这个截面用于机壳检查还需要插座到壳体的装配基准、线缆沿插入轴的形状与行程、壳体开口和公差。[USB-IF 官方资料包](https://www.usb.org/document-library/usb-20-specification)

第 2 页仅许可内部复制。规范原件留在 Git 忽略的快照目录；压缩包、PDF 哈希及归档成员路径收录于项目来源清单。[来源清单](../../research/cases/sources.json)

## case-amphenol-10103594-mechanical-drawing

[Amphenol 10103594-0001LF Micro-USB B Receptacle — mechanical drawing](https://www.lcsc.com/datasheet/C428495.pdf)

读取时间：2026-11-28T12:25:01+00:00。LCSC 数据页料号为 C428495，下载的图纸产品号与挑战 BOM 中的 Amphenol 10103594-0001LF 一致。图纸为 2010 Rev A。

具体主张：
- 展示连接器外形、推荐 PCB pattern、端子布置和 `PCB END` 基准。
- 推荐图中的信号端子间距 0.65 mm、宽 0.40 mm、长 1.75 mm，与挑战布局输入的 J1 信号焊盘几何吻合。
- 图示标注前端信号端子/外壳共面度最大 0.08 mm。

适用限制：
- 这是分销商托管的旧版厂商图纸副本，未独立确认其当前修订状态。
- 图中没有完整插头插入净空、机壳装配基准、板级朝向选择、全板旋转限制或安装孔机壳坐标。
- 该资料只能支持 J1 封装和 PCB 端基准，不能单独核准候选布局或整体机械制造规则。

本地证据：`research/cases/snapshots/amphenol-10103594-0001lf-datasheet-2026-11-28.pdf`；SHA-256：`e119d95457dcdcda632b90b3be38ee6ec44b97191be37b54b5b56745e4d5611e`。权利信息：图纸版权/再分发许可未核实，仅作为本地研究快照保存。

### 当前 LCSC 产品页复核 — 2026-12-01

[LCSC 产品页](https://www.lcsc.com/product-detail/USB-Connectors_Amphenol-ICC-10103594-0001LF_C428495.html)仍识别相同的 10103594-0001LF，并链接同一份 LCSC 托管的一页 PDF。下载字节与上述本地 2010 Rev A 图纸 SHA-256 完全一致，未发现更新的制造商托管图纸。产品页只作为当前分销产品身份与资料链接的证据，没有从商品文案导出布局尺寸。

本地 HTML 快照：`research/cases/snapshots/amphenol-10103594-product-page-2026-12-01.html`；SHA-256：`ee48f5ca14a6da561bb2242a2f0de1f3ab3bc3617e0bc97f9d66c878262a1400`。页面再分发条款未核实，保留为本地研究快照。完整来源元数据见 `case-amphenol-10103594-product-page`。

## Samtec TSW 连接器资料使用范围

RP2040 BOM 将 J2 列为 Samtec TSW-102-07-G-S，将 J3/J4 列为 TSW-118-07-L-D。Samtec 当前产品页确认 J2 为 2 针单排、J3/J4 为 36 针双排、0.100 in 通孔系列，并列出 `.230 in` post 与 `.430 in` overall length。TSW-118 页面列出 SSW-118-01-L-D 和 SLW-118-01-L-D 为 mating-product 候选；挑战 BOM 没有指定实际配套插座、电缆或外壳。产品页要求最终设计对照 Series Print。通用 Series Print 与 SSW/TSW 规格书声明未经书面许可不得用于其他工程，因此没有采用它们的尺寸、配合或公差作为本挑战硬约束。

当前官方产品页快照见 `case-samtec-tsw-102-07-g-s-product-page` 与 `case-samtec-tsw-118-07-l-d-product-page`。受限 Series Print 仅作为许可限制的本地记录，没有用于 G1 布局输入、求解器约束或候选晋级。

源 KiCad footprint 几何受该开源包 MIT 许可覆盖，可描述板上封装、焊盘和 courtyard。BOM 与这些 footprint 未指定外部配合插座/线束、机壳净空、孔位相对机壳的基准和整板装配朝向；这些硬约束继续标记为未知。来源记录为 [case-samtec-tsw-102-07-g-s-product-page]、[case-samtec-tsw-118-07-l-d-product-page]、[case-samtec-tsw-series-product-spec-restricted]。

## case-rp2040-license

[Raspberry Pi RP2040 Minimal Design Example — MIT License](https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip)

读取时间：2026-11-21T08:15:18.884899+00:00。

具体主张：
- 包内 LICENSE.txt 载明 MIT、Copyright (c) 2026 Raspberry Pi Ltd，并说明实物尺寸需要自行测量核验。

适用限制：
- 不是所有 Raspberry Pi 文档均自动适用此包许可证。

本地证据：`research/cases/snapshots/rp2040-LICENSE.txt`；SHA-256：`b01f852b57e955edeb4001c02fb3a204bd7309a19d8185a6312598f977d656cc`。权利信息：MIT，包内 LICENSE.txt 明确，Copyright (c) 2026 Raspberry Pi Ltd。。

## case-hackrf-one-readme

[Great Scott Gadgets HackRF One hardware README — four-layer stackup](https://api.github.com/repos/greatscottgadgets/hackrf/git/blobs/2e7acfbf8435ccdd9a1fdf5713ff20ef2271b5ac)

读取时间：2026-11-21T08:24:42.327457+00:00。

具体主张：
- README 明确写 4 层 1.6 mm，次序 C1F/C2/C3/C4B。
- 说明外层铜 0.035 mm、内层铜 0.0152 mm；介质 0.2104/1.065/0.2104 mm，7628 介质 Er=4.6±0.1。
- README 记载 50 Ω±5% 与 11.55 mil microstrip；此值只适配所述具体堆叠，不能转抄为嘉立创叠层规则。

适用限制：
- 这是宽带软件无线电，不是常规 MCU 控制器；包含敏感 RF/USB，案例只用于层序/约束结构和原始工程解析。
- 这是仓库 READM​​E 中的制造备注，与当前 PCB 文件所有参数未独立做生产/阻抗实测验证。
- 未在嘉立创专业版导入，也未跑阻抗场求解器/制造 DFM。

本地证据：`research/cases/snapshots/hackrf-one-readme.txt`；SHA-256：`28db488a377158cc39954d2bf18bbf788fac03467462e1cb686faca2990048ae`。权利信息：该仓库声明 CERN-OHL-P v2 Permissive；实际复用需遵守该许可并保留声明。。

## case-hackrf-one-pcb

[Great Scott Gadgets HackRF One — KiCad PCB source](https://github.com/greatscottgadgets/hackrf/blob/master/hardware/hackrf-one/hackrf-one.kicad_pcb)

读取时间：2026-11-21T08:31:52.968505+00:00。

具体主张：
- KiCad 文件 version 20211014。
- 实际解析四层：F.Cu=C1F、In1.Cu=C2、In2.Cu=C3、B.Cu=C4B；板厚记录 1.6116 mm。
- 顶层解析出 437 footprints、3817 track segments、498 vias、380 net 定义、9 zones。

适用限制：
- 不是普通 MCU 控制板的简化模板；不能把 RF/电源分割示例未经判断照搬。
- 结构解析仅统计树顶层对象；未运行 KiCad DRC，也未验证原理图-板全网一致性。
- 不能依据通用 KiCad 可解析推断嘉立创原生可往返。

本地证据：`research/cases/snapshots/hackrf-one-pcb.kicad_pcb`；SHA-256：`558d73553c7c2b2ae77dad541c87e671f3b2e982306f25e6fabed8d1e879e438`。权利信息：CERN-OHL-P v2 Permissive，以仓库 LICENSE 为准。。

## case-hackrf-one-mcu-sch

[Great Scott Gadgets HackRF One — MCU schematic sheet](https://api.github.com/repos/greatscottgadgets/hackrf/git/blobs/087ea542647b7faed4cab376cb07fd8ca0586ea9)

读取时间：2026-11-21T08:25:08.182290+00:00。

具体主张：
- 仓库列为 PCB 对应 MCU 原理图页（mcu.kicad_sch），可作为工程关系追溯来源。

适用限制：
- 未解析整张多文件层次原理图，也未完成 PCB 对应所有层次页的整体连通性检查。

本地证据：`research/cases/snapshots/hackrf-one-mcu-sch.kicad_sch`；SHA-256：`de07470d47e1ab10fc6d69788aaff081043870711618897e0d83a8f0437666fa`。权利信息：CERN-OHL-P v2 Permissive。。

## case-hackrf-one-license

[Great Scott Gadgets HackRF One — CERN-OHL-P license](https://api.github.com/repos/greatscottgadgets/hackrf/git/blobs/47cbf15e5fd99625f79546a3261b9f3f3e0d9111)

读取时间：2026-11-21T08:24:42.153759+00:00。

具体主张：
- LICENSE 明确为 CERN-OHL-P v2。

适用限制：
- 条款对 covered source、署名和再分发要求需在采用源设计前逐条复核。

本地证据：`research/cases/snapshots/hackrf-one-license.txt`；SHA-256：`2ee68e63fd7f724c9d6a42a517bec9d451dca2234c9024882cc4faeaed95e499`。权利信息：CERN Open Hardware Licence v2 - Permissive。。

## case-adafruit-f405-pcb

[Adafruit Feather STM32F405 Express — Eagle board (two-layer identification negative case)](https://api.github.com/repos/adafruit/Adafruit-Feather-STM32F405-Express-PCB/git/blobs/0e9032b73f3c8115bd2fc594a8071e7838fc931c)

读取时间：2026-11-21T08:38:07.085033+00:00。

具体主张：
- Actual Eagle XML contains designrules layerSetup=(1*16), 588 signal wires on layer 1, and 227 on layer 16; each layer has one polygon. Thus the file demonstrates a two-layer board, not 16 copper layers.
- Actual board includes an STM32F405R component and USB D+/D− signals.

适用限制：
- Used only to test actual-layer parsing, not as a design to copy.
- Did not run Adafruit Eagle DRC or re-manufacture the board.

本地证据：`research/cases/snapshots/adafruit-f405-pcb.brd`；SHA-256：`9357dc1dddde01fd5e93a1eebd5ae37742d1e55f0dd7190d0b39456d39b1df5b`。权利信息：CC BY-SA 3.0; README requires attribution and ShareAlike.。

## case-adafruit-f405-license

[Adafruit Feather STM32F405 Express — license](https://api.github.com/repos/adafruit/Adafruit-Feather-STM32F405-Express-PCB/git/blobs/1d1e1d6e88579dd32086b23e95723a0f4864c22a)

读取时间：2026-11-21T08:38:07.085743+00:00。

具体主张：
- Repo license text states Creative Commons Attribution-ShareAlike 3.0 Unported.

适用限制：
- Review full ShareAlike and attribution requirements before reusing or adapting board content.

本地证据：`research/cases/snapshots/adafruit-f405-license.txt`；SHA-256：`075dad5e5fc96c27014fabc269f4f5732909cffd178a486f546d982b6cf86b74`。权利信息：CC BY-SA 3.0.。

## case-adafruit-f405-readme

[Adafruit Feather STM32F405 Express — README](https://api.github.com/repos/adafruit/Adafruit-Feather-STM32F405-Express-PCB/git/blobs/db5bace27c3022cf7753bcf9f98078bb491331cf)

读取时间：2026-11-21T08:38:07.086748+00:00。

具体主张：
- README identifies the project as Eagle schematic and board-layout design files, and describes STM32F405 Cortex-M4, USB-C and SDIO.

适用限制：
- General product prose is not fabrication/DRC evidence.

本地证据：`research/cases/snapshots/adafruit-f405-readme.md`；SHA-256：`0ad7e1e2641e58a8aa9e8bb7e4d280b1096ef7eff49a05d0abfb09af98bf1778`。权利信息：CC BY-SA 3.0; README demands attribution and includes conditions on redistribution.。

## case-hackrf-legacy-footprint-library

[Great Scott Gadgets HackRF One — legacy custom footprint library](https://raw.githubusercontent.com/greatscottgadgets/hackrf/main/hardware/kicad/hackrf.mod)

读取时间：2026-11-28T10:46:17+08:00。GitHub API 的 blob SHA 与下载字节复核一致。

具体主张：
- HackRF 项目的 footprint library table 将 `hackrf` 命名空间指向此 legacy library；文件包含92个模块，源板所用37个 `hackrf:` footprint 名均存在。
- 实际符号层只有 `F.SilkS` / legacy layer 21 和 `F.Fab` / layer 25 等图形，没有 courtyard 图元。

适用限制：
- 此库不能补齐当前 HackRF 板缺失的 placement courtyard 几何，模块封装图形不能自动等同制造间距规则。
- 源 URL 指向可变分支；本次内容以 SHA-256 和 Git blob SHA 固定。单独引用的 `gsg-modules.pretty` 子模块未完整下载。

本地证据：`research/cases/snapshots/hackrf.mod`；SHA-256：`aae1228c577a7c8adf0c3fa0474abf57bc10928418c7bb5365f51cefc3d4789c`。权利信息：CERN-OHL-P v2 Permissive，以仓库 LICENSE 为准。

## case-gsg-kicad-lib

[Great Scott Gadgets KiCad symbols and modules](https://github.com/greatscottgadgets/gsg-kicad-lib)

读取时间：2026-11-28T11:13:04+08:00。仓库 README 声明其提供 KiCad symbols/modules，LICENSE 为 GNU GPL v2。

具体主张：
- 从 `gsg-modules.pretty` 只取得 HackRF PCB 明确引用的六个 footprint 文件。`DSN1006-2` 含一个 `F.CrtYd` 图元，其余五个没有 courtyard 图元。
- 这六个文件只覆盖当前六种引用的 footprint，尚未恢复整个子模块。Courtyard 仍未进入统一 placement input。

适用限制：
- GPL v2 源码按仓库 LICENSE 管理；调用本地 footprint 的具体布板判断还须核验其 pad/courtyard 与 Board 实例完全一致。
- 除 `DSN1006-2` 外，这次采集的 footprint 文件不提供 courtyard 图元，无法解除整体 placement geometry unknown。

本地证据：`research/cases/snapshots/gsg-kicad-lib/`；README、LICENSE 和六个 footprint 文件的独立 URL、SHA-256、取得时间与许可状态列于 `research/cases/sources.json`。

## AgentDeck V1 RP2040 机械挑战候选

读取固定 Git 提交 `3fe3ce7d8ace344d536a906a8daf48a3563e52d6` 的 README、V1 设计说明、许可范围和参数化外壳生成器。该项目报告 95 × 95 mm 四层 RP2040 板、1.6 mm 板厚、四个 M2.5 安装点、3.0 mm 无铜区，以及 Blender 外壳配合检查。生成器记录 USB-C 插头壳、典型线缆 overmould 和插入深度假设。此材料比当前 RP2040 Minimal R3 更适于研究板到外壳及连接器配合条件。

适用限制：外壳未打印，配合未做实物验证。USB 90 Ω 仅是设计目标，来源明确称 1.6 mm 板为阻抗折衷。没有完整压合订单参数、热与 PI 目标或板级测试。硬件/外壳采用 CERN-OHL-S-2.0，软件采用 MIT，文档采用 CC-BY-4.0，第三方库另行许可。该板约有百个器件，且其原理图/PCB 映射和若干封装 geometry 仍未通过当前 G1 输入门槛，因此保留为补充候选，暂不替代当前活动 RP2040 输入。来源记录与只读快照见 [research/cases/sources.json](../../research/cases/sources.json) 的 `case-agentdeck-v1-*` 条目。没有把参考板元件坐标或路由输入布局器。

## Koppar LTE Modem RP2040 四层挑战候选

固定提交 112cc3e7b8e837dd3ebaec7917814ccd45ad42df 的 README 描述一块 85 × 65 mm RP2040 四层板，选用 JLC04161H-3313、1.6 mm 叠层，并附 KiCad 10 原理图、PCB、规则、制造和装配输出。仓库 LICENSE 为 CERN-OHL-P v2。独立的上游 Review 记录 USB 90 Ω 类差分对、天线馈线的计算阻抗和 SIM 卡口的板边朝向。README 报告 Rev B 已制造组装，并记载后续装入 EC25 模块后的 USB、音频和 LTE bring-up。

适用限制：这些叠层和阻抗值绑定于其自身方案，不能充当当前订单签核。天线阻抗来自忽略铜厚的闭式计算，Review 建议与工厂计算器核对。未发现外壳 CAD、安装孔到机壳基准、USB/天线线缆包络、板温升数据或 PI 验收阈值。SIM 卡口有板边方向说明，完整装配访问仍需目标机壳与实际配合件。Review 的 2026-11-10 记录时 EC25 尚未装配，较新的 README 另报告装入模块后的测试，状态按各自日期记录。

README 指向 LCSC/EasyEDA 上的 USB-C 和 SIM 3D 模型，这些模型未包含在仓库源文件树中，许可需分别确认。固定 commit 的 KiCad manifest 在 research/cases/snapshots/koppar-lte-modem-112cc3e-2026-12-02/kicad-source-manifest.json 只记录文件路径、大小和 SHA-256。PCB/SCH 源体没有解析或传入布局器，Pro Device/Footprint/Pin-to-Pad 映射仍未验证。来源记录为 case-koppar-lte-modem-readme、case-koppar-lte-modem-review、case-koppar-lte-modem-license 和 case-koppar-lte-modem-kicad-manifest，本候选暂作补充挑战。

## 关联知识

- [原理图到 PCB](../concepts/schematic-to-pcb.md)
- [多层参考与回流](../concepts/stackup-and-return.md)
- [单位与几何](../concepts/units-and-geometry.md)
- [验证与制造](../concepts/verification.md)

## SparkFun MicroMod RP2040

官方 EAGLE 源归档声明四层并包含原理图、PCB 和 M.2 卡边连接器。尺寸图给出 22 × 22 mm 的模组边界。该来源适合作为四层、卡边机械接口和 EAGLE Pad/Net 解析补充案例。独立连接声明比较仍因未声明 NC 和少量未映射物理 Pad 而不通过，封装 courtyard 也未完整验证。该案例没有 carrier/外壳、订单压合、阻抗测试、热或 PI 验收证据，因此不能直接替换当前 RP2040 Minimal G1 输入。来源见 [研究正文](../../research/cases/findings.md#sparkfun-micromod-rp2040-四层机械接口补充挑战--2026-12-04)。
