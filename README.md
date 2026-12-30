# Aseprite MCP

通过 MCP 让 AI 助手调用本机 [Aseprite](https://www.aseprite.org/)，创建、编辑和导出像素画、动画及游戏纹理。作品保存在 `.aseprite`／`.ase` 原生工程中，可继续用 Aseprite 编辑。

## 可以做什么

- **绘制与编辑**　用字符网格、几何图形和文字绘制像素画。按 `slice_name` 定位切片，在局部坐标下裁切写入。[绘制规则](skills/aseprite-mcp-use/SKILL.md#coordinates-and-slices)
- **动画与时间轴**　把多个工程合并为可编辑的分层时间轴，或把指定图层复制到目标帧。支持线性和缓动补间、GIF、精灵表与动画预览。[动画与跨工程复制](skills/aseprite-mcp-use/references/animation-and-spritesheets.md)
- **读取与审阅**　检查合成画面、单层像素和帧间变化。用 `review_contact_sheet` 对比多个文件、帧或切片。[审阅与对比](skills/aseprite-mcp-use/SKILL.md#contact-sheets)
- **静态贴图**　`export_static_textures` 按帧、切片或方块槽位更新 PNG，保留现有模型和元数据。`dry_run` 预览差异，发布时跳过像素相同的文件。支持无损索引 PNG。[静态交付](skills/aseprite-mcp-use/references/static-delivery.md)
- **Minecraft Java Edition**　按[像素画指南](skills/aseprite-mcp-use/references/minecraft/pixel-art.md)设计材质。用[静态方块建模与 UV](skills/aseprite-mcp-use/references/minecraft/models-and-uvs.md)创建盒体或读取现有 JSON，定位共面重叠、纹理拉伸和共享贴图，按需导出模型或只更新 PNG。另见[完整方块与植物](skills/aseprite-mcp-use/references/minecraft/blocks-and-plants.md)和[物品、动画条与 GUI](skills/aseprite-mcp-use/references/minecraft/items-and-gui.md)。

核心工具由 MCP `tools/list` 提供。用 `search_tools` 按中英文意图浏览工具，选定后用 `search_tools(query="review_frame", detail="call", limit=1)` 这样的精确查询获取输入契约和示例。`detail="full"` 另含输出 Schema 与全部示例。配套的运行时指令与独立安装技能见 [运行指令](aseprite_mcp/instructions.md) 与 [配套 Skill](skills/aseprite-mcp-use/SKILL.md)。

## 安装与配置

安装 [uv](https://docs.astral.sh/uv/)（建议 `0.11+`）和本机 [Aseprite](https://www.aseprite.org/) `1.3+`。本地开发和 MCP 客户端共用 `uv` 项目环境：按 [`.python-version`](.python-version) 选择 Python 3.13，按 [`uv.lock`](uv.lock) 同步依赖，不用更换系统 Python。独立安装发行包要求 Python ≥ 3.13。

### 1. 同步依赖并自检

在仓库根目录执行：

```sh
uv sync --locked
uv run --locked aseprite-mcp check
```

`check` 列出 Python 解释器、依赖、包内资源、实际选用的 Aseprite 路径和配置来源，并检查工作目录能否写入临时文件。Aseprite 在 `PATH` 或常见安装位置（Windows Steam、`Program Files/Aseprite`、Scoop，macOS `/Applications/Aseprite.app`，Linux Steam）时可自动发现。

预检拒绝其他程序和明确低于 1.3 的版本。正式版和 `Aseprite 1.x-dev` 这样的开发构建都要在临时目录通过 Lua 脚本参数、JSON 编解码和内存像素读写检查。预检不打开用户工程，也不会随每次工具调用执行。

离线主机可用已安装的 Python 3.13 和已缓存的依赖执行 `uv sync --locked --offline --no-python-downloads`。环境已同步时，也可以直接运行 `.venv/Scripts/aseprite-mcp.exe check`（Windows）或 `.venv/bin/aseprite-mcp check`（macOS / Linux）。

服务会自动加载包内的 [instructions.md](aseprite_mcp/instructions.md) 作为 MCP `instructions`；如需在客户端中独立安装配套工作流指南，可安装或链接 [skills/aseprite-mcp-use](skills/aseprite-mcp-use/SKILL.md)。

### 2. 接入 MCP 客户端

推荐通过 `uv run --project` 启动：严格按 `uv.lock` 运行，同时保留客户端当前项目的工作目录，不会把相对路径写进本工具仓库。将 `YOUR_ASEPRITE_MCP_PATH` 替换为本仓库绝对路径：

支持 `mcpServers` 的客户端（JSON）：

```json
{
  "mcpServers": {
    "aseprite": {
      "command": "uv",
      "args": [
        "run", "--project", "YOUR_ASEPRITE_MCP_PATH",
        "--locked", "aseprite-mcp"
      ]
    }
  }
}
```

Codex（`~/.codex/config.toml`）：

```toml
[mcp_servers.aseprite]
command = "uv"
args = ["run", "--project", "YOUR_ASEPRITE_MCP_PATH", "--locked", "aseprite-mcp"]
```

- **全局命令方式（可选）**：如希望跨多项目省去仓库路径，可在仓库根目录执行 `uv tool install --editable .`，之后在客户端中直接配置 `"command": "aseprite-mcp"`（无需 `args`；该方式不经过 `--locked`）。
- **仓库根 `.mcp.json`**：仓库根目录自带的 [`.mcp.json`](.mcp.json) 仅面向直接打开本仓库的场景；在其他项目中使用本服务请按上方 `--project` 模板配置。
- 保存配置后重新连接 MCP。客户端找不到 `uv` 时，将 `command` 设为 `uv` 可执行文件的绝对路径。

### 3. 可选环境变量与 `.env`

自动发现未定位到 Aseprite，或需要显式指定工作目录与并发上限时，可通过两种方式配置：

1. 在客户端配置的 `env` 字段中设置（按项目隔离推荐）；
2. 复制 [sample.env](sample.env) 为仓库根目录的 `.env` 并修改对应项（适合本地统一配置与运行 native 测试）。

配置优先级：**进程 / 客户端 `env` > 仓库根 `.env` > `PATH` 查找 > 常见默认安装路径**。

- `ASEPRITE_PATH`：Aseprite 可执行文件路径。在 Windows 的 `.env` 中**不要用双引号包裹反斜杠路径**（双引号内的 `\a` 会被 `python-dotenv` 转义为控制字符），推荐使用正斜杠（如 `C:/Program Files/Aseprite/aseprite.exe`）或不加引号。
- `ASEPRITE_MCP_WORKSPACE`：相对素材与新建工程路径的基准目录（兼容旧拼写 `ASERITE_MCP_WORKSPACE`）。未设置时，读取与导出相对路径基于服务当前工作目录，新建工程需传绝对路径；通过仓库根 `.mcp.json` 或 `uv --directory` 启动时，服务工作目录是本仓库目录，真实素材项目应显式设置该变量（可直接写入客户端 `env` 或仓库根 `.env`）。
- `ASEPRITE_MAX_CONCURRENCY`：多文件并发时的最大 Aseprite 子进程数（默认 `4`）。

带自定义环境变量的客户端 JSON 示例：

```json
{
  "mcpServers": {
    "aseprite": {
      "command": "uv",
      "args": [
        "run", "--project", "YOUR_ASEPRITE_MCP_PATH",
        "--locked", "aseprite-mcp"
      ],
      "env": {
        "ASEPRITE_PATH": "C:/Program Files/Aseprite/aseprite.exe",
        "ASEPRITE_MCP_WORKSPACE": "C:/path/to/your/project"
      }
    }
  }
}
```

## 开发

项目结构、执行流程和测试入口见 [开发者文档](docs/README.md)。

## 致谢

本项目在 [diivi/aseprite-mcp](https://github.com/diivi/aseprite-mcp) 的基础上进一步开发，感谢上游仓库提供的结构与思路。
