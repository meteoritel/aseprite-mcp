# 开发者文档

Aseprite MCP 将绘制、审阅和导出请求转换为本机 Aseprite 批处理，以 `.aseprite` 或 `.ase` 工程保存可编辑状态。PNG、GIF 和 Minecraft 纹理是从该工程生成的交付产物。

## 阅读路径

1. 了解 MCP 请求如何进入工具层，以及工程如何编辑、读取和交付。 [运行架构](architecture.md)
2. 启动服务、运行测试、维护工具契约。 [本地开发](development.md)

## 工具契约

`tools/list` 返回固定的核心工具和发现入口，附输入 Schema 与公共输出信封。初始化时通过 `instructions` 提示加载 [aseprite-mcp-use](../skills/aseprite-mcp-use/SKILL.md)。成功回执使用 `summary`、`data` 和 `next`。JSON 文本与 `structuredContent` 内容一致。

- 用 `search_tools` 按中英文意图检索，`category` 可限定类别。默认 `brief` 给出调用入口、必填字段、副作用和选择依据。`required_choices` 每组必选一项，`exclusive_constraints` 每组至多选一项。
- `match_kind` 区分精确名称、意图命中、歧义、模糊建议与浏览。用 `search_tools(query="review_frame", detail="call", limit=1)` 取得完整输入 Schema 和一条示例。遇到歧义、模糊建议或浏览时，先从摘要中选定工具名。需要输出 Schema 或全部示例时再用 `detail="full"`。
- `invocation="direct"` 的工具按名称调用。`invocation="call_tool"` 的扩展通过 `call_tool(name=..., arguments=...)` 调用。搜索的 `next` 仅用于读取契约。业务回执中的 `next` 按 `when` 选择，调用前补齐 `missing_args`，扩展参数放入 `arguments`。

### 创建与绘制

新建静态资产按[首轮色块示例](../skills/aseprite-mcp-use/SKILL.md#first-color-pass-for-a-new-static-asset)操作。用 `create_canvas` 建立语义图层与分组，分层绘制被遮挡的像素。只在按字符拆分现成的可见网格时用 `create_layered_sprite`。

有可绘制图层时，`create_canvas` 在 `next[].when` 中给出 JSON 模板。`args` 只带工程路径、共享帧号和内联 `review`，`maps` 留给调用方填写。首轮只画轮廓和大色块，按场景设置 `review.backgrounds`，在 `thumbnail_sizes=["native"]` 的原尺寸视图核对朝向、角度和对比度，再补细节。

`create_canvas.palette` 保存有序颜色数组，`draw_sprite_maps.palette` 将字符映射到颜色。单图 `palette` 完整替代批次共享映射。帧号从 1 开始，在顶层共享或逐图指定；`review.frame_index` 只选择预览帧。行宽和未知字符的诊断使用从零开始的坐标。常用形状、抖动和描边通过 `search_tools` 获取输入契约与示例，几何与网格共享色板的协作约定见[像素画工艺](../skills/aseprite-mcp-use/references/pixel-art-craft.md)。

`draw_sprite_maps` 成功后才将显式指定的工程设为活动文件，包含合法的无变更批次和写入成功但内联预览失败的批次。多工程调用始终显式传 `filename`。用 `write_status` 判断批次是否提交，用 `patches` 查看逐步变化。已提交批次的 `layer_paths` 包含各步发生变化的目标，即使后续操作还原了该层。未提交时该列表为空。工程树由 `get_sprite_info` 提供。

添加一帧用 `add_frames(count=1)`，指定帧定时用扩展 `set_frame_durations(frames=[{"frame_index": 8, "duration_ms": 150}])`。跨帧差异用 `compare_frames`。

### 修补与复审

已有工程先用 `get_sprite_info` 确认图层路径与帧号，再用 `review_frame` 读取目标 RGB 图层的小块 `region`。独立审阅默认 `grid_mode="full"`，只看图用 `"none"`，内联审阅默认 `"none"`。

- `exact`：修改 `cel.edit` 或 `cels[].edit` 的副本，连同各自的色板传给 `draw_sprite_maps(maps=[...])`。副本带 `erase_transparent=true`，`.` 会擦除对应像素，须保留矩形内不打算修改的内容。普通新网格的 `.` 默认跳过。
- `omitted`：修补前用 `grid_mode="full"` 补读。`palette_capacity`：缩小区域并取得新基线。`missing_cel`：核对图层与帧，确需新增时在该位置绘制。

复审建议保留背景、缩略图、预览模式和倍率等场景选项。将返回的 `snapshot_id` 作为 `before_id`，仅在同一会话、文件、帧和区域内比较已采样图层或其子集。没有快照时省略 `before_id`。

`preview_scale="auto"` 选取能容纳全部视图的最大整数倍率（1–8），显式整数不降级。写入已提交而内联预览失败时，只重试 `review_frame`。超出预览预算时采用建议倍率；仍需缩小区域时去掉原 `before_id`。

### 检查与交付

`inspect_pixel_quality` 默认检查 `alpha`、`isolated`、`outline`。仅检查 `alpha`、`components` 中的一项或两项时上限为 262,144 像素，其他组合为 65,536。省略 `region` 时按完整画布计算，`sample_limit` 只限制返回明细。

审阅回执显式建议 `alpha`、`isolated`、`components`。区域超出这组检查的预算时，只建议 `alpha`、`components`；再超限则省略检查建议。`isolated` 统计八邻域内没有相同 RGBA 邻居的全不透明像素。用原尺寸视图核对高光等细节，用 `components` 判断分离的像素岛。

`export_frame` 直接写出整帧 PNG。纹理发布前用 `export_minecraft_texture` 或 `export_static_textures` 的 `dry_run=true` 查看 `changes[].status`。定位像素差异时用 `get_sprite_map` 读取 PNG 第 1 帧和工程目标帧的可见合成图（`composite=true`），沿用相同区域、字符色板、透明符号和 Alpha 阈值，比较两份 `lossy=false` 的网格。

`review_contact_sheet` 按整张 PNG 的边长与像素预算排版。默认统一放大 8 倍，`scale="auto"` 选可用的最大共同整数倍率。等格展示时单独传 `panel_size`，每项的 `effective_scale` 和 `content_boxes` 给出实际倍率及各背景下的画面范围。中文标题通过 `label_font` 指定本机字体，字体集合使用首个字面。详见[联系表示例](../skills/aseprite-mcp-use/SKILL.md#contact-sheets)。
