# 本地开发

## 启动

开发环境使用 Python 3.13+、uv 和本机 Aseprite。在仓库根目录运行以下命令。

```sh
uv sync --locked
uv run --locked -m aseprite_mcp
```

服务通过 stdio 启动，读取仓库根目录的环境文件和包内运行指令。`ASEPRITE_PATH` 或 PATH 用来定位 Aseprite。`ASEPRITE_MCP_WORKSPACE`（兼容旧拼写 `ASERITE_MCP_WORKSPACE`）指定相对素材及新建工程路径的基准，默认使用服务工作目录；`ASEPRITE_MAX_CONCURRENCY` 控制并行 Aseprite 子进程上限（默认 4）。 [环境变量示例](../sample.env) · [运行指令](../aseprite_mcp/instructions.md) · [配套 Skill](../skills/aseprite-mcp-use/SKILL.md)

客户端从其他目录启动时，使用 `uv --directory <仓库绝对路径> run --locked -m aseprite_mcp`。Codex 使用 TOML 配置，支持 `mcpServers` 的客户端使用 JSON。 [安装与配置](../README.md#安装与配置)

## 维护工具契约

1. 在工具层定义函数。用类型注解描述输入与输出，用 docstring 描述用途。工具目录为描述和建议提供工作流步骤。docstring 的 `Args` 和 Pydantic 字段描述进入输入 schema。 [契约实现](../aseprite_mcp/core/contracts.py)
2. 在目录中登记通道、步骤、资源策略、副作用、意图分组与双语检索词。为每个工具提供输入示例，将最小示例放在首位。装配时校验示例，`search_tools(detail="call")` 返回首条，`detail="full"` 返回全部。 [工具目录](../aseprite_mcp/tool_catalog.py)
3. 通过真实 stdio 检查核心工具列表、扩展发现和实际执行结果。 [契约测试](../tests/contract/test_discovery_and_schemas.py) · [会话协议](../tests/contract/test_session_protocol.py)

核心工具、发现工具、经 `call_tool` 路由的扩展工具和目录示例共用 [`ContractTool` 入参校验](../aseprite_mcp/core/contracts.py)。入口先拒绝未知顶层字段和非有限数，再用 Pydantic 的 `model_validate_json(..., strict=True)` 校验 JSON 原值，跳过 SDK 的 `pre_parse_json`。字符串 `"null"` 保留为字面名称，数组 `["UI", "Button"]` 表示逐段匹配的图层路径。对象和数组须直接传入。整数参数拒绝数字字符串、布尔值和 `5.0` 这样的浮点数，浮点参数接受整数，布尔参数只接受 JSON 布尔值。

用类型注解声明固定枚举、数值范围和非空约束。在 [工具目录](../aseprite_mcp/tool_catalog.py) 登记 `ExclusiveArguments`，由同一规则生成参数说明、发现卡的 `required_choices` 和 `exclusive_constraints`。`ContractTool` 在参数解析后、获取工程资源锁前执行这些规则。依赖工程内容或参数组合的业务条件留在工具层。例如[原生滤镜](../aseprite_mcp/tools/native_fx.py)在 `width` 和 `height` 同时为正时选择矩形区域，任一尺寸非正时处理整个 cel。

发布的 Schema 内联展开模型，省去 `$defs` 和 `$ref`。输入顶层保持扁平，`LayerGroupSpec` 展示两层字段，运行时递归校验完整层级。`tools/list` 统一使用 `LISTED_OUTPUT_SCHEMA` 输出信封，详细输出契约通过 [`search_tools(detail="full")`](../aseprite_mcp/tool_discovery.py) 获取。

[`AsepriteServer`](../aseprite_mcp/__init__.py) 对 `tools/call` 中未注册的原生工具名返回顶层 JSON-RPC `-32602` 错误。误直调扩展名时，消息会提示改用 `call_tool`。已知工具的预写参数校验失败（含未知字段、非有限数、Pydantic 校验与互斥规则）经 `ContractValidationError` 返回 `isError: true`，同时保留可读文本与 `structuredContent`（`write_status: "not_started"`、`stage: "validation"`、`tool` 与 `issues`）；业务错误及传给 `call_tool` 的未知扩展名或核心工具名返回 `isError: true` 的工具结果。

## 添加内置 Lua 操作

1. 按行为选择 `lua_runtime` 中的模块，在 `run.lua` 显式登记操作名。复用图层定位、帧与 cel 操作、可见合成以及暂存保存。 [运行时入口](../aseprite_mcp/lua_runtime/run.lua)
2. 在 Python 工具边界处理输入契约，传入结构化参数并声明结果类型。只读操作用 `run_operation`，原生编辑用 `execute_edit_operation`。需要返回额外业务数据的编辑使用 `execute_edit_with_data`。 [运行时调用](../aseprite_mcp/core/operations.py) · [原生发布](../aseprite_mcp/core/editing.py)
3. Lua 操作返回业务值，失败时抛出错误。编辑操作用 `project.save` 保存到入口提供的暂存路径，并返回本次编辑的图层路径。原生发布由 Python 完成。像素和预览使用调用方提供的临时文件路径。 [暂存保存](../aseprite_mcp/lua_runtime/project.lua) · [像素采样](../aseprite_mcp/lua_runtime/pixels.lua)

## 验证

包内 Lua 源码使用 Lua 5.4 和 Aseprite 宿主 API。本地开发通过 PyCharm（EmmyLua2 插件）直接检查报错与跳转；如需 Aseprite API 补全与类型检查，可在仓库根目录配置 `.emmyrc.json`（设置 `runtime.version` 为 `"Lua5.4"`、`runtime.requirePattern` 为 `["?.lua"]`、`workspace.workspaceRoots` 为 `["aseprite_mcp"]`），并将 `workspace.library` 指向本地的 Aseprite Lua 类型定义目录（如放在已忽略的 `.local/lua-defs/aseprite-type-definition/definitions`，不要放入 `aseprite_mcp/lua_runtime/`）。

测试按真实边界分为四组。一个故障只放在能证明它的最低成本真实边界验证，不为测试增加生产开关或平行实现。

- `tests/unit`：不启动 Aseprite 或 MCP 子进程。覆盖纯规则与真实文件边界：播放顺序、Minecraft 元数据与 sidecar 判定、文件发布与回滚、启动说明读取、外部栅格读取与暂存 PNG 编码。文件事务使用真实临时文件，只在操作系统操作点注入确定性失败，不替换发布逻辑。
- `tests/contract`：真实 MCP stdio 上的协议握手、工具发现、Schema、参数入口校验与会话隔离，不依赖 Aseprite。只读发现共用无状态 server；带活动文件、快照或退出清理的会话保持独立启动。
- `tests/native`：只验证真实 Aseprite 才能产生的结果，例如实际像素、图层与帧、隐藏 cel、tilemap、导出文件与独立解码结果，以及验证后才发布的真实接线；找不到可用 Aseprite 时直接报配置失败。纯规则和逐项参数矩阵不在这一层重复。
- `tests/lifecycle`：真实操作系统子进程树回收、取消、超时、输出超限与客户端断开后的清理。

默认测试只运行 `unit` 与 `contract`，可在没有 Aseprite 的环境中验证；GitHub Actions 工作流执行同一默认快组。测试工程写入 pytest 临时目录。

```sh
uv run --locked python -B -m pytest -p no:cacheprovider
```

需要原生或生命周期覆盖时显式运行对应目录：

```sh
uv run --locked python -B -m pytest -p no:cacheprovider tests/native
uv run --locked python -B -m pytest -p no:cacheprovider tests/lifecycle
```
