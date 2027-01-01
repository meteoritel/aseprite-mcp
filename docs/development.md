# 本地开发

## 启动

开发与客户端共用 uv 项目环境（建议 `0.11+`）。[`.python-version`](../.python-version) 选择 Python 3.13，[发行包](../pyproject.toml) 要求 Python ≥ 3.13。安装本机 Aseprite `1.3+` 后，在仓库根目录运行以下命令。

```sh
uv sync --locked
uv run --locked aseprite-mcp check
uv run --locked aseprite-mcp
```

服务通过 stdio 启动（也兼容 `uv run --locked -m aseprite_mcp`），读取仓库根目录 `.env`（可从 `sample.env` 复制创建）和包内运行指令。Aseprite 定位顺序为：进程 / 客户端 `env` > 仓库根 `.env` > `PATH` > 常见默认安装位置。`ASEPRITE_MCP_WORKSPACE`（兼容旧拼写 `ASERITE_MCP_WORKSPACE`）指定相对素材及新建工程路径的基准，默认使用服务工作目录；`ASEPRITE_MAX_CONCURRENCY` 控制并行 Aseprite 子进程上限（默认 4）。 [环境变量示例](../sample.env) · [运行指令](../aseprite_mcp/instructions.md) · [配套 Skill](../skills/aseprite-mcp-use/SKILL.md)

客户端从其他目录启动时，使用 `uv run --project <仓库绝对路径> --locked aseprite-mcp` 以保留客户端工作目录。Codex 使用 TOML 配置，支持 `mcpServers` 的客户端使用 JSON。 [安装与配置](../README.md#安装与配置)

离线时，已安装 Python 3.13 且依赖和构建工具已缓存的主机可以给 `uv sync` 和 `uv run` 加上 `--offline --no-python-downloads`。项目环境已同步时，客户端也可直接使用该环境中 `aseprite-mcp` 的绝对路径。

`check` 和原生测试夹具共用[能力预检](../aseprite_mcp/core/preflight.py)。版本命令和[内存像素探针](../aseprite_mcp/lua_runtime/preflight.lua)分别限时 15 秒，均不读取标准输入。`launch failed` 表示无法定位或启动程序；`wrong product` 和 `unsupported version` 表示程序或版本不符；`missing capability` 指出失败的 Lua 操作；`inconclusive` 表示超时、版本无法识别或缺少可信回执。工作目录可写不代表其他目录支持新文件独占发布。

## 独立 wheel 验收

版本只改包内的 [`__version__`](../aseprite_mcp/__init__.py)。[Hatchling](../pyproject.toml) 从源码读取发行版本，CLI 和 MCP 握手直接使用同一值；源码启动不依赖安装元数据。修改版本后用 `uv sync --locked` 刷新可编辑安装。

在仓库根目录构建 wheel 并导出锁定的运行依赖，不把可编辑项目本身放进依赖清单：

```sh
uv build --wheel
uv export --locked --no-dev --no-emit-project --format pylock.toml --output-file dist/pylock.toml
```

进入仓库外的空目录，用新环境安装刚构建的 wheel。将 `REPO` 替换为仓库绝对路径，`WHEEL` 替换为本次构建的完整文件名。独立安装不读取仓库的 `.env`；自动发现不到 Aseprite 时，在当前终端设置 `ASEPRITE_PATH`。

```sh
uv venv --python 3.13 wheel-env
uv pip install --python wheel-env -r "REPO/dist/pylock.toml"
uv pip install --python wheel-env "REPO/dist/WHEEL"
uv pip check --python wheel-env
wheel-env/Scripts/python.exe -I "REPO/scripts/check_wheel.py"
```

macOS / Linux 最后一行改用 `wheel-env/bin/python`。[验收脚本](../scripts/check_wheel.py) 核对包路径、发行元数据、Python 和 CLI 版本，运行 `check`，读取 Minecraft 版本表，再通过 stdio 验证 `serverInfo.version`、内置指令和 Lua 创建、写入、回读像素的结果。`-I` 隔离源码搜索路径，子进程不继承 `PYTHONPATH`。在未安装 Aseprite 的 CI 环境中，使用 [`scripts/verify_wheel_ci.py`](../scripts/verify_wheel_ci.py) 执行不含原生像素往返的独立 wheel 与 stdio 握手验证。

## 发布 GitHub Release

发布采用**同 Release 双资产**模型，由推送 `v<__version__>` 标签触发：每次发版前需同步更新 [`aseprite_mcp/__init__.py`](../aseprite_mcp/__init__.py) 中的 `__version__` 与根目录 [`CHANGELOG.md`](../CHANGELOG.md) 中对应的 `## [<version>]` 区块。[Release 工作流](../.github/workflows/release.yml) 仅在 `v*` 标签推送时触发（常规锁校验与单测/契约测试由 [CI 工作流](../.github/workflows/ci.yml) 在分支推送与 PR 时完成，不在此重复执行），在 `windows-2025` 上调用 [`scripts/build_release_assets.py`](../scripts/build_release_assets.py) 校验标签与版本号一致性、从 [`CHANGELOG.md`](../CHANGELOG.md) 提取对应版本区块作为 Release Notes、按 [`.python-version`](../.python-version) 与当前标签/仓库渲染安装脚本默认值并产出以下资产，随后在仓库外独立虚拟环境执行 `verify_wheel_ci.py` 并冒烟测试 [`scripts/install-windows.ps1`](../scripts/install-windows.ps1)，全部通过后自动创建或更新 GitHub Release（预发布标签自动标记为 `--prerelease`）：

- `aseprite_mcp-<version>-py3-none-any.whl`：MCP 本体发行包（安装后不读取仓库根 `.env`，变量通过客户端 `env` 配置）
- `aseprite-mcp-use-skill.zip`：独立配套 Skill 压缩包（解压顶层为 `aseprite-mcp-use/`）
- `install-windows.ps1`：Windows 幂等安装与更新脚本（默认绑定本次发布的标签、仓库与 Python 版本，支持 `-WheelPath` 离线安装）
- `SHA256SUMS.txt`：资产校验文件

本地发版预演命令：

```sh
uv run --no-project python scripts/build_release_assets.py --out-dir dist/release --notes-out dist/release-notes.md
```

## 维护工具契约

1. 在工具层定义函数。用类型注解描述输入与输出，用 docstring 描述用途，并在回执所有者处通过薄 [workflow](../aseprite_mcp/core/workflow.py) 包装器（`next_step`、`safe_next` 与共享基础模板）声明业务 `next` 引导；终端类工具直接保持空 `next`。工具目录为描述和建议提供工作流步骤，docstring 的 `Args` 和 Pydantic 字段描述进入输入 schema。 [契约实现](../aseprite_mcp/core/contracts.py)
2. 在目录中分别指定实现模块和检索分类，登记通道、步骤、资源策略、副作用、意图分组与双语检索词。为每个工具提供输入示例，将最小示例放在首位。装配时校验示例，`search_tools(detail="call")` 返回首条，`detail="full"` 返回全部。 [工具目录](../aseprite_mcp/tool_catalog.py)
3. 通过真实 stdio 检查核心工具列表、扩展发现和实际执行结果。 [契约测试](../tests/contract/test_discovery_and_schemas.py) · [会话协议](../tests/contract/test_session_protocol.py)

核心工具、发现工具、经 `call_tool` 路由的扩展工具和目录示例共用 [`ContractTool` 入参校验](../aseprite_mcp/core/contracts.py)。入口先拒绝未知顶层字段和非有限数，再用 Pydantic 的 `model_validate_json(..., strict=True)` 校验 JSON 原值，跳过 SDK 的 `pre_parse_json`。字符串 `"null"` 保留为字面名称，数组 `["UI", "Button"]` 表示逐段匹配的图层路径。对象和数组须直接传入。整数参数拒绝数字字符串、布尔值和 `5.0` 这样的浮点数，浮点参数接受整数，布尔参数只接受 JSON 布尔值。

用类型注解声明固定枚举、数值范围和非空约束。在 [工具目录](../aseprite_mcp/tool_catalog.py) 登记 `ExclusiveArguments`，由同一规则生成参数说明、发现卡的 `required_choices` 和 `exclusive_constraints`。`ContractTool` 在参数解析后、获取工程资源锁前执行这些规则。工具层直接使用解析后的模型，处理依赖工程内容的规则。原生滤镜用 `region` 指定区域，省略时作用于整个 cel。嵌套请求的互斥条件由对应的解析入口处理。

发布的 Schema 内联展开模型，省去 `$defs` 和 `$ref`。输入顶层保持扁平，`LayerGroupSpec` 展示两层字段，运行时递归校验完整层级。`tools/list` 统一使用 `LISTED_OUTPUT_SCHEMA` 输出信封，详细输出契约通过 [`search_tools(detail="full")`](../aseprite_mcp/tool_discovery.py) 获取。

[`AsepriteServer`](../aseprite_mcp/__init__.py) 将所有工具调用委托给 [`ToolDispatcher`](../aseprite_mcp/tool_dispatch.py)。直接调用未注册名称或误直调扩展名时返回顶层 JSON-RPC `-32602` 错误（误直调扩展名会提示改用 `call_tool`）。经 `call_tool` 调用扩展时，入口先校验外层 `(name, arguments)` 信封并依据目录的 `invocation` 规则解析目标扩展，再与核心工具共享同一执行管线（单次 `ContractTool` 校验、单次资源调度、单次结果转换与统一错误规范化）。

- 已知工具及 `call_tool` 信封的参数错误由 `ContractValidationError` 返回 `isError: true`、可读文本与 `structuredContent`（`write_status: "not_started"`、`stage: "validation"`、`tool` 与 `issues`）。
- 质量读取、图层采样和预览超限，以及[文件发布器](../aseprite_mcp/core/file_publication.py) 抛出的 `StructuredToolError`，保留可读文本与结构化载荷。`PublicationFailure.stage` 区分 `prepare`、`preflight`、`commit`、`confirm`；`write_status` 区分未安装任何目标的 `not_started`、已安装项全部恢复的 `restored`、需人工恢复的 `recovery_required`。检查 `target` 与 `files` 中各项的 `applied`、`restored`、`error` 和可用的 `backup`，不要把恢复失败归为参数错误或自动重放。
- 其他业务错误和未预期异常按目标工具名返回 `isError: true`。通过 `call_tool` 传入未知扩展名或核心工具名时，错误归属 `call_tool`。

## 添加内置 Lua 操作

1. 按行为选择 `lua_runtime` 中的模块，在 `run.lua` 显式登记操作名。复用图层定位、帧与 cel 操作、可见合成以及暂存保存。 [运行时入口](../aseprite_mcp/lua_runtime/run.lua)
2. 在 Python 边界解析入参并声明结果类型。只读操作用 `run_operation`；原生编辑用 `execute_edit_operation` 或 `execute_edit_with_data`。新建、另存或先读后改时，在首次判断覆盖许可或读取旧内容时绑定 `destination`，将实际来源作为 `inputs` 传入，不在提交前重取基线。托管脚本用 `execute_managed_script`，由执行器在复制前绑定版本。内联审阅传 `PreparedFrameReview`。 [运行时调用](../aseprite_mcp/core/operations.py) · [原生发布](../aseprite_mcp/core/editing.py)
3. Lua 操作返回业务值，失败时抛出错误。局部像素写入复用 [cel 净差与写回](../aseprite_mcp/lua_runtime/cel_edit.lua)，按原始位置读取，仅限制写入范围。需要保存时用 [project.save](../aseprite_mcp/lua_runtime/project.lua) 写入入口提供的暂存路径，返回变更图层路径。[像素采样](../aseprite_mcp/lua_runtime/pixels.lua)与预览使用调用方提供的临时路径。
4. `run.lua` 向同一 `results.jsonl` 依次写入主结果和可选审阅记录。主结果成功不等于发布成功；Python 校验暂存工程并按[文件条件](architecture.md#文件发布)发布，再处理审阅结果。已提交后的审阅失败只重试 `review_frame`。

## 验证

包内 Lua 源码使用 Lua 5.4 和 Aseprite 宿主 API。仓库根目录已提供 [`.emmyrc.json`](../.emmyrc.json) 供 PyCharm（EmmyLua2 插件）进行报错检查与跳转；如需 Aseprite API 补全与类型检查，在仓库根目录将类型定义克隆到已忽略的 `.local/` 目录（不要放入 `aseprite_mcp/lua_runtime/`）：

```sh
git clone https://github.com/Tsukina-7mochi/aseprite-type-definition.git .local/lua-defs/aseprite-type-definition
```

测试按真实边界分为四组。一个故障只放在能证明它的最低成本真实边界验证，不为测试增加生产开关或平行实现。

- `tests/unit`：不启动 Aseprite 或 MCP 子进程。覆盖纯规则与真实文件边界：播放顺序、Minecraft 元数据与 sidecar 判定、审阅可行性与预览/质量预算规划、薄 `workflow` 包装与回执侧 `next` 引导及写入后降级隔离、统一工具执行分派与核心/扩展错误规范化、原生编辑提交事务与内联审阅故障优先级（经内部批处理 adapter seam 使用本地替身）、文件发布与回滚、启动说明读取、外部栅格读取与暂存 PNG 编码。文件事务使用真实临时文件，只在操作系统操作点注入确定性失败，不替换发布逻辑。
- `tests/contract`：真实 MCP stdio 上的协议握手、工具发现、Schema、参数入口校验与会话隔离，不依赖 Aseprite。只读发现共用无状态 server；带活动文件、快照或退出清理的会话保持独立启动。
- `tests/native`：只验证真实 Aseprite 才能产生的结果，例如实际像素、图层与帧、隐藏 cel、tilemap、导出文件与独立解码结果，以及验证后才发布的真实接线；找不到可用 Aseprite 时直接报配置失败。纯规则和逐项参数矩阵不在这一层重复。
- `tests/lifecycle`：真实操作系统子进程树回收、取消、超时、输出超限与客户端断开后的清理。

默认测试只运行 `unit` 与 `contract`，无需安装 Aseprite。测试工程写入 pytest 临时目录。

[GitHub Actions 工作流](../.github/workflows/ci.yml) 在 `ubuntu-24.04` 和 `windows-2025` 上运行同一组快测。工作流按提交 SHA 固定 Action，校验指定版本的 `uv` 安装包，再执行 `uv lock --check` 和 `uv sync --locked`。

```sh
uv run --locked python -B -m pytest -p no:cacheprovider
```

需要原生或生命周期覆盖时显式运行对应目录：

```sh
uv run --locked python -B -m pytest -p no:cacheprovider tests/native
uv run --locked python -B -m pytest -p no:cacheprovider tests/lifecycle
```
