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

需要 Python 3.13+、uv 和本机安装的 Aseprite。在项目根目录安装依赖。 [uv](https://docs.astral.sh/uv/)

```sh
uv sync --locked
```

项目从源码目录运行，服务会加载包内的 [instructions.md](aseprite_mcp/instructions.md) 作为 MCP `instructions`；如需在客户端中独立安装配套工作流指南，可安装或链接 [skills/aseprite-mcp-use](skills/aseprite-mcp-use/SKILL.md)。

在支持 `mcpServers` 的客户端中添加以下配置，将占位路径替换为本机绝对路径。

```json
{
  "mcpServers": {
    "aseprite": {
      "type": "stdio",
      "command": "uv",
      "args": [
        "--directory", "YOUR_ASEPRITE_MCP_PATH",
        "run", "--locked", "-m", "aseprite_mcp"
      ],
      "env": {
        "ASEPRITE_PATH": "YOUR_ASEPRITE_PATH",
        "ASEPRITE_MCP_WORKSPACE": "YOUR_WORKSPACE_PATH"
      }
    }
  }
}
```

`ASEPRITE_PATH` 指向 Aseprite 可执行文件，已加入 PATH 时可省略。`ASEPRITE_MCP_WORKSPACE` 指定相对素材与新建工程路径的基准（兼容旧拼写 `ASERITE_MCP_WORKSPACE`）。可选 `ASEPRITE_MAX_CONCURRENCY` 控制多文件并发时的最大 Aseprite 子进程数（默认 4）。

Codex 在 `~/.codex/config.toml` 中使用对应的 TOML 配置。

```toml
[mcp_servers.aseprite]
command = "uv"
args = ["--directory", "YOUR_ASEPRITE_MCP_PATH", "run", "--locked", "-m", "aseprite_mcp"]

[mcp_servers.aseprite.env]
ASEPRITE_PATH = "YOUR_ASEPRITE_PATH"
ASEPRITE_MCP_WORKSPACE = "YOUR_WORKSPACE_PATH"
```

保存配置后重新连接 MCP。客户端找不到 `uv` 时，将 `command` 设为 uv 可执行文件的绝对路径。

## 开发

项目结构、执行流程和测试入口见 [开发者文档](docs/README.md)。
