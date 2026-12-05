# 多层板与制造规则来源

本批次已实际读取的记录见 [来源清单](../../research/rules/sources.json)，综合结论见 [研究正文](../../research/rules/findings.md)。完整快照本地保存，公开仓库保留元数据、短证据和原创总结。每条事实仍需按其条件使用，来源数量不代表目标板已验收。

## 逐条来源

### rules-jlc-capabilities

[PCB Manufacturing Capabilities - JLCPCB](https://jlcpcb.com/capabilities/pcb-capabilities)

权威性：JLCPCB 官方制造能力页。读取时间：2026-11-21T08:09:03.048961+00:00。

具体主张：
- Circuit / Min. track width and spacing (1 oz): Multilayer: 0.09 / 0.09 mm (3.5 / 3.5 mil). 3 mil is acceptable in BGA fan-outs.
- Circuit / PTH annular ring: Multilayer: 1 oz: Recommended 0.20 mm or above; absolute minimum 0.15 mm
- Drilling / Min. Via hole size/diameter: Preferred Min. Via hole size: 0.2mm

适用限制：
- 能力随层数、铜厚、板厚、工艺选项变化，订板时必须重新确认。
- PTH 插件孔焊环要求不能无差别替代过孔直径规则；页面表格与描述必须一起读。
- 能力最小值只是可制造边界，不作为推荐布线宽度/电流承载值。

本地证据：`research/rules/snapshots/jlc-capabilities.html`；SHA-256：`c202f6dec766bb6f889e22f42d0cecda0a4920a5157405f6a8f3c0c0d70d6a0c`。许可/条款：原发布者保留版权；未确认允许再分发全文。完整快照与提取文本仅本地研究，公共仓库只发布 URL、哈希、短证据和原创综合。。

### rules-jlc-impedance

[Controlled Impedance PCB Layer Stackup - JLCPCB](https://jlcpcb.com/impedance)

权威性：JLCPCB 官方叠层和阻抗计算入口。读取时间：2026-11-21T08:07:31.698553+00:00。

具体主张：
- Controlled Impedance PCB Parameters and Stackup: according to JLCPCB’s laminated structure and related parameters
- 4-Layer Impedance Control Stackup / JLC04161H-3313: Prepreg 3313*1 0.09940mm
- 4-Layer Impedance Control Stackup: JLC04161H-1080 Stackup

适用限制：
- 页面列出多种叠层，抓取时网页默认状态不是用户选定订单。
- 厚度、铜厚、介电常数、阻焊参数会影响阻抗；不能把某一线宽通用于所有 1.6 mm 四层板。
- 这里只核验材料/几何输入来源，尚未执行阻抗计算或生产确认。

本地证据：`research/rules/snapshots/jlc-impedance.html`；SHA-256：`342cf8e98d411aee0e41f3e7abdd1a59561ab8aa3d3059683e5a9fd86b0efdda`。许可/条款：原发布者保留版权；未确认允许再分发全文。完整快照与提取文本仅本地研究，公共仓库只发布 URL、哈希、短证据和原创综合。。

### rules-jlc-impedance-stackup-recheck-2026-12-01

[JLCPCB Controlled Impedance PCB Layer Stackup — live recheck](https://jlcpcb.com/impedance)

读取时间：2026-12-01T13:54:31Z。当前页面枚举出 18 个四层阻抗叠层型号。`JLC04161H-7628` 示例列出 7628*1 prepreg 0.21040 mm、core 1.065 mm；`JLC04161H-3313` 列出 3313*1 prepreg 0.09940 mm、core 1.265 mm。两个示例都显示外层铜 0.035 mm、内层铜 0.0152 mm。

适用限制：不同介质厚度影响目标阻抗几何，页面没有选择本项目订单叠层；当前没有可用于四层 USB 阻抗签核的目标线宽、间距或生产计算结果。

本地证据：`research/rules/snapshots/jlc-impedance-2026-12-01.html`；SHA-256：`ce878202dc6a91d6154aa032056206faba53dcff38906a17401501a129941fcf`。提取文本为 `research/rules/snapshots/jlc-impedance-2026-12-01.txt`。许可条款未确认，完整页面只保存在本地。

### rules-jlc-impedance-calculator-guide-2026-12-02

[User Guide to the JLCPCB Impedance Calculator](https://jlcpcb.com/help/article/user-guide-to-the-jlcpcb-impedance-calculator)

读取时间：2026-12-02T03:07:00Z。JLCPCB 官方指南说明计算器的输入项涵盖层数、成品板厚、铜厚、阻抗目标、差分线距及共面线到地铜的间隙。它指出 4–8 层计算采用 Nan Ya Plastics NP-155F，并要求订板时选对材料以使计算参数准确。指南称显示值仅供参考，未来可能调整。

适用限制：该计算器指南不构成订单叠层确认、目标板 SI 签核或阻抗实测。4–8 层计算的 NP-155F 材料假设必须与实际所选栈层对应。

本地证据：`research/rules/snapshots/jlc-impedance-calculator-guide-2026-12-02.html`；SHA-256：`f33cb44092bd884c4ed967bfa10f9dfb34eca51e074bfc1651ca1c5404f60409`。完整页面只保存在本地，未确认再分发许可。

### rules-jlc-impedance-calculator-rp2040-7628-2026-12-02

[JLCPCB Impedance Calculator](https://jlcpcb.com/pcb-impedance-calculator)

读取时间：2026-12-02T03:07:00Z。通过公开官方页面 UI 以 Rigid、4 层、1.6 mm 输入厚度、内铜 0.5 oz、外铜 1 oz、90 Ω 非共面差分对、L1 信号参考 L2、0.15 mm 导体间距计算。在 `JLC04161H-7628 (Standard)` 结果页（标称成品厚度 1.59 mm ±10%）读取到线宽 9.74 mil / 0.247396 mm，线距页面显示 5.91 mil / 约 0.15 mm。所选栈层表显示 7628 RC49% 0.2104 mm prepreg、1.065 mm core、外铜 0.035 mm 和内铜 0.0152 mm。

适用限制：这是给公开 MCU 挑战使用的条件性工程假设，计算器厚度输入 1.6 mm 与选中模型的名义 1.59 mm 有细微差异。官方指南对 4–8 层计算假设 NP-155F，且称结果是参考值；实际订单材料/层叠需对应核实。此记录不证明用户订单栈层、参考平面连续、制造阻抗容差或实测阻抗。完整可追溯输入、输出及限制见 `research/rules/jlc-impedance-calculator-result-2026-12-02.json`。

本地计算器快照：`research/rules/snapshots/jlc-impedance-calculator-page-2026-12-02.html`；SHA-256：`2fa784ddb2bcd1b340856d1c29b6ae1114abc34d305d2cc154747da4247894ff`。计算观察回执 SHA-256：`ebdbffa908a7082192351a76621c69db55a51c86f631cf62b854c886229896d7`。页面仅本地保存，未确认再分发许可。

### rules-onsemi-ncp1117-thermal-datasheet

[NCP1117 / NCP1117ST33T3G Datasheet — onsemi](https://www.onsemi.com/download/data-sheet/pdf/ncp1117-d.pdf)

读取时间：2026-12-01T13:58:21Z。官方数据手册的 p.2 针对 SOT-223 Case 318H 以 minimum-size pad 测得 RθJA 160 °C/W，并列 RθJC 15 °C/W，最大结温 150 °C、工作环境范围 0–125 °C。p.9 要求输出电容至少 4.7 µF 且 ESR 满足数据手册区间；p.10 给出 PD=(TJ(max)-TA)/RθJA，并指出实际 RθJA 随铜图形、相邻热源与气流变化，最终产品热边界需量化测试。

适用限制：挑战 BOM 的 U1 是 NCP1117ST33T3G SOT-223，但缺少负载/压降、环境温度、铜面积/层叠、气流/外壳和允许结温，不能直接得到 PCB 布局距离或板级热通过结论。BOM 的 10 µF 标称值也不能证明实际偏压与温度下的电容量和 ESR。

本地证据：`research/rules/snapshots/onsemi-ncp1117-datasheet-2026-12-01.pdf`；SHA-256：`d51e724955aba04f24068464a940c122ac366d60ba191dcc3271e2e116a62ecd`。提取文本：`research/rules/snapshots/onsemi-ncp1117-datasheet-2026-12-01.txt`。版权属于 onsemi，未发现单独再分发许可，完整 PDF 仅保留本地研究。

### rules-jlc-assembly

[PCB Manufacturing & Assembly Capabilities - JLCPCB](https://jlcpcb.com/capabilities/pcb-assembly-capabilities)

权威性：JLCPCB 官方装配能力页。读取时间：2026-11-21T08:07:32.089075+00:00。

具体主张：
- PCB Assembly Technical Capabilities / PCB Layer: 2,4,6-layers
- PCB Assembly Technical Capabilities / Fiducials: Fiducials
- FAQ / BOM and CPL: please include both part A and part B in the BOM and CPL

适用限制：
- Economic 与 Standard PCBA 是不同服务列，封装、单双面、板框、工艺边等要求不能混用。
- BOM/CPL 还需实际校验参考编号、器件面、角度与库封装方向。
- 本文没有给出具体用户板子的贴装可行性结论。

本地证据：`research/rules/snapshots/jlc-assembly.html`；SHA-256：`96a3ca33d0460dbc2564a87c5da02c8e6b9593b8d2ecae1b44f92a3cf8e1d9ca`。许可/条款：原发布者保留版权；未确认允许再分发全文。完整快照与提取文本仅本地研究，公共仓库只发布 URL、哈希、短证据和原创综合。。

### rules-adi-ground

[Staying Well Grounded (Hank Zumbahlen, Analog Dialogue, June 2012)](https://www.analog.com/en/resources/analog-dialogue/articles/staying-well-grounded.html)

权威性：Analog Devices 官方工程文章。读取时间：2026-11-21T08:07:28.904944+00:00。

具体主张：
- Introduction: there is no “cookbook” approach that will guarantee good results
- Ground planes and digital current return: In practice, the current returns must consist of large area ground planes to obtain low impedance to high-frequency currents.
- Decoupling recommendations: Power supply pins should be decoupled directly to the ground plane using low-inductance, ceramic surface-mount capacitors.

适用限制：
- 不同数字电流规模、ADC 架构与系统地结构有条件差异，不可仅按 AGND/DGND 网络名切平面。
- 作者讨论星形地、分区和完整平面，需结合原理图与器件资料评估。

本地证据：`research/rules/snapshots/adi-ground.html`；SHA-256：`87049bfcf9a52616b51f4aebbe3be731ad9e30a0d65a72f993b28da2063989e6`。许可/条款：原发布者保留版权；未确认允许再分发全文。完整快照与提取文本仅本地研究，公共仓库只发布 URL、哈希、短证据和原创综合。。

### rules-adi-ground-bounce

[Reducing Ground Bounce in DC-to-DC Converters—Some Grounding Essentials (Jeff Barrow, June 2007)](https://www.analog.com/en/resources/analog-dialogue/articles/reducing-ground-bounce-in-dc-to-dc-converters.html)

权威性：Analog Devices 官方工程文章。读取时间：2026-11-21T08:09:01.595124+00:00。

具体主张：
- Figure 16 / Ground plane interruption: interruptions to the ground plane under conductors carrying current can increase loop area by diverting the return current
- Figure 16: Return current takes the path of least impedance.
- Figure 17: Component orientation does matter

适用限制：
- 电源布局还需具体稳压器数据手册和评估板，本文不能提供任意器件的 SW 铜面积/热设计参数。
- 文章提供机理，不等于本项目已经做过 EMI 实测。

本地证据：`research/rules/snapshots/adi-ground-bounce.html`；SHA-256：`f341ebed1f16bdb2cc0efebc2a021e365f481688d6e5449ce05cceede2d4a310`。许可/条款：原发布者保留版权；未确认允许再分发全文。完整快照与提取文本仅本地研究，公共仓库只发布 URL、哈希、短证据和原创综合。。

### rules-adi-mt101

[MT-101: Decoupling Techniques (Rev. 0, March 2009)](https://www.analog.com/media/en/training-seminars/tutorials/MT-101.pdf)

权威性：Analog Devices 官方培训教程。读取时间：2026-11-21T08:08:59.846101+00:00。

具体主张：
- PDF p. 6 / Localized high frequency decoupling recommendations: the high frequency decoupling capacitor must be as close to the chip as possible
- PDF p. 7 / Resonant circuits formed by LC decoupling networks: The overall impedance of the decoupling network may exhibit peaking at the resonant frequency.
- PDF p. 7 / Figure 6 discussion: extra inductance and resistance in the PCB trace

适用限制：
- 频段、MLCC 有效电容、器件选型和去耦数量按目标芯片/实际器件模型复核。
- 旧教程举例值不作为现代 MCU 或 PDN 的一刀切配置。
- 本次只提取文本，不据图中距离/比例导出几何规则。

本地证据：`research/rules/snapshots/adi-mt101.pdf`；SHA-256：`d7d7ab776638cd79a2934521adc37df1a9229e2538ee45255df32635d6a9d507`。许可/条款：原发布者保留版权；未确认允许再分发全文。完整快照与提取文本仅本地研究，公共仓库只发布 URL、哈希、短证据和原创综合。。

### rules-adi-mt031

[MT-031: Grounding Data Converters and Solving the Mystery of AGND and DGND (Rev. A, October 2008)](https://www.analog.com/media/en/training-seminars/tutorials/MT-031.pdf)

权威性：Analog Devices 官方培训教程。读取时间：2026-11-21T08:09:46.110930+00:00。

具体主张：
- PDF p. 2 / Ground and power planes: The importance of maintaining a low impedance large area ground plane is critical
- PDF p. 8 / Meaning of DGND: The name "DGND" on an IC tells us that this pin connects to the digital ground of the IC.
- PDF p. 12 / Evaluation board grounding limitations: it is not usually optimum for multicard mixed-signal systems

适用限制：
- 教程明确分低数字电流、高数字电流、单板及多板情况；不可仅截取评估板星形连接图。
- 目标 MCU ADC/参考电源以具体数据手册要求为先。

本地证据：`research/rules/snapshots/adi-mt031.pdf`；SHA-256：`9dd21b95f00a6d3b31648774e0fef4f456644dcf4a5f4bceccf821d4730f4128`。许可/条款：原发布者保留版权；未确认允许再分发全文。完整快照与提取文本仅本地研究，公共仓库只发布 URL、哈希、短证据和原创综合。。

### rules-ti-cn-highspeed

[SCAA082A: High-Speed Layout Guidelines (revised August 2017)](https://www.ti.com.cn/cn/lit/an/scaa082a/scaa082a.pdf)

权威性：Texas Instruments 官方中国域名应用报告。读取时间：2026-11-21T08:09:46.474022+00:00。

具体主张：
- PDF p. 9 / Return current and loop areas: The best solution is to avoid any slots in the ground reference plane.
- PDF pp. 9–10 / Section 2.2 Board Stackup: There is no fundamental information about how many layers should be used and how the board stackup should look.
- PDF p. 12 / Section 2.3: If possible, use a continuous ground plane; do not split them.

适用限制：
- 文档 2006/2017 的四层表格、2W/3W 规则是特定上下文经验，不是现代总线 SI 仿真的替代。
- 差分等长依据协议时序/偏斜预算，不能无限蛇形；差分对仍须参考结构及回流连续。
- 仅提取了文本证据，没有把图形尺寸当成经验证的规则。

本地证据：`research/rules/snapshots/ti-cn-highspeed.pdf`；SHA-256：`24681796ac36e50f9c6ef5e0b98945b6236ddb9fa620da97597ba62a85990206`。许可/条款：原发布者保留版权；未确认允许再分发全文。完整快照与提取文本仅本地研究，公共仓库只发布 URL、哈希、短证据和原创综合。。

### rules-st-an4879

[AN4879: Introduction to USB hardware and PCB guidelines using STM32 MCUs](https://www.st.com/resource/en/application_note/dm00296349-usb-hardware-and-pcb-guidelines-using-stm32-mcus-stmicroelectronics.pdf)，Rev 13，October 2026。

来自 ST 官方原始应用笔记。已读 pp.8–11（ESD、USB 供电/去耦、VBUS sensing）、pp.14–19（角色/PHY 电路）、p.22 FAQ 和 pp.25–26 修订表。它支持先确认准确 STM32 型号/封装与 USB profile，再生成规则。

- p.10 §2.3 短摘："as close as possible to the receptacle"。保护器件靠近接口是放置偏好；没有通用距离或系统 ESD 通过证明。
- p.11 §2.5 的 `VDDUSB` 去耦和独立供电顺序限定于适用器件/封装，不能推广到所有 MCU。
- p.22 FAQ 的 PHY matching 不等于 PCB 差分阻抗；外部串阻/上拉按准确实现选择。器件 HBM、整机 IEC 测试和 USB 功能/合规分别取证。
- p.25 显示 Rev 3 已删除旧 PCB 阻抗/布线章节，不能把旧转载的走线数值归为当前 Rev 13 结论。时钟术语和器件条件需对照 reference manual。

完整限制、逐页证据和权利信息见 [来源清单](../../research/rules/sources.json)。本地 PDF：`research/rules/snapshots/rules-st-an4879-2026-11-21.pdf`；SHA-256：`a5fd13b823bcc1d60c118f5320aef16bc332fccdd9b8bc3f898c6096d2251959`。读取时间：2026-11-21T11:54:33.760962+00:00。完整 PDF/文本仅本地保存，未确认开放全文再分发许可。关联 [USB 与 ESD](../concepts/usb-and-esd.md)。

### rules-adi-mt094

[MT-094: Microstrip and Stripline Design](https://www.analog.com/media/en/training-seminars/tutorials/MT-094.pdf)，Rev 0，January 2009。

来自 ADI 官方教程。已读 pp.1–2（边沿与传输线、参考模型与公式限制）、pp.3–5（微带/对称带状线）、p.6（外层/内嵌的四层取舍）。

- p.2 短摘："All of the existing equations are approximations"。计算须保留几何、单位、模型/版本与适用范围，进一步分析/测试验证；示例宽度或比例不是生产目标。
- p.2 的参考平面模型要求大面积、低阻抗及交流零电位；地/电源的名字不能证明回流合格。
- p.5 对称带状线的等距参考面假设不能套给任意内层轨迹；p.6 四层示例权衡屏蔽、调试和去耦，不规定通用最佳层序。
- p.1 边沿/延时启发和 p.6 频率图注不成为所有 MCU 的硬阈值；没有目标板 SI、PI、EMI 或板厂阻抗验收证据。字体/公式的文字提取存在限制，本轮不从图形生成几何或求解代码。

完整限制和逐页证据见 [来源清单](../../research/rules/sources.json)。本地 PDF：`research/rules/snapshots/rules-adi-mt094-2026-11-21.pdf`；SHA-256：`bc91bcd6abb465122cb3c68d1051385697c998b025128cd57f119660bae6b646`。读取时间：2026-11-21T11:55:52.286647+00:00。完整 PDF/文本仅本地保存，版权归 ADI，未确认开放全文再分发许可。关联 [回流模型](../concepts/stackup-and-return.md) 与 [阻抗计算](../concepts/routing-and-interfaces.md)。

## 关联知识

- [原理图到 PCB](../concepts/schematic-to-pcb.md)
- [多层参考与回流](../concepts/stackup-and-return.md)
- [单位与几何](../concepts/units-and-geometry.md)
- [验证与制造](../concepts/verification.md)

- [USB 与 ESD](../concepts/usb-and-esd.md)

### rules-adi-mt100

[ADI MT-100 Rev0: Breadboarding and Prototyping Techniques](https://www.analog.com/media/en/training-seminars/tutorials/MT-100.pdf)

已读PDF pp.1、6、10–14：多层原型差异、最终封装、去耦与参考地、原厂评估板。AD8001示例参数不能外推为MCU默认；p.6铣板几何不是现代板厂能力。详细推导见[有限写入与案例迁移](../concepts/bounded-drawing.md)。

完整PDF 1086799字节、15页；SHA-256 `b2081d6d31029cd79fb2f8415f9d7bd8730f723cc32ff81429fe546a78ef4983`。首个截断版本不计有效来源，完整快照仅本地保留，版权归ADI。

### rules-kicad9-board-setup-constraints

[KiCad 9.0 PCB Editor Reference Manual — Board Setup constraints](https://docs.kicad.org/9.0/en/pcbnew/pcbnew.html#board-setup-constraints)。本地 HTML 快照 SHA-256 `6d3ec115a8d4a11b0488077ed95f22e0aa7c7ac8a09817870664b36a46aacec2`，读取时间 `2026-12-05T07:58:30Z`。手册版权允许 GPL-3.0-or-later 或 CC BY 3.0-or-later，完整快照与提取证据仅保留在忽略目录。

手册说明全局最小走线宽度是路由几何下限，net class track width 是交互布线默认值，不等于 DRC 最小宽度。`min_resolved_spokes` 在铺铜后检查 Pad 的连接支路数，arc/circle approximation error 是几何近似精度，stackup-height length tuning 依赖正确叠层配置。手册没有关闭本挑战 `.kicad_pro` 中 `min_groove_width` 和 `solder_mask_to_copper_clearance` 的精确 schema 语义，也不证明 JLCEDA 行为或本地目标四层板的规则适用性。阶段分类与源码哈希仍分别记录，详见 G1 规则处置审计和[来源清单](../../research/rules/sources.json)。

### rules-rp2040-datasheet-release13-2026-12-02

[RP2040 Datasheet Release 13](https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf)，Build date 19 November 2026。PDF pp.599–600 Table 658 reports seconds-averaged chip rail current in four named software conditions. BOOTSEL active is DVDD 9.4/14.7 mA typical/max average, IOVDD 1.2/4.3 mA and USB_VDD 1.4/2.0 mA. The note distinguishes a typical device at room/nominal conditions from a worst-case device across temperature and voltage.

These rows do not model firmware not listed, instantaneous transients, the external flash, expansion-header loads or the complete board. They do not supply a target thermal or PI limit. The PDF states CC BY-ND 4.0 and restricts use of Raspberry Pi resources to use with Raspberry Pi products. The snapshot is retained for this RP2040 challenge only and is not a source for unrelated board designs. Full hash, page locators, evidence and limitations are recorded in [the rule source manifest](../../research/rules/sources.json).
