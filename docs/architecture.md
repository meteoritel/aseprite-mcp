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
| 服务装配 | 从目录装配核心工具和扩展发现入口，加载运行指令，管理会话调度、首次成功提示与退出。 | [服务入口](../aseprite_mcp/__init__.py) · [运行指令](../aseprite_mcp/instructions.md) · [工具目录](../aseprite_mcp/tool_catalog.py) · [检索排序](../aseprite_mcp/tool_search.py) · [契约视图](../aseprite_mcp/tool_discovery.py) |
| 工具层 | 将画布、像素、动画、审阅和导出的业务意图转换为工程操作，再组织领域结果。 | [tools/](../aseprite_mcp/tools) |
| 核心模块 | 提供输入与结果契约、工作流 `next` 路由、活跃工程、运行时请求、原生提交、进程执行和共享的图像逻辑。 | [core/](../aseprite_mcp/core) · [运行时调用](../aseprite_mcp/core/operations.py) |
| Lua 运行时 | 将具名操作分派到静态模块，通过 Aseprite API 定位图层和 cel、执行事务、采样图像及保存暂存工程。 | [入口](../aseprite_mcp/lua_runtime/run.lua) · [Lua 模块](../aseprite_mcp/lua_runtime) |

## 批处理协议

Python 把操作名和参数写入每次调用独有的临时请求文件。Aseprite 通过 `--script-param` 接收运行时目录和请求、结果文件路径。Lua 入口按显式操作表加载模块，将成功结果或带 Lua 源位置的错误写入 JSON。Python 校验结果形状与所需产物，调用结束时清理临时文件。进程适配器处理启动、诊断输出、超时和取消。直接 CLI 导出使用 Aseprite 的批处理参数，用户自行保存的 Lua 按原文执行并返回 stdout。

单点读回在结果中携带 RGBA 值。矩形和独立 cel 使用逐行排列的原始 RGBA 文件，帧审阅的可见合成使用 PNG。Python 校验采样区域及文件内容，在该数据上生成字符图、差异、预览和会话快照。 [像素读回](../aseprite_mcp/lua_runtime/pixels.lua) · [帧采样](../aseprite_mcp/lua_runtime/review.lua)

## 工程模型

sprite 包含画布、图层树和时间线。cel 是图层与帧交点的图像，带位置和不透明度。tag 描述时间线的播放范围与方向。tilemap cel 保存瓦片索引，渲染时结合 tileset。

工具通过图层路径和帧号定位 cel。帧号从 1 开始，画布坐标以左上角为原点。会话记住活跃工程路径，每次批处理重新定位编辑目标。

## 编辑、审阅与交付

- **编辑**在暂存工程上生成结果，验证原生格式后发布。`create_canvas` 在同一次批处理中初始化图层、嵌套图层组和色板，并回显完整图层路径。外部栅格导入（含 `create_atlas_project`）先由 Python 按源图调色板与 `tRNS` 解码为 8 位 RGBA，再交给 Aseprite；目标工程须为 RGB，回执只在保存前核对重叠区的实际像素后报告落点与计数。导入存在画布重叠且目标 cel 实际存在时，`next` 推荐按重叠区执行只读图层预览；未创建目标 cel 时不发出读取 cel 的引导。`draw_sprite_maps` 聚合网格诊断后按输入顺序写入，可同步保存色板，并按补丁报告跳过、出界、相同、变化及结构变化；只有最终文件确有净变化才发布。`draw_geometry` 在一次提交中按顺序光栅化同帧的多边形与路径；UI 扩展（`draw_bevel_panel` 与 `draw_nine_slice_panel`）在本地生成像素斜角面板或按原生 `slice.center` 裁剪拉伸/平铺后，通过同一原生提交路径写入目标 cel。 [网格绘制](../aseprite_mcp/tools/sprite_map.py) · [导入解码](../aseprite_mcp/core/raster_import.py) · [几何绘制](../aseprite_mcp/core/geometry.py) · [UI 面板](../aseprite_mcp/core/ui_panel.py) · [原生提交](../aseprite_mcp/core/editing.py)
- **审阅**在一次 Aseprite 批处理中采样可见合成和所选 cel，外部栅格图走 Pillow 只读路径。预览布局在分配图片前按整次请求求解尺寸与倍率；固定倍率在预算不足时给出只改 `preview_scale` 的只读重试参数，提交后审阅失败仍保留写入结果和可用比较基线。`EditReview` 与 `review_frame` 明确标出内联预览倍率（1–8 或 `"auto"`），并指向 `review_contact_sheet`（1–16）。`get_sprite_map` 与 `review_frame` 共用同一个区域入参。会话快照支持纯合成、图层子集与重排复审。联系表拼接多文件、多帧或多切片，支持 `overflow_policy="wrap"`（默认）或 `"fit_scale"`（保列缩倍率），并在回执与摘要中披露 `requested_columns`、`requested_scale` 和 `layout_adjustment_reason`。 [帧审阅](../aseprite_mcp/core/frame_review.py) · [预览渲染](../aseprite_mcp/core/preview_render.py) · [会话快照](../aseprite_mcp/core/review_snapshots.py) · [联系表](../aseprite_mcp/tools/review.py)
- **像素诊断**通过有界 RGBA 样本计算透明度、同色八邻域孤立实色（附显式判定口径字段）、非透明像素连通区域（按需启用 `components`）、外轮廓、接缝与指定轴的外缘偏离。采样复用帧合成或直接读取目标 cel。剪影、灰阶和 3×3 平铺按请求生成，计入预览预算，差异与快照使用原始样本。 [像素采样](../aseprite_mcp/core/pixel_sample.py) · [像素度量](../aseprite_mcp/core/pixel_metrics.py)
- **写后即审**在同一个 Aseprite 进程中完成网格编辑或托管 Lua，再对暂存版本采样。零改动网格采样原工程。编辑结果和采样结果分别写出，Python 在确认发布状态后生成审阅回执和预览。用户自行保存的 Lua 完成后从磁盘独立采样。 [编辑发布](../aseprite_mcp/core/editing.py) · [写后审阅](../aseprite_mcp/core/frame_review.py)
- **交付**在发布前校验图像及元数据。发布多个文件时，发生 I/O 错误会尝试恢复已替换的目标。`export_slice_project` 按命名切片与图层组从单帧 RGB 源工程无损裁剪并平移至局部原点，保留完整切片画框、透明留白、图层属性与可选重命名/色板，在写前核对可见合成一致性并经暂存验证后原子替换目标。Minecraft Java Edition 动画的 `.png.mcmeta` 表达播放顺序与时长。单件静态纹理默认只发布 PNG，`emit_mcmeta="always"` 同时发布空 sidecar。单帧切片从同一张原生渲染快照裁切各区域，`export_slices_to_minecraft` 默认 `emit_mcmeta="always"` 为每张 PNG 写入静态空 `.png.mcmeta`，`emit_mcmeta="auto"` 仅发布静态 PNG 并校验既有 sidecar 不冲突。纯 PNG 导出共享 `png_encoding` 参数，在暂存阶段决定最终 PNG 的编码：`default` 保留原始输出，`auto` 仅在无损索引 PNG 的单文件字节数严格更小时替换，`indexed` 强制无损索引输出并在超过 256 个可区分条目时报错且不发布。索引编码将所有透明像素归并到索引 0 的 `(0, 0, 0, 0)`，按条目数选择最小合法位深，并保留源 PNG 的色彩解释元数据；`export_atlas` 在编码后计算清单 `sha256`。 [PNG 编码](../aseprite_mcp/core/png_encoding.py) · [导出](../aseprite_mcp/tools/export.py)

## 会话与失败

同一服务会话按规范化文件路径加异步读写锁。请求在等待锁前绑定隐式活跃工程。不同工程的调用可并行执行，受 `ASEPRITE_MAX_CONCURRENCY` 约束。同一工程的写操作串行，写后即审持锁至审阅回执生成，持久预览目标也参与锁调度。外部编辑器和其他会话各自管理进程。

原生编辑在提交前失败时保留目标工程。Lua 默认自行保存，`auto_save=True` 在工作副本上运行并在成功后发布绑定的 sprite。提交后审阅失败时，回执同时包含写入状态与审阅错误。会话退出时清理临时预览，经 `save_preview_to` 写入的预览独立保存。 [并发调度](../aseprite_mcp/core/concurrency.py) · [进程执行](../aseprite_mcp/core/commands.py) · [会话状态](../aseprite_mcp/core/state.py)
