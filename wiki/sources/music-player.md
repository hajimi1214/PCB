# 便携音乐播放器硬件候选来源

这组一手来源支持一套 ESP32-S3 播放器的候选功能分块，不构成定型设计。候选架构和逐条快照元数据见[来源清单](../../research/music-player/sources.json)及[候选架构页](../../docs/music-player-architecture.md)；完整原文只保存在 Git 忽略的本地快照目录。

## 候选模块与证据

- **MCU 与接口资源**：[ESP32-S3 原理图检查指南（S1）](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32s3/schematic-checklist.html)涵盖供电、Flash、RF、UART、SPI、SDIO 与 USB 检查。[WROOM-1/1U 数据手册（S2）](https://documentation.espressif.com/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf)表 1-1 列出 WROOM-1-N8 模组带 8 MB Quad-SPI Flash。此模组内存储不能替代用户明确要求的**独立外接数据 Flash**；是否使用此模组及其天线/封装尚未确认。
- **外接 Flash、音乐介质与串行总线**：[Winbond W25Q-JV 系列页（S9）](https://www.winbond.com/hq/product/code-storage-flash/qspi-nor/w25q-jv/?__locale=en)描述 3 V、SPI/Quad-SPI 系列及容量范围；[ESP-IDF SPI Master 文档（S5）](https://raw.githubusercontent.com/espressif/esp-idf/c5e77756/docs/en/api-reference/peripherals/spi_master.rst)说明总线与多器件片选模型。[ESP-IDF SD/MMC 文档（S4）](https://raw.githubusercontent.com/espressif/esp-idf/c5e77756/docs/en/api-reference/storage/sdmmc.rst)列有 SDMMC 和 SDSPI 路径，可评估 microSD 作为音乐介质。SDSPI 与 NOR 是否共线仍需实测软件并发、模式及时序。Winbond 目录（S10）列有 W25Q128JV 手册条目，但本轮没有取得该型号 PDF，因此其电气限值、封装和料号均未核定。
- **USB-C 与串口**：[ESP-IDF ESP32-S3 USB Device Stack 文档（S6）](https://docs.espressif.com/projects/esp-usb/en/latest/esp32s3/usb_device.html)列出 USB CDC-ACM，并说明 OTG 与 USB-Serial/JTAG 共用 PHY。这支持把原生 USB CDC 作为串口候选；烧录/调试并用方案尚需选择。所存 [USB-IF Type-C Release 2.5 发布页（S7）](https://www.usb.org/document-library/usb-type-cr-cable-and-connector-specification-release-25)只证明规范发布信息，未核对 CC、电流广告及输入限流条文，不能据此确定 Type-C 电路或充电电流。
- **充电与稳压**：[TI BQ25185 数据手册 Rev. B（S11）](https://www.ti.com/lit/gpn/BQ25185)说明单节线性充电与 Power Path，电阻配置的充电电流最高 1 A，并含输入限流、DPPM 和热调节；这些上限不是本产品的设定值。[TI TPS63070 数据手册 Rev. B（S12）](https://www.ti.com/lit/gpn/TPS63070)给出 2–16 V 输入与 2.5–9 V 输出工作范围。其电流能力须按实际电池电压、负载、压降、效率、热和电感曲线计算，不能把开关限流或单一测试条件的输出数字当成本板额定值。
- **显示与音频**：[ESP-IDF I²C 文档（S8）](https://raw.githubusercontent.com/espressif/esp-idf/c5e77756/docs/en/api-reference/peripherals/i2c.rst)列出 S3 的 I²C 控制器资源和 Standard/Fast 模式；可据此把低速 I²C 显示模块接口列为候选，但具体屏幕、电平、线缆电容及上拉未定。[TI TAD5242 数据手册 Rev. A（S13）](https://www.ti.com/lit/gpn/TAD5242)说明其为硬件控制立体声 DAC、支持 I²S 并包含耳机/线路驱动；16 Ω 下 62.5 mW 只适用于手册指定输出条件，不能替代目标耳机的响度、安全与热校核。此方案只适用于耳机/线路输出候选；若要扬声器，需另选 Class-D 功放并重新做功率与热分析。

## 当前边界

ESP32 精确料号、外接 Flash 容量/封装、microSD、显示屏、音频输出类型、耳机/扬声器负载、电池化学/容量/保护、USB-C 数据与供电角色、连接器方向、板框/外壳、叠层、立创料号及实时库存均未确认。来源覆盖不等于 BOM 覆盖；本来源页不声称器件有货或可直接投板。具体下一个设计步骤前，必须冻结这些产品条件，获得对应数据手册并完成网络、引脚/焊盘、功耗、热、天线区和制造规则核对。

另见 [S1–S13 来源清单](../../research/music-player/sources.json)，其中记录抓取时间、SHA-256、许可边界、定位及逐条限制。来源快照哈希只证明本地存档未变化，不代表厂家承诺或板级验证。
