# Changelog

本项目的所有重要变更都将记录在此文件中。
格式基于 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [0.1.0] - 2027-01-02

### Windows 快速安装 / 更新（无需 Git 与 Python）

在 PowerShell 中运行以下命令即可安装或覆盖更新至本版本：

```powershell
irm https://github.com/meteoritel/aseprite-mcp/releases/download/v0.1.0/install-windows.ps1 | iex
```

安装完成后，在 MCP 客户端配置中只需写入：

```json
{
  "mcpServers": {
    "aseprite": {
      "command": "aseprite-mcp"
    }
  }
}
```

如本机 Aseprite 安装在自定义目录，请在客户端配置的 `env` 中设置 `ASEPRITE_PATH`。

### 独立配套 Skill 包

- 下载本 Release 中的 `aseprite-mcp-use-skill.zip`，解压后将顶层 `aseprite-mcp-use/` 目录放入支持 Skill 的客户端目录即可。

### 资产清单

- `aseprite_mcp-0.1.0-py3-none-any.whl`：Aseprite MCP 发行包（wheel）
- `aseprite-mcp-use-skill.zip`：独立配套工作流 Skill 压缩包
- `install-windows.ps1`：Windows 一键安装与更新脚本（支持 `-WheelPath` 离线安装）
- `SHA256SUMS.txt`：资产 SHA-256 校验值

[Unreleased]: https://github.com/meteoritel/aseprite-mcp/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/meteoritel/aseprite-mcp/releases/tag/v0.1.0
