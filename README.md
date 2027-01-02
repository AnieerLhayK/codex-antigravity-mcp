# Codex AGY Family

[简体中文](README.zh-CN.md) · [Desktop setup](docs/desktop.md) · [Permissions](SECURITY.md)

Ask Codex for a code review from Antigravity or send a follow-up to an existing
Antigravity conversation from Codex. One local stdio MCP server connects both
CLIs and desktop clients.

| Caller | Destination | Tools |
| --- | --- | --- |
| Antigravity | Codex CLI | codex_cli_discuss_and_review, codex_cli_implement |
| Antigravity | Codex desktop | codex_gui_list_threads, codex_gui_queue_message, codex_gui_start_thread, codex_gui_get_latest_reply |
| Codex | Antigravity CLI | agy_cli_send |
| Codex | Antigravity desktop | agy_gui_list_conversations, agy_gui_send_message, agy_gui_get_receipt |
| Antigravity (opt-in `FAMILY_AGY_PEER=1`) | IDLE Antigravity desktop (allowlist or `FAMILY_CONFIRM=client`) | agy_gui_list_conversations, agy_gui_send_message, agy_gui_get_receipt |

## Client-confirmed setup (no static UUID allowlist)

To enable Antigravity-to-Antigravity and Codex-to-Antigravity desktop delivery
without hand-editing config files, run the one-time installer in a private
PowerShell window:

    .\.venv\Scripts\family-pair.exe peer-install

This installs a separate `family-confirm` entry alongside any existing
`family-pair` setup with `FAMILY_CONFIRM=client`. `agy_gui_send_message`,
`codex_gui_queue_message`, and `codex_gui_start_thread` advertise
`destructiveHint: true` so your MCP client displays its native in-chat approval
card before each send or new thread launch (keep these tools set to "Ask" in
your client settings). Remove it anytime with:

    .\.venv\Scripts\family-pair.exe peer-remove

## SDK compatibility

Version 0.2.2 supports MCP Python SDK 1.12 through 1.x and 2.x. To upgrade
from a reviewed release checkout, use the same virtual environment as your
clients. Choose one command if you need a specific SDK major.

    .\.venv\Scripts\python.exe -m pip install --upgrade . "mcp>=1.12,<2"
    .\.venv\Scripts\python.exe -m pip install --upgrade . "mcp>=2,<3"

For the original MCP 1.12.0 release, install with both `"mcp==1.12.0"` and
`"pydantic>=2.11,<2.12"` in the same command. That SDK imports a Pydantic
helper removed in later releases.

Reload both clients and restart the inbox when idle. Existing pairs keep
their configuration. Run family-pair doctor to check them.

## Pair two desktops on Windows

Use Python 3.12 or 3.13 in a permanent install directory. Install and sign
in to both desktop clients and the native Codex CLI. From a release checkout
run these commands in a private PowerShell window. Use python if py is absent.

    py -3.12 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install .
    .\.venv\Scripts\family-pair.exe pair

Enter one disposable Codex thread UUID and one Antigravity conversation UUID.
Give each sender only its own code. Enable Family Pair in Antigravity and
reload both clients when idle. Run the check below, then follow the
[challenge and revocation guide](docs/desktop.md).

    .\.venv\Scripts\family-pair.exe doctor

## Optional CLI setup

Use Python 3.12 or 3.13. Install and sign into each client separately.
From a reviewed checkout of this repository run

    py -3.12 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install .
    .\.venv\Scripts\codex-antigravity-mcp.exe --help

Copy the relevant section of [the Codex example](examples/codex-config.toml)
or [the Antigravity example](examples/antigravity-config.json). Set the command
to the full installed executable path and the project to an existing directory.
The role names the caller. Use role all for both directions. Set --codex-bin
or --agy-bin for native executables outside PATH.

Start with a review of a disposable project. Resume Codex with a session_id
from this server process or Antigravity with a conversation_id. Desktop
access is off. Read [permissions](SECURITY.md) before granting access.

To verify, install pytest in the same environment and run
python -I -m pytest -o pythonpath= -q tests. CI uses simulated clients.
Linux CI covers portability only. This independent project is generated from
upstream source. Send proposed changes to the maintainer for upstream review.
