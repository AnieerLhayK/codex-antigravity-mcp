# Codex AGY Family

[English](README.md) · [桌面端设置](docs/desktop.md) · [权限说明](SECURITY.md)

从 Antigravity 发起 Codex 代码审查，或从 Codex 请 Antigravity 提供另一种意见。
本地 stdio MCP 服务提供九个工具，支持命令行委托、桌面会话投递和回复查询。

## Windows 安装

分别安装并登录客户端。在审核过的仓库版本中使用 Python 3.12 或 3.13 执行

    py -3.12 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install .
    .\.venv\Scripts\codex-antigravity-mcp.exe --help

选择 [Codex 示例](examples/codex-config.toml) 或 [Antigravity 示例](examples/antigravity-config.json)，
把启动命令改为安装后的绝对路径，项目目录改为已有的测试项目。角色名表示调用方。
首次使用可要求对方只审查一段改动。默认关闭桌面访问，写入需要指定项目和 --write。
桌面消息按接收端权限执行，启用前请阅读权限说明。

本项目独立维护。CI 使用模拟客户端，Linux 仅验证可移植性。请勿提交真实对话或凭据。
