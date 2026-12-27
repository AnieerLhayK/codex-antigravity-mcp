# Connect desktop clients

1. Set FAMILY_DESKTOP=1 in the launch environment for discovery.
2. Set FAMILY_CODEX_THREADS and FAMILY_AGY_CONVERSATIONS to comma-separated
   exact IDs and restart the server. Choose disposable conversations first.
3. For Antigravity run codex-agy-inbox with the same grants and set
   ANTIGRAVITY_AGENTAPI_EXE to the executable supporting agentapi send-message.
   Use the same AGY_INBOX_DIR in both processes. The default is
   ~/.gemini/config/sidecars/codex-inbox/queue. For listing, configure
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
