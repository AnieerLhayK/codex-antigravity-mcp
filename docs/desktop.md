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
