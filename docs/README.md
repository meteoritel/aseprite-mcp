# 开发者文档

Aseprite MCP 将绘制、审阅和导出请求转换为本机 Aseprite 批处理，以 `.aseprite` 或 `.ase` 工程保存可编辑状态。PNG、GIF 和 Minecraft 纹理是从该工程生成的交付产物。

## 阅读路径

1. 了解 MCP 请求如何进入工具层，以及工程如何编辑、读取和交付。 [运行架构](architecture.md)
2. 启动服务、运行测试、维护工具契约。 [本地开发](development.md)

## 工具契约

`tools/list` 返回固定的核心工具和发现入口，附输入 Schema 与公共输出信封。初始化时通过 `instructions` 提示加载 [aseprite-mcp-use](../skills/aseprite-mcp-use/SKILL.md)。成功回执使用 `summary`、`data` 和 `next`。JSON 文本与 `structuredContent` 内容一致。

- 用 `search_tools` 按中英文意图检索，`category` 可限定类别。默认 `brief` 给出调用入口、必填字段、副作用和选择依据。`required_choices` 每组必选一项，`exclusive_constraints` 每组至多选一项。
- `match_kind` 区分精确名称、意图命中、歧义、模糊建议与浏览。用 `search_tools(query="review_frame", detail="call", limit=1)` 取得完整输入 Schema 和一条示例。遇到歧义、模糊建议或浏览时，先从摘要中选定工具名。需要输出 Schema 或全部示例时再用 `detail="full"`。
- `invocation="direct"` 的工具按名称调用。`invocation="call_tool"` 的扩展通过 `call_tool(name=..., arguments=...)` 调用。搜索的 `next` 仅用于读取契约。业务建议中的 `missing_args` 由调用方按任务补齐，扩展参数放入 `arguments`。

`create_canvas.palette` 保存有序颜色数组。有可绘制图层时，`next[].when` 给出包含图层路径和帧号的 JSON 模板。按实际设计填写 `rows` 和字符到颜色的映射后调用 `draw_sprite_maps`。单图 `palette` 完整替代批次共享映射。行宽和未知字符的诊断使用从零开始的坐标。常用形状、抖动和描边通过 `search_tools` 获取输入契约与示例，几何与网格共享色板的协作约定见[像素画工艺](../skills/aseprite-mcp-use/references/pixel-art-craft.md)。

`draw_sprite_maps` 成功后才将显式指定的工程设为活动文件，包含合法的无变更批次和写入成功但内联预览失败的批次。多工程调用始终显式传 `filename`。用 `write_status` 判断批次是否提交，用 `patches` 查看逐步变化。已提交批次的 `layer_paths` 包含各步发生变化的目标，即使后续操作还原了该层。未提交时该列表为空。工程树由 `get_sprite_info` 提供。

新建单帧用 `add_frames(count=1)`，指定帧定时用扩展 `set_frame_durations(frames=[{"frame_index": 8, "duration_ms": 150}])`。修改单层时把 `review_frame` 返回的 `cel.edit` 副本改好后传入 `draw_sprite_maps(maps=[...])`。复审沿用原始帧、区域、图层与 `before_id`。帧审阅与内联审阅默认用 `preview_scale="auto"` 选取能容纳全部视图的最大整数倍率（1–8），显式整数不降级。跨帧差异用 `compare_frames`。

只看图时设 `grid_mode="none"`。`inspect_pixel_quality` 按原始区域面积判断是否超限，省略 `region` 时按完整画布计算。仅检查 `alpha`、`components` 中的一项或两项时上限为 262,144 像素，其他组合为 65,536。`sample_limit` 只限制返回明细。

`review_contact_sheet` 按整张 PNG 的边长与像素预算排版。默认统一放大 8 倍，`scale="auto"` 选可用的最大共同整数倍率。等格展示时单独传 `panel_size`，每项的 `effective_scale` 和 `content_boxes` 给出实际倍率及各背景下的画面范围。中文标题通过 `label_font` 指定本机字体，字体集合使用首个字面。详见[联系表示例](../skills/aseprite-mcp-use/SKILL.md#contact-sheets)。
