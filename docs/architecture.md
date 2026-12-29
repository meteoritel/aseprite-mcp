# 运行架构

Python 服务负责 MCP 会话、工具编排和文件发布。Aseprite 批处理负责打开、渲染和保存原生工程。批处理进程按执行启动，工程内容通过文件延续。

```mermaid
flowchart LR
    Client[MCP 客户端] --> Server[MCP 会话]
    Catalog[工具目录] --> Server
    Server --> Tools[工具层]
    Tools --> Core[工程操作]
    Core -->|操作与参数 JSON| Lua[Aseprite 批处理与静态 Lua]
    Lua -->|结果 JSON、RGBA 或 PNG| Core
    Lua --> Staging[暂存原生工程]
    Staging --> Core
    Core -->|验证并原子发布| Project[原生工程]
```

## 模块职责

| 模块 | 职责 | 源码 |
| --- | --- | --- |
| 服务装配 | 从目录装配公开核心工具与发现入口，通过统一执行分派协调路由、入参校验、资源调度、结构化错误规范化与会话退出。 | [服务入口](../aseprite_mcp/__init__.py) · [执行分派](../aseprite_mcp/tool_dispatch.py) · [运行指令](../aseprite_mcp/instructions.md) · [工具目录](../aseprite_mcp/tool_catalog.py) · [检索排序](../aseprite_mcp/tool_search.py) · [契约视图](../aseprite_mcp/tool_discovery.py) |
| 工具层 | 将画布、像素、动画、审阅和导出的业务意图转换为工程操作，组织领域结果与业务 `next` 引导。 | [tools/](../aseprite_mcp/tools) |
| 核心模块 | 提供输入与结果契约、薄 `workflow` 目标包装、审阅预算与可行性规划、活跃工程、运行时请求、原生提交、进程执行和共享图像逻辑。 | [core/](../aseprite_mcp/core) · [运行时调用](../aseprite_mcp/core/operations.py) |
| Lua 运行时 | 将具名操作分派到静态模块，通过 Aseprite API 定位图层和 cel、执行事务、实施采样预算硬保护及保存暂存工程。 | [入口](../aseprite_mcp/lua_runtime/run.lua) · [Lua 模块](../aseprite_mcp/lua_runtime) |

## 批处理协议

Python 把操作名和参数写入每次调用独有的临时请求文件。Aseprite 通过 `--script-param` 接收运行时目录和请求、结果文件路径。Lua 入口按显式操作表加载模块，将成功结果或带 Lua 源位置的错误写入按行分隔的 JSON 结果文件（`results.jsonl`）。主结果先写入临时文件并原子重命名落盘，请求内联审阅时再向同一结果文件追加审阅记录。Python 顺序读取并校验每条记录与所需产物，调用结束时清理临时文件。进程适配器处理启动、诊断输出、超时和取消。直接 CLI 导出使用 Aseprite 的批处理参数，用户自行保存的 Lua 按原文执行并返回 stdout。

单点读回在结果中携带 RGBA 值。矩形和独立 cel 使用逐行排列的原始 RGBA 文件，帧审阅的可见合成使用 PNG。Python 校验采样区域及文件内容，在该数据上生成字符图、差异、预览和会话快照。 [像素读回](../aseprite_mcp/lua_runtime/pixels.lua) · [帧采样](../aseprite_mcp/lua_runtime/review.lua)

## 工程模型

sprite 包含画布、图层树和时间线。cel 是图层与帧交点的图像，带位置和不透明度。tag 描述时间线的播放范围与方向。tilemap cel 保存瓦片索引，渲染时结合 tileset。

工具通过图层路径和帧号定位 cel。帧号从 1 开始，画布坐标以左上角为原点。会话记住活跃工程路径，每次批处理重新定位编辑目标。

## 工具调用

[工具目录](../aseprite_mcp/tool_catalog.py) 分别声明实现模块、检索分类、参数互斥规则、资源策略与 `invocation` 调用规则（核心工具为 `direct`，扩展工具为 `call_tool`）。[服务入口](../aseprite_mcp/__init__.py) 将直接名称调用与 `call_tool` 扩展调用收敛到统一的 [执行分派](../aseprite_mcp/tool_dispatch.py) 模块：`AsepriteServer` 处理直接名称路由，`call_tool` 校验外层 `(name, arguments)` 信封并解析扩展名称，两条入口汇入同一执行管线，完成单次 [ContractTool](../aseprite_mcp/core/contracts.py) 入参校验、单次活动工程绑定与资源锁调度、单次结果转换（结构化内容、JSON 文本与可选 PNG）以及统一异常规范化。业务 `next` 策略归属各回执所有者，由薄 [workflow](../aseprite_mcp/core/workflow.py) 模块集中查验目录目标、按 `invocation` 为扩展工具包装 `call_tool` 并通过 `safe_next` 隔离引导构造异常，避免已提交写入因引导异常被改判为失败。参数校验失败与预算类 `StructuredToolError` 在 `isError: true` 回执中同时返回可读文本与 `structuredContent`，核心与扩展工具统一归属到目标工具名。初始化指令提供 Skill 入口。

## 编辑与审阅

- [原生编辑](../aseprite_mcp/core/editing.py) 统一编排暂存工作副本、原生批处理、主结果校验、原子发布与内联审阅。网格绘制按输入顺序应用补丁，仅在最终状态变化时保存。网格、几何、描边和投影可按命名切片转换坐标并裁切写入。
- [时间轴](../aseprite_mcp/lua_runtime/timeline.lua) 按图层路径合并工程或映射源帧。合并时核对每帧可见合成。复制时只修改映射范围内的目标 cel。
- [审阅预算规划](../aseprite_mcp/core/review_budget.py) 统一帧审阅采样像素上限、预览排版可行性、质量检查像素预算、对称轴校验与有界裁切建议。Lua 采样在分配图像与写文件前保留硬保护，预算超限时返回结构化 `budget_exceeded` 载荷，Python 侧映射为携带结构化载荷的 `SamplingBudgetError`、`QualityBudgetError` 或 `PreviewBudgetError`。
- [帧审阅](../aseprite_mcp/core/frame_review.py) 从原生批处理或外部栅格读取合成与所选 cel。[像素度量](../aseprite_mcp/core/pixel_metrics.py) 和会话快照使用原始样本。[预览布局](../aseprite_mcp/core/preview_render.py) 与 Minecraft 视图共享[背景和字体](../aseprite_mcp/core/sheets.py)，帧预览、联系表和 Minecraft 分页分别按各自的预算排版。
- 网格编辑与 `auto_save=True` 的托管 Lua 在同一批处理事务中先落盘主结果并采样暂存工程；Python 校验并原子发布工程后锁定写入状态，再读取采样记录并渲染预览。提交后审阅、采样预算或预览预算失败时保留写入结果，返回 `ReviewFailure`（按需附带 `preview_budget` 或 `sampling_budget`）并由回执侧引导单独重试 `review_frame`。`run_lua_script` 在 `auto_save=False` 时保留原始脚本执行，按执行前后磁盘摘要报告状态。

## Minecraft 与静态交付

[Minecraft 子包](../aseprite_mcp/core/minecraft) 管理 Java Edition 资源路径、版本支持、模型几何与输出计划。[版本表](../aseprite_mcp/core/minecraft/versions.json) 按用途标明已验证的版本。方块模板定义固定切片、同名组和面到槽位的映射。植物按帧或标签顺序关联生长阶段、模型和方块状态。

[模型规格](../aseprite_mcp/core/minecraft/model_spec.py) 统一解析创建、更新、审阅和导出的几何与设置。显式形状替换工程几何，版本、水平朝向和 UV 模式各自按显式值、工程值、默认值取值。[自定义模型](../aseprite_mcp/core/minecraft/custom_block.py) 编译预设与盒体；[模型加载器](../aseprite_mcp/core/minecraft/model_loader.py) 解析静态 Java 模型 JSON 的继承链、贴图引用和 UV。两条路径都生成带 UV、纹理槽和剔除方向的面，供像素 UV 映射和按严重程度排序的诊断使用（多槽 `subpixel_uv` 聚合为单条提示）。

[模型工程规划](../aseprite_mcp/core/minecraft/model_project.py) 初始化或非破坏性更新切片、语义分组、可选底图和隐藏 UV 参考层，将有效规格保存到 `sprite.properties("aseprite_mcp").minecraft_model`。[纹理采样](../aseprite_mcp/core/minecraft/model_textures.py) 使用解析时绑定的来源，按槽混合读取原生切片、指定组、整张画布或静态 PNG（含资源包和矩形图集），依据 Alpha 选择渲染层。审阅的 `next` 使用同一解析结果生成回放参数，固定所选工程并保留显式覆盖。

[软光栅](../aseprite_mcp/core/minecraft/render.py) 先写入不透明与镂空面的深度，再按视图深度混合半透明面。[模型渲染](../aseprite_mcp/core/minecraft/custom_block_render.py) 支持正交、对角、基于 `front_facing` 的柔和正面 3/4、自定义 `(azimuth, elevation)` 视角及 2D UV 线框审阅页。[模型导出](../aseprite_mcp/core/minecraft/custom_block_export.py) 复用审阅所用的面、槽与 `front_facing` 朝向基准，按版本与加载器生成模型和方块状态。审阅已有模型 JSON 时，`next` 可建议从资源包创建可编辑工程，或用 `export_static_textures` 仅更新原生工程对应的贴图 PNG。

[原生采样](../aseprite_mcp/lua_runtime/delivery.lua) 在一次打开工程的过程中识别方块布局、检查溢出、采样各组。植物和[通用静态纹理](../aseprite_mcp/core/static_textures.py) 共用选帧与合成操作。静态导出按帧、切片或模型槽位生成有序目标；需要标签或完整时间轴时，先读[工程元数据](../aseprite_mcp/core/inspection.py)确定帧序。[静态交付](../aseprite_mcp/core/static_delivery.py)在采样前预留目标，采样后按相同顺序接收图像和 JSON。

`export_static_textures` 只计划 PNG。方块和植物可同时发布模型与方块状态。Minecraft 动画条用 `.png.mcmeta` 表达帧序与时长，GUI 切片用它记录九宫格边界。预演对所有目标和相邻元数据取读锁；实际交付对计划写入的文件取写锁，对保留的相邻元数据取读锁，检查静态 PNG 与动画元数据的冲突。

发布模块持锁比较解析后的 JSON，并将 PNG 等价判断交给 [PNG 编码模块](../aseprite_mcp/core/png_encoding.py)。默认比较完整的解码 RGBA；仅当已有 PNG 为调色板模式且请求为 `auto` 或 `indexed` 时，候选图的全透明像素按索引编码规则归为透明黑。等价文件保留原字节。预演和未变更项仍检查强制索引的调色板容量。预演或实际交付有冲突时不暂存，仅对待写文件编码和[批量发布](../aseprite_mcp/core/file_publication.py)。发布失败时尝试恢复已替换的文件。

## 会话与并发

[调度器](../aseprite_mcp/core/concurrency.py) 按规范化路径合并读写请求，同一路径写锁优先，按键排序等待、反向释放。兼容读可并行，但不能越过已排队的写者。同一进程、同一事件循环中的 MCP 入口和自行调度的工具共用 `resource_locks`。不同工程可并行，Aseprite 子进程数受 `ASEPRITE_MAX_CONCURRENCY` 约束。

[工具目录](../aseprite_mcp/tool_catalog.py) 的 `resources` 指定入口加锁策略；`None` 表示由工具内部安排锁。导出、Minecraft 模型工程创建与更新、Minecraft 审阅使用内部调度，直接调用 Python 函数也会加锁。隐式工程在等待前[绑定](../aseprite_mcp/core/state.py)，显式来源需要切换活动工程时，`Reservation.source` 将切换推迟到准备成功。

`resource_locks.prepare` 只允许重试只读准备。解析工程设置、模型 parent 链、资源包纹理或植物地面纹理时，先预留候选文件再检查其是否存在。新增锁不能立即取得或读锁需要升级时，释放本轮资源，按合并后的顺序重新获取并重读元数据。像素采样、底图导入、工程编辑和发布都在准备成功后执行，不随争用重放。

[普通导出](../aseprite_mcp/tools/export.py) 在采样前锁定补全后缀的目标、配套清单和显式预览。只有批处理才能确定文件名的编号序列和分层 PNG 保留暂存结果，释放来源锁后按实际替换目标整批取写锁。[Minecraft 审阅](../aseprite_mcp/tools/review.py)同样分开输入采样与输出发布：渲染后确定所有持久页名，取得整批写锁再保存。

[会话](../aseprite_mcp/core/session.py) 持有审阅快照和绑定到本机回环地址的 HTTP 预览服务。退出时关闭服务并清理临时预览，`save_preview_to` 指定的文件独立保存。
