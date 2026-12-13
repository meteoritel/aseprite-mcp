# 开发者文档

Aseprite MCP 将绘制、审阅和导出请求转换为本机 Aseprite 批处理，以 `.aseprite` 或 `.ase` 工程保存可编辑状态。PNG、GIF 和 Minecraft 纹理是从该工程生成的交付产物。

## 阅读路径

1. 了解 MCP 请求如何进入工具层，以及工程如何编辑、读取和交付。 [运行架构](architecture.md)
2. 启动服务、运行测试、维护工具契约。 [本地开发](development.md)

## 工具契约

`tools/list` 返回固定的核心工具和发现入口，附输入 Schema 与公共输出信封。每次会话首次成功调用会在 `notice` 提示加载 [aseprite-mcp-use](../skills/aseprite-mcp-use/SKILL.md)。如未安装，由用户选择继续或安装。JSON 文本与 `structuredContent` 内容一致。

- 用 `search_tools` 按中英文意图检索，`category` 可限定类别。默认 `brief` 给出调用入口、必填字段、副作用和选择依据。`required_choices` 每组必选一项，`exclusive_constraints` 每组至多选一项。
- `match_kind` 区分精确名称、意图命中、歧义、模糊建议与浏览。用 `search_tools(query="review_frame", detail="call", limit=1)` 取得完整输入 Schema 和一条示例。遇到歧义、模糊建议或浏览时，先从摘要中选定工具名。需要输出 Schema 或全部示例时再用 `detail="full"`。
- `invocation="direct"` 的工具按名称调用。`invocation="call_tool"` 的扩展通过 `call_tool(name=..., arguments=...)` 调用。搜索的 `next` 仅用于读取契约。业务建议中的 `missing_args` 由调用方按任务补齐，扩展参数放入 `arguments`。

新建单帧用 `add_frames(count=1)`，指定帧定时用扩展 `set_frame_durations(frames=[{"frame_index": 8, "duration_ms": 150}])`。修改单层时把 `review_frame` 返回的 `cel.edit` 副本改好后传入 `draw_sprite_maps(maps=[...])`，每项提供自己的色板或使用共享色板。复审沿用原始帧、区域、图层与 `before_id`。跨帧差异用 `compare_frames`，并排预览用 `review_contact_sheet`。
