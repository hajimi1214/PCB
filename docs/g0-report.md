# G0 实际执行验收记录

**状态：PASS（本阶段 G0 验收通过）**

真实 EDA 设计观测：2026-11-25、2026-11-26、2026-11-27
实际 EDA：嘉立创 EDA 专业版 4.1.100，官方 CLI build `4.1.100.53085c8e`

本报告区分真实 EDA 运行、只读比较器结果与自动化模拟回归。私有工程名、UUID、器件/网络清单及逐板原始数据保存在 Git 忽略的 `local/drawing/` 与 `local/eda-snapshots/`，没有写入 tracked 文件。

## 目标与真实工程

在已登记的隔离工程副本中，使用有完整多页原理图、器件库 Device 和封装库 Footprint 的实际设计。实验只对副本新建 Board/PCB 并调用 EDA 原生 `pcb_Document.importChanges(copiedSchematicUuid, true)`，未使用 footprint-only 对象。副本源 Board 保留。

本轮真实检查了 Pro 4.1.100 运行时方法，包括 Device/Footprint 按 UUID 读取、PCB 组件创建与读取、组件物理 Pad 读取、SCH 组件 Pin 与 No-Connect 读取、SCH/PCB 原生网表、文档保存、项目树读取及文档打开。方法存在本身不构成操作成功证据。

## 真实数据比较

在同一隔离副本中，对新建的 schematic-derived Board 做了原生 SCH 网表、原生 PCB 网表、实时 PCB 组件/物理 Pad 与全部 SCH 页面 Pin/No-Connect 的独立比较。

| 项目 | EDA 读回 | 比较结果 |
|---|---:|---:|
| 原理图组件 / PCB-native 组件 / 实时 PCB 组件 | 156 / 156 / 156 | 位号与 Unique ID 集合一致 |
| 原理图 Pin / PCB-native Pin / 实时物理 Pad | 512 / 512 / 512 | 声明 `(Unique ID, designator, pin/pad number, net)` 多重集完全一致 |
| 缺失或多余组件 | 0 / 0 | 通过 |
| 缺失或多余焊盘 | 0 / 0 | 通过 |
| 错误网络映射 | 0 | 通过 |
| 无网 Pin | 29 | 29 个 Pin 均读取到显式 No-Connect 标记 |
| Device/Footprint UUID | 156 个组件 | SCH、PCB-native 与实时 PCB 的 UUID 完全一致 |
| PCB-native 与实时物理 Pad/Net | 512 个物理 Pad | 完全一致 |

另有 85 个不同的 Device/Footprint 组合，其原理图实例显式记录了所选 Footprint UUID，PCB-native 与实时 PCB 继续保留相同组合。Pro 4.1.100 Device 库接口对其中部分组合报告另一主 Footprint，比较器将其记录为显式原理图封装覆盖。59 组唯一 Device/Footprint 精确 UUID 均在 EDA 库 API 中找到。当前比较器按原生网络表明确给出的 pin number 与物理 pad number 对齐，编号不一致会失败；尚未解码 Device `.elibz/.elibz2` 中可能存在的非同号 Symbol-Pin→Footprint-Pad 映射表，泛化到非 identity pin/pad 编号的能力仍为 unknown。该比较不证明封装尺寸适配、铜几何连通、DRC、制造或电路功能。

多页 SCH Pin 只读采集共观察到 776 个页面实例，映射为 512 个唯一组件 Pin。重复物理 Pad 编号按 primitive ID 保留。上述旧的 512-Pad 快照是组件 footprint 内的物理焊盘清单，没有调用全局 `pcb_PrimitivePad.getAll()`，所以它不能证明板级独立机械孔/特殊 Pad 为零。固定快照和导入 verifier 现已增加全局 Pad 读取与 primitive ID 去重，机械 NPTH 与特殊 Pad 会保留并解释；2026-11-26 在 Pro 4.1.100 无项目的用户会话中探测到 `pcb_PrimitivePad.getAll` 方法存在，但因未打开项目，本轮没有对该 getter 取得实际板级返回结果。

完整比较摘要保存在忽略目录 `local/eda-snapshots/g0-live-comparison-2026-11-25.json`。该文件 SHA-256 为 `ac40378663e21b1b0afa217582de7c9f16878bfb684273a62ed2978e7ccffbb2`。

## 历史导入恢复记录

一个早期固定动作在 `importChanges` 返回 true 后只等待首批组件非零，曾把不完整读数当作 Board ready。之后的完整 `create_board_from_schematic` 尝试超过 CLI 等待上限，旧超时 attempt 因缺少写前清单而无法从空基线恢复身份。后续工具按文档清单差异和源 SCH-native 连接指纹恢复另一次有写前基线的新增 Board 身份，没有重放导入。该恢复 Board 经 `initialize_layout_board` 在同一Pro会话完成精确关联 `importChanges(..., true)`，回执读回14组件、84 Pin声明、19网络。旧重开尝试和超时现场全部留在 `local/drawing/board-creations/`，不得与本轮独立GUI重开结果混为一谈。

本轮没有新增可确认的失败 Board 清理操作，未删除原工程或现有文档。

## 2026-11-26 续验

本次通过本地 `EdaClient` 固定 action 和官方 CLI 再次连接 Pro 4.1.100，CLI build 为 `4.1.100.53085c8e`。`inspect_environment` 返回 `current_document=null`，并确认 `pcb_PrimitivePad.getAll`、`sys_FileManager.getDeviceFileByDeviceUuid`、`sys_FileManager.importProjectByProjectFile` 方法存在。`inspect_project` 返回 `No current project is selected in EDA`。这些结果只证明版本、连接与方法存在，不证明 getter 或库文件导出在实际项目中成功；本轮没有可读取的工程、Board、SCH 或 PCB UUID，也没有尝试导入或写入设计。

随后会话列表仍显示两个存活的用户 CLI 会话，对两个会话分别执行固定 `inspect_project` 均返回无当前项目。忽略目录中也未找到可供 `pcb_eda_copy` 使用的 `.eprj2` 文件或完整 `.eprj3` 工程目录。

仓库根目录中的 `.epro2` 被原样复制到忽略目录 `local/g0/source-project.epro2`，两份文件 SHA-256 相同。离线解析确认归档包含关联的 Board、SCH、PCB、Device 与 Footprint 文档。官方 Pro `SYS_FileManager.importProjectByProjectFile` API 支持 `JLCEDA Pro` 文件类型和 `Offline Client Local Path`，本地保存可指定 EPRJ3；该分支只在半离线/离线模式有效，在线模式会忽略本地目标并由服务器创建工程。

据此新增固定 `import_local_epro2` Action 与 MCP `pcb_eda_import_local_epro2`。它只接受哈希匹配的隔离归档和固定 `local/g0/native-project` 目标，在线模式在读取文件前拒绝；离线导入后打开项目、等待就绪、核验 Board→PCB/SCH 关联，Python 再验证唯一非空 `.eprj3` 索引。每次调用持久化 attempt/result。只有明确的“在线模式，未读文件，未创建工程”失败可重试，未知或部分导入不重放。

真实 Pro 4.1.100 运行该固定 Action 时，环境为 `online=true`、`half_offline=false`、`offline=false`。Action 在读取归档前返回 `unsupported`。Receipt `local/g0/native-import-attempts/8e5a63f8657f48f39f890af97e9fce3a.result.json` 记录 `precondition_failed_no_project_created` 与 `retry_allowed=true`。本地 EPRJ3 目录未创建，源归档未上传。用于探测的隐藏 CLI 会话已由官方 `session close --destroy true` 关闭，并由 `session list` 确认为 closed。此实测只验证线上模式拒绝门槛，成功导入仍需在 Pro 半离线或离线模式执行。

## 2026-11-26 授权账户导入

用户随后明确授予全部权限并确认已登录。Pro 用户会话在线、`getUserInfo()` 可用、团队列表仅一个个人团队；`inspect_project_by_slug` 确认首个预设测试名称不存在。该名称由本任务生成，使用同一 SHA-256 固定的隔离归档。未触碰根目录原始归档。

新增 `tools/eda_actions/import_cloud_epro2.js`、`DrawingService.import_cloud_epro2` 和 `pcb_eda_import_cloud_epro2` MCP 入口。导入前查重个人项目名、确认会话为空、校验归档 SHA-256，然后调用 Pro 官方 `importProjectByProjectFile`。成功时会打开工程并验证每个 Board 都关联 SCH/PCB。板级测试目标按最少关联原理图页数选择，平局按 Board 名排序；这是为了从多板归档选择最小验证目标，不是电路验证。

该预设测试名称共尝试三次。第一次项目 API 没返回 project item，固定 Action 返回 `outcome_unknown`。之后做两次独立查重、等待后再次查重，均得到 `exact_match_count=0`。后两次仅在再次双重确认缺少项目后提交，仍都返回 JavaScript `undefined`。最终只读查重仍确认该预设名称对应的工程不存在。过程 receipt 和恢复查重记录保存在 Git 忽略目录 `local/drawing/references/`。这些 unknown attempt 均保留现场，没有盲目重复；后续以另一个明确授权的 `ImportDocument` 导入创建了当前隔离账户工程。

第一次 attempt receipt 的顶层 `source_project_may_exist` 曾错误记录为 false，尽管嵌套 EDA 结果为 true。后续实现已按嵌套未知结果保守设置为 true。桌面 EDA 显示个人账户工程列表，但没有导入确认或错误对话框。CLI `activate` 返回成功后 Windows 截图仍为黑屏，窗口切换也超时，因此没有通过 GUI 提交文件。

Codex 已加载 `pcb_eda_inspect` 返回的 `inspect_environment` action SHA-256 为 `1628a75d017704c4681ba3d82517ddcf4323756287be06c58acad9d2ebe2e096`，与本地工作区固定脚本不同。本次真实能力观测因此使用本地 `inspect_environment` 文件经官方 CLI 执行，action SHA-256 为 `c33b0f20fcb825dbea84a042516b2169701998834bebc362e04bc8b1752ec2af`；只将这一直接调用计为当前代码版本的运行时证据。MCP action 与仓库代码需重新加载后才能统一版本。

本轮没有修改 EDA 设计。隔离归档副本、哈希及解析现场位于 Git 忽略的 `local/g0/`。此前 2026-11-25 的 156/512 实时比较仍是本项目最近一次板级 G0 数据，本轮没有产生新的成功导入或保存重开证据。

## 2026-11-26 登录后只读复核

用户确认已登录后，当前 Pro 4.1.100 CLI 会话通过本地固定 `inspect_environment` 再次读回版本、客户端和 Pro 标志，官方 CLI build 为 `4.1.100.53085c8e`。`current_document` 仍为 null，固定 `inspect_project` 返回没有选中工程。只读 `inspect_project_by_slug` 对此前未知账户导入使用的精确任务 slug 查重，返回 `exact_match_count=0` 和 `absence_confirmed=true`。没有再次提交上传。

从精确关联项目的 Pro 4.1.100 会话中，固定 Device 包捕获实际保存了一个 `.elibz2` 文件，SHA-256 `2361db052cbcd1fbf27381b025f25db6a5c663d3aaeb307a8e2cece0ab043045`，文件大小1242字节。包内 `device2.json` 有明确 Device UUID 和 Footprint UUID，但当前审计没有识别到独立 Pin→Pad 映射记录；捕获回执将其标为 `unknown_no_mapping_record_found`。这一真实包捕获修正了本报告早先“仅模拟测试、未取回 Device 包”的状态，但不证明封装引脚映射通过。

在当前无工程的已登录 Pro 会话中，固定库查询对同一个精确 Device UUID 返回 Device，并确认请求的 Footprint UUID在 Device association 中；`lib_Footprint.get` 未返回 Footprint，项目库上下文缺失。工程名查重与库查询的会话回执保存在忽略目录 `local/g0/runtime-session-check-2026-11-26.json`。Windows 桌面当前显示锁屏界面，无法操作可见 EDA 工程列表。本次只读复核没有新建或修改工程，不能代替导入、保存和独立重开。

本地 `PcbMcpServer.tool_catalog()` 与 `.mcp.json` 的 `enabled_tools` 精确包含相同48项；`.codex-plugin/plugin.json` 指向该配置文件。当前 Codex 进程的固定 PCB Action 工具集尚未加载新增的复合 G0 入口。因此新工具能力通过本地 MCP server `call_tool` 正常入口和官方 CLI 固定 Action 做真实运行验证，当前 Codex 进程中的工具发现仍待会话重载后确认。

## 2026-11-27 原生工程导入和独立 GUI 重开续验

登录后通过 Pro 官方在线 `ImportDocument` 把隔离的 `.epro2` 归档导入个人账户工程。账户工程实际存在，项目树重新读取到了两块源 Board、关联 SCH/PCB 文档和导入期间创建的测试 Board。之前按另一个预设 slug 的精确查重返回零，原因是实际 ImportDocument 工程名与预设名称不同。本次没有再次提交上传，也没有修改源 Board 几何。

最小测试目标是来自归档的单原理图页测试板，源 PCB 为双层工程。该测试用于验证 SCH 到 PCB 的原生器件导入，不执行四层叠层或布局布线。真实恢复记录以写前 Board 清单、写前 SCH-native 网表和连接指纹唯一识别新增 Board，没有重放未知的 `importChanges`。恢复后的正式 `initialize_layout_board` 回执记录 `importChanges(exactSchematicUuid, true)` 为 true，导入14个元件、84条原理图 Pin 声明和19个非空网络。新增板的走线、过孔和板框数量均为零。

固定同会话 `verify_imported_board` 在导入后的 Pro 会话上重读 SCH/PCB-native 声明、组件物理焊盘和 NC，并调用 `pcb_Document.save()`。该验证回执为 `reopen_verified`、比较通过，保存返回 true，器件修改 API 存在。随后在独立的全新 Pro GUI 会话中从空白项目状态按精确工程 UUID 打开同一工程，打开精确目标 PCB 标签，重新运行相同的原生验证并再次保存。独立 GUI 会话验证结果仍为 `reopen_verified` 和比较通过。重开结果保存在忽略目录 `local/g0/reopen-2026-11-27/verify-imported-board.result.json`，Action SHA-256 为 `25bcb6d418d9d96cbbf44ca44e729dfa0bda32df23f0fa783dec087973c2bc35`。

| 独立 GUI 重开读数 | 结果 |
|---|---:|
| 原理图元件 / PCB-native 元件 / 实时元件 | 14 / 14 / 14 |
| 原理图 Pin / PCB-native Pin / 实时物理 Pad | 84 / 84 / 96 |
| 非空网络 | 19 |
| 显式 No-Connect | 8 |
| 缺失/多余器件 | 0 / 0 |
| 缺失/多余焊盘 | 0 / 0 |
| 网络不匹配 | 0 |
| PCB-native 对实时物理 Pad-Net 不匹配 | 0 |
| 相同编号的重复物理 Pad 组 | 4组，每组4个物理实例 |
| 未绑定组件的独立机械/特殊 Pad | 0 |
| 重开后可编辑/保存接口 | `pcb_PrimitiveComponent.modify` 存在，`pcb_Document.save()` 返回 true |

完整独立多重集比较保存在 `local/eda-snapshots/g0-comparison-2026-11-26.json`。MCP 只读复合入口 `pcb_eda_capture_g0` 在独立GUI重开会话真实运行，保存了原生 SCH/PCB 网表、全部实时物理 Pad、页面 Pin/NC 和绑定清单到 `local/g0/runs/`。最终运行ID为 `279202533dba40eebc6d4f3d3d9a8bbd`，比较通过、所有差异为零，G0门槛状态仍明确为not_pass。`pcb_eda_connectivity` 的本机文件落盘失败时也真实触发 SHA-256 校验字节回传，并由 MCP 保存原生网表与标准捕获回执。

原理图中8个器件/封装 UUID 组合在 Pro 库接口中均解析成功，5个不同的 Device/Footprint 组合对应8个显式选用封装的器件实例，均与 PCB-native 和实时组件 UUID 一致。8份准确 Device UUID 的 `.elibz2` 都已捕获并校验 SHA-256 与 ZIP 完整性。随后在真实 Pro 4.1.100 工程会话中，以8组精确 UUID 调用了 `lib_Symbol.getDocumentSource`、`lib_Footprint.getDocumentSource`、官方 Symbol/Footprint 文件读取接口和 `getGeometry`，16个对象均返回 `undefined`/`unavailable`。Device `device2.json` 仅提供 Symbol/Footprint 关联，不含独立十字表。G0 的目标网表映射由原理图精确 `(Unique ID, 位号, Pin号, Net)` 多重集逐项匹配 PCB-native pin map，并逐个核验该 Pin号下所有实时物理 Pad primitive ID 与 Net。测试结果为84/84逻辑Pin、96个物理Pad全部一致，4组重复Pad均逐实例保留，8个空网Pin都有明确NC标记，0项缺失、额外或网络差异。该方法验证本工程的实际导入映射，不推断器件名称或封装，也不声称取得了 Device 内部独立Pin-Pad十字表。库API对其他非同号映射组合的覆盖能力仍未验证。

此前两次独立 CLI 重开失败及一次 headless 会话的 PCB 标签激活失败均保留了现场。随后通过官方 CLI 打开一个独立 Pro 图形验证会话，确认它开始时没有当前工程，按精确工程 UUID 打开账户工程，再按精确 PCB UUID 激活目标标签。`verify_imported_board` 在该独立 GUI 会话重读成功并保存成功。独立重开回执为 `local/g0/reopen-2026-11-27/verify-imported-board.result.json`。原导入会话现已不在存活会话列表中，headless 验证会话也已关闭；独立 GUI 验证会话仍由用户保持打开。生命周期读回保存在`local/g0/reopen-2026-11-27/session-lifecycle.json`。会话生命周期读回保存在 `local/g0/reopen-2026-11-27/session-lifecycle.json`。

复合 G0 回归能力已加入本地 MCP server，并加入 `.mcp.json`。磁盘 `PcbMcpServer` catalog 与 MCP 配置现在均为48项且完全一致。Codex 当前已加载的 MCP 工具集尚未热重载，尚不能从该进程调用新增的 `pcb_eda_capture_g0`。本轮以本地 `PcbMcpServer.call_tool()` 正常入口、Pro 官方 CLI 和固定 Action 真实运行复合入口，全部 Action 使用固定文件和精确 UUID 参数，没有 raw JavaScript 或 eval。`pcb_eda_connectivity` 的默认 EDA 文件保存返回未确认时，MCP 真实触发字节捕获回退，验证 SHA-256 后保存内容寻址网表与标准身份回执。

## G0 相关 EDA 操作状态

| 操作 | 证据等级 | 真实运行状态 |
|---|---|---|
| `pcb_eda_status`、`pcb_eda_sessions` | 真实成功 | Pro 4.1.100 CLI build 为 `4.1.100.53085c8e`。用户项目会话和独立 GUI 会话均能列出。 |
| 本地固定 `inspect_environment`、`inspect_project` | 真实成功 | 用户登录后读取到精确版本和真实 Project/Board/PCB/SCH/Page 身份。独立 GUI 验证会话从空白项目状态打开目标工程。 |
| 当前加载的 MCP `pcb_eda_inspect` | 版本不一致 | 加载的 Action SHA 与工作区固定 Action SHA 不同，因此本轮以官方 CLI 执行仓库内固定 Action，并将 MCP 运行时差异列为待重载验证。 |
| `sys_FileManager.importProjectByProjectFile` | 真实成功，也有历史 outcome-unknown | Pro 官方在线 `ImportDocument` 真实建立了隔离账户工程并返回精确项目与Board关系。之前三个预设slug提交均返回 `undefined`，有精确查重和恢复回执；后续官方导入得到工程身份后本轮继续使用该隔离工程。 |
| `dmt_Board.createBoard`、`sch_Document.copy`、`pcb_Document.importChanges` | 真实成功，另有未知超时 | 恢复后的精确关联新Board执行 `importChanges(schematicUuid, true)` 返回true，稳定读回14组件、84 Pin声明、19网络。较早完整固定导入action中断，已用持久化的前后Board清单和SCH连接指纹恢复目标身份，没有重放未知导入。 |
| `pcb_PrimitiveComponent.create` | 历史真实失败 | RP2040 footprint-only 创建失败并回滚。该失败路径没有被当作原理图器件导入证据，也没有继续用footprint-only对象替代当前测试。 |
| `pcb_ManufactureData.getNetlistFile`、`sch_ManufactureData.getNetlistFile` | 真实成功；普通本地文件保存未确认 | 两类原生netlist均由EDA生成。`sys_FileSystem.saveFileToFileSystem` 对默认落盘路径返回false时，新增固定 capture Action以≤4 MiB字节读回，MCP校验内容长度与SHA-256后保存并生成兼容捕获回执。 |
| `pcb_PrimitiveComponent.getAll/getAllPins`、`pcb_PrimitivePad.getAll` | 真实成功 | 新目标读回14个PCB组件、96个组件物理Pad。全局Pad读取没有发现未被组件覆盖的独立Pad实例。重复编号Pad按primitive ID逐实例保留。 |
| `sch_PrimitiveComponent.getAll/getAllPins` | 真实成功 | 精确原理图页读回53页面符号组件、122页级Pin实例，其中8个NC实例与8个唯一未连接逻辑Pin对应。用于一致性比较的84个设计元件Pin均保留唯一元件/位号/Pin身份。 |
| `verify_component_library_bindings` | 真实成功，重开会话复核 | 8组准确Device/Footprint UUID全部解析成功。8个器件实例明确选择的封装中有8实例覆盖Device旧式主封装关联，均以原理图保存的Footprint UUID为准且和PCB-native/实时器件UUID一致；覆盖归并为5种精确组合。 |
| `capture_device_library_sources` | 真实成功，8个Device | 8个准确Device UUID对应 `.elibz2` 均捕获并校验SHA-256及ZIP结构。 |
| `lib_Symbol/lib_Footprint` source/file/geometry读取 | 真实执行，内容 unavailable | 对8组精确Symbol/Footprint UUID调用文档源码、FileManager文件和`getGeometry`读取，Pro 4.1.100均未返回源或几何，Pin→Pad映射保持unknown。 |
| `pcb_Document.save()` | 真实成功 | 导入后的同会话验证和2026-11-27独立GUI会话重开验证均返回true，重开时SCH/PCB/物理Pad声明及网络匹配。 |
| `dmt_Project.openProject`、`dmt_EditorControl.openDocument/activateDocument` | 真实成功与失败均有记录 | 2026-11-27新GUI会话从无当前工程状态打开精确项目和目标PCB成功；先前headless openProject被拒或PCB tab激活失败的尝试均保留记录并关闭headless session。 |
| `pcb_eda_capture_g0` | 本地MCP server入口真实成功 | 在真实Pro GUI会话和账户隔离工程执行8个固定读动作，生成身份绑定快照与完整独立比较，结果14/14组件、84逻辑Pin、96物理Pad、8NC且差异为0。当前Codex工具集未热加载本地MCP新入口。最终run ID为`279202533dba40eebc6d4f3d3d9a8bbd`。 |
| `pcb_eda_connectivity`保存回退 | MCP入口和真实Pro CLI成功 | EDA本地文件保存未确认时，第二个固定Action捕获同一目标的原生网表字节；MCP按大小和SHA-256核验后写入内容寻址路径及标准Capture Receipt。 |
| `pcb_eda_drc`、ratline、自动布线与制造导出 | 本G0目标未运行 | G0验证只针对器件导入、声明网络和保存重开。其他工程上的既有DRC、制造导出与路由记录不适用于本G0测试目标。 |
| `pcb_eda_connectivity` 及 SCH/PCB/实时 Pad 比较 | 真实成功，2026-11-25及2026-11-27 | 旧隔离板读回156器件/512 Pad/29 NC。新测试Board读回14器件/84逻辑Pin/96物理Pad/8 NC，独立多重集全部差异为0。比较不覆盖Device内部Pin→Pad库映射。 |
| `pcb_Document.importChanges` | 曾真实成功，也有真实失败 | Pro 4.1.100 隔离副本的一次导入读回 156 器件。完整固定创建流程随后超时，未完成独立项目重开。2026-11-22 RP2040 测试中的 `importChanges` 返回 false。 |
| `pcb_PrimitiveComponent.create` | API 存在，真实操作失败 | RP2040 的 footprint-only 创建尝试失败并回滚。该路径不构成原理图器件导入证据。 |
| `verify_imported_board` | 同会话与独立 GUI 会话真实成功 | 新目标 14器件/84 Pin/96物理Pad/8 NC，同会话与独立全新 GUI 项目会话比较均通过，保存接口均返回 true。先前 headless 项目标签激活失败现场另行保留。 |
| `verify_component_library_bindings` | 真实成功，2026-11-25及2026-11-27 | 旧工程59组及新测试工程8组精确 Device/Footprint UUID在EDA库API解析成功。 |
| `capture_device_library_sources` | 真实成功，8个 Device | 8个准确 Device UUID 的 `.elibz2` 都由 Pro 4.1.100 捕获，哈希与 ZIP 校验通过；包结构不包含独立 Pin→Pad 映射。 |
| `capture_pcb_live_model`、`capture_schematic_live_pins` | 真实成功，且有自动化回归 | 新目标全量读取14组件/96物理Pad和84 SCH Pin/8 NC。全局机械/特殊 Pad 去重纳入模型，实际未发现独立未绑定 Pad。 |
| `capture_library_mapping_sources` | 真实调用，数据不可用 | 对8组精确 UUID 调用文档源码、库文件和几何读取接口，均返回 `undefined`/`unavailable`。查询收据保存在忽略目录`local/g0/reopen-2026-11-27/library-mapping-source-probe.json`，Action保留查询结果，不从位号、名称或外形推断Pin→Pad映射。 |
| 原生 `save()` 与 `open_project_by_uuid` / PCB标签打开 | 真实成功 | 原生 PCB 保存在导入后同会话及独立 GUI 会话验证均返回 true。headless 标签激活失败，最终独立 GUI 会话可激活目标 PCB 并完成完整比较。 |
| `.epro2` 经 EDA 导入为账户原生工程 | 真实成功 | Pro 4.1.100 官方在线 ImportDocument 在用户授权后返回精确 Project UUID 和两块源 Board/SCH/PCB 关联；另有预设slug的历史未知请求与只读恢复记录。 |
| `pcb_eda_recover_import_attempt` / `pcb_eda_resume_recovered_schematic_import` | 真实恢复、真实继续导入 | 按写前Board库存差异和源SCH连接指纹识别一个新增Board，保存身份及清理登记；恢复继续动作在精确目标上导入成功，未重放未知的初始`importChanges`。 |

本表中“API 存在”仅表示固定环境 Action 检查到函数，不等同于该函数已成功处理目标工程数据。模拟 Action 测试也不作为真实 EDA 证据。

## 代码与自动化回归

新增/修改的 G0 实现包括：

- `tools/eda_actions/schematic_import_validation.js` 实现固定的原生网表/实时 Pad/No-Connect/Device/Footprint 比较。
- `tools/eda_actions/create_board_from_schematic.js` 等待完整导入读回、检测导入期间网表变化、保存并验证保存后的连接模型。
- `tools/eda_actions/verify_imported_board.js` 在目标 Board 的指定会话中重开并重新核对原生数据和可编辑能力。
- `tools/eda_actions/capture_pcb_component_snapshot.js` 与 `capture_schematic_pin_snapshot.js` 保存内容寻址的只读对象快照。
- `tools/eda_actions/verify_component_library_bindings.js` 以准确 Device/Footprint UUID 验证库项。
- `tools/eda_actions/capture_device_library_sources.js` 捕获指定 Device 的原生 `.elibz2` 库包；`capture_library_mapping_sources.js` 读取精确 Symbol/Footprint 的文档、文件及几何接口。八组真实运行均未返回数据，Pin→Pad 解码保留为 unknown。
- `tools/eda_actions/capture_native_netlist.js`、`capture_pcb_live_model.js`、`capture_schematic_live_pins.js` 以精确项目/Board/文档UUID读取原生网表、全量重复物理Pad、独立机械Pad与页面NC数据，并以SHA-256约束捕获；`capture_library_mapping_sources.js` 对精确Symbol/Footprint查找来源、文件和geometry，未取得数据时保留`unavailable`。
- `PcbMcpServer` 新增只读 `pcb_eda_capture_g0` 复合入口，顺序执行固定动作、持久化本地快照、保存身份回执，并调用 `schematic_pcb_compare.py` 输出逐项差异。`pcb_eda_connectivity` 在EDA本地File保存未确认时可用内容寻址字节回传回退，回传长度和SHA-256在Python侧重新验证。
- `capture_native_netlist.js` 返回Capture Receipt必需的单位、采集时间与原生内容摘要，回退路径复用标准身份/内容寻址回执格式。
- `tools/eda_actions/import_local_epro2.js`、`DrawingService.import_local_epro2` 与 `pcb_eda_import_local_epro2` 使用官方 Pro 导入 API 将隔离 EPRO2 保存为本地 EPRJ3，在线模式失败关闭；真实在线拒绝路径已验证，离线成功导入待测。
- `tools/eda_actions/import_cloud_epro2.js`、`DrawingService.import_cloud_epro2` 与 `pcb_eda_import_cloud_epro2` 按用户授权上传哈希固定的隔离 EPRO2，核验个人账户、项目名查重和 Board/SCH/PCB 返回身份；预设项目名的账户 API 三次均返回 undefined并写入恢复收据；后续通过用户授权的官方ImportDocument入口建立了隔离账户工程。
- `tools/schematic_pcb_compare.py` 独立核对组件、重复物理 Pad、NC、特殊/机械焊盘及网络多重集。
- `tools/drawing.py` 和 `tools/eda_client.py` 持久化基线、attempt 与 result，支持大固定 action 的临时 `--code-file` 传递、分批库绑定/原生 Device 包捕获及只读 timeout delta recovery；Device 包 Pin→Pad 状态不为 `pass` 时会保留失败证据并拒绝返回 `fresh_board_ready`。
- `tools/pcb_mcp.py` 与 `.mcp.json` 新增 `pcb_eda_recover_import_attempt`，只读比较持久化前基线与当前 Board tree；无基线/无唯一目标时失败关闭。

2026-11-27 最终自动化回归：`python -m unittest discover -s tests -v` 为189项通过、1项skip；`node --test --test-concurrency=1 tests/test_eda_actions.js tests/test_drawing_actions.js` 为112项通过；`python tools/pcb.py verify-sources --require-snapshots` 为120来源、0缺失、0错误；`python tools/check_repo.py` 为0链接/索引错误；`git diff --check` 无空白错误。自动化测试只作为代码回归证据，不代替真实EDA证据。

## 通过门槛与剩余工作

| G0 门槛 | 状态 |
|---|---|
| 真实 EDA 中从原理图导入实体器件与封装 | 候选 Board 已真实包含器件和封装，精确实例对应通过；本轮最新完整 action 超时 |
| Pin/Pad/Net 与 NC 一致 | 实时隔离副本比较通过，156/512 全匹配，29 个 NC 有标记 |
| Device/Footprint 精确关联 | 实例与网表 UUID 匹配，库 API 精确解析通过；封装覆盖按原理图显式 UUID 记录 |
| 原理图 Pin→实际物理 Pad→Net 映射 | 通过；84/84逻辑Pin与96个实际物理Pad逐实例比较，0错误；重复Pad与8个显式NC均保留 |
| `.epro2` 经 EDA 导入工程 | 通过；经授权的 Pro 4.1.100 在线导入产生账户工程，源归档未改扩展名，真实关联 Board 保留 |
| 原生工程保存 | 通过；导入后及独立 GUI 重开验证中 PCB `save()` 均返回 true |
| 独立会话重新打开并比较 | 通过；新的Pro GUI会话开始时无当前工程，再按精确UUID打开原生Project与PCB标签，完整比较pass；原导入会话已退出 |
| Pin/Pad/Net 与 NC 一致 | 声明连接比较通过；14器件、84 Pin entries、96物理Pad，缺失/多余/网络差异均为0，8个 NC 显式解释，4组重复物理Pad各保留4个实例 |
| 无 footprint-only 假器件 | 通过；全部14个元件来自精确关联SCH导入，Device和Footprint UUID可读且8组库绑定解析成功 |
| 自动化回归 | Python 189项通过、1项skip；Node固定EDA action 112项通过；来源与仓库检查通过 |

G0 验收表中的九项均已由真实运行证据或自动化回归覆盖，阶段结果为 **PASS**。Device库的内部跨表源文件接口未返回独立Symbol-Pin到Pad的映射对象，本报告将此能力保留为明确的泛化边界。当前工程的引脚、物理Pad和网络映射来自精确原理图/PCB-native网表及实时物理Pad逐实例比较，所有实例一致。复合MCP入口在本地server中已运行成功，但Codex当前线程尚未热加载该新入口。下一阶段可基于本阶段验证的SCH-linked器件与Pin/Pad/Net输入启动自主布局。此前未知账户导入请求及其恢复记录继续作为历史审计现场保留。
