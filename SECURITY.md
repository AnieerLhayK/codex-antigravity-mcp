# Local trust boundaries

Use a trusted local MCP client and working directory. Both clients may send
prompts and code to their model providers.

Codex runs read-only with approvals disabled. To permit replacements pass
--project and --write together. The caller can select existing regular files
in that project. Use a trusted checkout without concurrent writers. The bridge
checks paths, links and original bytes before applying proposals. Each file
is replaced separately. Review the diff and run checks yourself. The record_id
is a label, never a credential. Antigravity CLI uses plan mode and terminal
sandboxing. This depends on the client enforcing its flags.

Desktop discovery exposes metadata. Named grants allow sending messages and
reading replies. Receiving agents can use their own privileges. Avoid automatic
forwarding. Protect queue and log directories from other users. Remove grants
and restart both processes to revoke standard desktop access.

The guided installer writes persistent entries named family-pair. Use a private
terminal and trusted local config directories. Never paste codes into issues.
The optional [paired server](docs/desktop.md) has independent authorization.
Its code grants access to the fixed recipient to anyone who knows the code.
Removing standard desktop grants alone does not revoke the paired channel.
Disable the paired server or remove its configuration and restart it on both
clients. Report issues privately without transcripts or pairing material.

The optional `family-confirm` mode (`family-pair peer-install`,
`FAMILY_CONFIRM=client`) replaces manual static UUID allowlists by relying on
your MCP client's native in-chat tool approval card (`agy_gui_send_message`
declares `readOnlyHint=false, destructiveHint=true`). Keep the send tool set to
"Ask" in your client settings; any explicit `FAMILY_AGY_CONVERSATIONS` list
still acts as an upper bound. Remove it anytime with `family-pair peer-remove`.
