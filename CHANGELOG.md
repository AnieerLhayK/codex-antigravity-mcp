# Changelog

## 0.2.2

Verify tool annotations using the MCP wire names on Python SDK 1.x and 2.x.
The tests now check all four hints for each of six desktop tools, including
explicit false values. Runtime approval behavior is unchanged.

## 0.2.1

- Confirm each desktop send in the MCP client. Use `family-pair peer-install`
  to set up client approval by default and `peer-remove` to remove the service.
- Read top-level `GetConversation` responses when checking conversation state.
- Preserve UTF-8 text in approval requests and remove the unused tkinter dialog.

## 0.2.0

Added opt-in allowlisted Antigravity-to-Antigravity desktop messaging for
`--role antigravity` (`FAMILY_AGY_PEER=1` alongside `FAMILY_DESKTOP=1` and
`FAMILY_AGY_CONVERSATIONS`). Enforces strict conversation allowlists, blocks
self-sends, tags relays with `[from-agy id=... hop=1]` with a hard single-hop
forwarding guard, and verifies live `RUN_STATE_IDLE` before dispatch.

## 0.1.3

Support MCP Python SDK 1.x (1.12 or newer) and 2.x across the main server,
paired channels and desktop discovery. Return structured results from both
paired tools. Test installed wheels with both SDK majors on Windows and Linux.

## 0.1.2

Added Windows desktop pairing, code rotation and a read-only doctor command.
Documented authenticated inbox startup and private challenge verification.

## 0.1.1

Added a fixed-peer desktop server with separate pairing codes and queue-only delivery to live Codex threads.

## 0.1.0

Nine MCP tools, opt-in desktop delivery, scoped file replacement and an Antigravity receipt worker.
