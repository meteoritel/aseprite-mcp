# 开发者文档

Aseprite MCP 将绘制、审阅和导出请求转换为本机 Aseprite 批处理，以 `.aseprite` 或 `.ase` 工程保存可编辑状态。PNG、GIF 和 Minecraft 纹理是从该工程生成的交付产物。

## 阅读路径

1. 了解 MCP 请求如何进入工具层，以及工程如何编辑、读取和交付。 [运行架构](architecture.md)
2. 启动服务、运行测试、维护工具契约。 [本地开发](development.md)

## 工具契约

`tools/list` 返回核心工具和发现入口，附输入 Schema 与精简输出信封。`search_tools` 查询工具目录，默认返回摘要、必填参数名和调用入口。用工具名和 `detail="full", limit=1` 查输入与输出 schema 及示例。

### 客户端调用迁移

通过 `search_tools` 按工具名或类别查询调用方式。对返回 `invocation="call_tool"` 的工具，将原参数放入 `call_tool` 的 `arguments`，并把原工具名放入 `name`。逐帧定时使用 `set_frame_duration`，Minecraft Java Edition 贴图交付使用 `export_minecraft_texture`，二者均通过扩展入口。依赖业务结果字段的客户端可通过 `search_tools(detail="full")` 获取完整输出 Schema。
