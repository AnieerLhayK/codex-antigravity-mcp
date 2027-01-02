# Connect desktop clients

## Guided pairing on Windows

Use a private terminal without recording. Back up both client configs and keep
the installation directory. Run family-pair pair from the installed Scripts
directory. Copy the ID of each dedicated chat from its local session link
or session details. Paste just the lowercase UUID, Codex first. For nonstandard
installs pass --codex-bin and --agentapi with full paths to codex.exe and the
Antigravity language_server.exe supporting agentapi send-message.

The wizard adds family-pair to CODEX_HOME/config.toml (default ~/.codex)
and ~/.gemini/config/mcp_config.json and installs a separate worker at
~/.gemini/config/sidecars/family-pair/sidecar.json. It records absolute
paths and hashes. It displays each fresh code once. Do not share the terminal,
redirect its output to a log or send either code to the other chat.

Enable Family Pair under Antigravity Sidecars. Allow the host to supply its
authenticated environment. Reload both MCP registries when idle. Run
family-pair doctor in the same environment. Exit 0 checks configuration,
executables, fresh stdio discovery and a healthy authenticated inbox.
It cannot prove the clients reloaded or a model read a message.
If discovery fails, verify the installation path and Python environment.
If the inbox fails, check sidecar enablement, native executable and login.
Never copy authentication tokens into client configs.

Give each sender its own code privately. Ask Codex to use only family-pair
to send a random challenge and request a single ACK with that challenge
via the recipient's family-pair tool. Verify the identical ACK in Codex.
A queued response alone is insufficient. Stop after one exchange.

Use family-pair pair --rotate to replace this pair and issue two new codes.
Stop the worker before rotating and reload both clients afterward. For removal,
disable Family Pair, remove its sidecar registration and both family-pair
server entries including their env sections, then reload both clients.
Protect local queue files, logs and chat histories as sensitive data.

## Client-confirmed messaging (no UUID allowlists)

To avoid editing `mcp_config.json` or `config.toml` with conversation UUIDs,
install the separate `family-confirm` service once:

    .\.venv\Scripts\family-pair.exe peer-install

Enable **Family Confirm** under Antigravity Sidecars and reload both clients.
`agy_gui_send_message`, `codex_gui_queue_message`, and `codex_gui_start_thread`
advertise `destructiveHint: true` and `readOnlyHint: false` so Antigravity /
Codex renders its native in-chat tool approval card before each send or new
Codex thread launch (keep these tools set to "Ask" in your client settings).
Read-only listing and reply/receipt tools advertise `readOnlyHint: true`.
When `FAMILY_CONFIRM=client` is enabled without a static `FAMILY_CODEX_THREADS`
allowlist, `codex_gui_queue_message` and `codex_gui_get_latest_reply` accept
local thread IDs without `remote`/`cd` overrides; setting `FAMILY_CODEX_THREADS`
restricts existing-thread access only and does not disable `codex_gui_start_thread`
in client-confirmation mode, where `codex_gui_start_thread` can create a new
persisted Codex thread via `codex app-server --stdio` and send the initial
`[from-agy]` turn.
Self-send blocking requires a known source conversation ID. Set
`ANTIGRAVITY_CONVERSATION_ID` to the current conversation ID if the client
does not supply it. Single-hop `[from-agy id=... hop=1]` loop blocking, live
`RUN_STATE_IDLE` checks, and session-scoped receipt ownership are enforced
automatically. Remove it cleanly anytime with `family-pair peer-remove` (leaves
`family-pair` and other MCP entries untouched).

## Manual desktop access

1. Set FAMILY_DESKTOP=1 in the launch environment for discovery.
2. Set FAMILY_CODEX_THREADS and FAMILY_AGY_CONVERSATIONS to comma-separated
   exact IDs and restart the server. Choose disposable conversations first.
   To allow an Antigravity desktop conversation (`--role antigravity`) to send
   single-hop `[from-agy]` messages to other allowlisted IDLE Antigravity
   conversations, also set `FAMILY_AGY_PEER=1` in both the Antigravity MCP
   server and the `codex-agy-inbox` worker environment. Self-sends are blocked
   when the source conversation ID is known. Forwarding
   existing `[from-agy]`/`[from-codex]` tags, and sending to non-IDLE targets
   are blocked automatically.
3. For Antigravity run codex-agy-inbox with the same grants and set
   ANTIGRAVITY_AGENTAPI_EXE to the executable supporting agentapi send-message.
   Use the same AGY_INBOX_DIR in both processes. The default is
   ~/.gemini/config/sidecars/codex-inbox/queue. For both sending and listing, configure
   ANTIGRAVITY_LS_ADDRESS and ANTIGRAVITY_CSRF_TOKEN locally. Never commit them.
4. Send a test. Poll agy_gui_get_receipt using msg_id or use wait_for_reply.
   Delivery alone does not establish a reply. For Codex queue a message and
   read the reply after the previous ordinal.

Codex requires a native CLI with queue and app-server daemon plus compatible
local state and rollout files. Antigravity needs local transcripts. After an
incompatible update disable desktop access and check CLI help, queue permissions
and sidecar health. Avoid replaying ambiguous deliveries.

## Pair two live test chats

For a dedicated channel launch python -m codex_agy_family.paired over stdio
in each client. Configure these values locally for each server process.

- PAIR_ROLE is codex or antigravity, naming the calling client.
- PAIR_PEER is the canonical lowercase UUID of the other test conversation.
- PAIR_DIGEST is the lowercase SHA-256 hex digest of a different high-entropy
  pairing code for each direction. Use at least 128 random bits per code.

Give each test chat its own code privately. Pass it as pair_code alongside
message. The destination is fixed. A code authenticates its holder, not the
identity of the calling thread. Anyone with access to that chat history or
tool arguments may obtain the code. Rotate it by replacing its digest and
restarting that server. Keep all values out of source control.

Antigravity delivery requires the inbox worker and its conversation grant
described above. Codex must already be open. A queued message does not prove
consumption. Confirm a fresh challenge in the receiving chat before retrying.
