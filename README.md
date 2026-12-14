# Aseprite MCP

通过 MCP 让 AI 助手调用本机 [Aseprite](https://www.aseprite.org/)，创建、编辑和导出像素画、动画及游戏纹理。作品保存在 `.aseprite`／`.ase` 原生工程中，可继续用 Aseprite 编辑。

## 可以做什么

- **绘制与编辑**：绘制像素、图形和字符网格，一步建布并同步色板，从复合网格创建可编辑的分层工程，跨工程复用图层，管理调色板与特效，导入图片。
- **制作动画**：编辑帧和图层内容，设置帧时长、播放区间与缓动补间。
- **读取与审阅**：回读像素，支持多背景模拟（深暗 HUD / 物品槽 / 棋盘格）与坐标网格、`review_contact_sheet` 多文件/多帧/参考图横向拼图对比、外部 `.png` 零冷启动只读检查，以及帧间差异与颜色统计。
- **导出交付**：输出 PNG、GIF、精灵表及 Minecraft Java Edition 纹理。图层组和命名切片可批量导出 GIF，支持独立的最近邻放大动画预览。Minecraft 动画和静态切片纹理含 `.png.mcmeta`。纯 PNG 导出支持 `png_encoding`（`default` / `auto` / `indexed`）在发布前无损重编码为索引 PNG。 [动画导出](skills/aseprite-mcp-use/references/animation-and-spritesheets.md#4-exporting-animations--spritesheets)
- **文字与瓦片**：绘制文字，编辑 tilemap 和 slice。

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
