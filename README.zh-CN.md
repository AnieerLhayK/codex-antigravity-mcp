# Codex AGY Family

[English](README.md) · [桌面端设置](docs/desktop.md) · [权限说明](SECURITY.md)

从 Antigravity 发起 Codex 代码审查，或从 Codex 请 Antigravity 提供另一种意见。
本地 stdio MCP 服务提供十个工具，支持命令行委托、新建或投递桌面会话及回复查询
（`codex_gui_start_thread`、`codex_gui_queue_message`、`codex_gui_list_threads`、
`codex_gui_get_latest_reply`、`agy_gui_*`、`codex_cli_*`、`agy_cli_send`）。

## SDK 兼容性

0.2.2 支持 MCP Python SDK 1.12 及以上的 1.x 版本和 2.x，并为 `--role antigravity`
与桌面投递新增默认关闭的同端会话互发及客户端内置审批能力（推荐通过
`family-pair peer-install` 一次性安装独立服务 `family-confirm`，无需手填静态 UUID
白名单，由客户端对话框内置 MCP 权限卡片逐次确认 `agy_gui_send_message`、
`codex_gui_queue_message` 与 `codex_gui_start_thread`，支持 `peer-remove` 一键卸载；
如仍需静态白名单，可显式设置 `FAMILY_AGY_CONVERSATIONS` 作为 Antigravity 会话上限，
或设置 `FAMILY_CODEX_THREADS` 仅限制对已有 Codex 线程的投递与读取（不会禁用客户端确认模式下的
`codex_gui_start_thread` 新建线程）；Antigravity 同端互发内置禁止自发、单跳防环与目标仅限 `IDLE` 校验）。升级时请进入已审查的
发行版源码目录，使用客户端原有的虚拟环境。需要指定主版本时，选择下列一条命令。

    .\.venv\Scripts\python.exe -m pip install --upgrade . "mcp>=1.12,<2"
    .\.venv\Scripts\python.exe -m pip install --upgrade . "mcp>=2,<3"

若必须使用 MCP 1.12.0，请在同一条安装命令里指定 `"mcp==1.12.0"` 和
`"pydantic>=2.11,<2.12"`。该版本依赖较新 Pydantic 已移除的内部函数。

空闲时重新加载两端客户端并重启收件服务。已有配对可以保留，用 family-pair doctor 自检。

## Windows 双端配对

请在长期保留的目录解压 Release 源码，安装并登录两个桌面端及原生 Codex CLI。
在私密 PowerShell 窗口中进入该目录，使用 Python 3.12 或 3.13。
如未安装 py 启动器，请用对应版本的 python 替换 py -3.12。

    py -3.12 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install .
    .\.venv\Scripts\family-pair.exe pair

依次输入专用 Codex 线程和 Antigravity 会话的 UUID。每个发送方只拿自己的码。
在 Antigravity 启用 Family Pair，空闲时重新加载两个客户端。执行下方自检，
再按[桌面指南](docs/desktop.md)完成挑战验证。更换配对用 pair --rotate，
撤销时需移除两端的 family-pair 配置并停用收件服务。

    .\.venv\Scripts\family-pair.exe doctor

## 可选的命令行安装

分别安装并登录客户端。在审核过的仓库版本中使用 Python 3.12 或 3.13 执行

    py -3.12 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install .
    .\.venv\Scripts\codex-antigravity-mcp.exe --help

选择 [Codex 示例](examples/codex-config.toml) 或 [Antigravity 示例](examples/antigravity-config.json)，
把启动命令改为安装后的绝对路径，项目目录改为已有的测试项目。角色名表示调用方。
首次使用可要求对方只审查一段改动。默认关闭桌面访问，写入需要指定项目和 --write。
桌面消息按接收端权限执行，启用前请阅读权限说明。

本项目独立维护。CI 使用模拟客户端，Linux 仅验证可移植性。请勿提交真实对话或凭据。
