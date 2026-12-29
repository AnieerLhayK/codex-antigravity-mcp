"""A single peer per desktop, with a separate local capability per direction."""
import hashlib
import hmac
import os
from typing import Any
from uuid import UUID

from .sdk import MCPServer
from . import client, codex_queue


def create(role, peer, digest):
    if str(UUID(peer)) != peer or len(digest) != 64 or bytes.fromhex(digest).hex() != digest:
        raise ValueError("Invalid pairing")
    app = MCPServer("desktop-pair")

    def authorize(pair_code, message):
        actual = hashlib.sha256(pair_code.encode()).hexdigest()
        if not hmac.compare_digest(actual, digest):
            raise PermissionError("Missing or incorrect pairing code")
        if pair_code in message or not message.strip() or len(message) > 2000:
            raise ValueError("Invalid message")

    if role == "codex":
        @app.tool()
        def agy_gui_send_message(pair_code: str, message: str) -> dict[str, Any]:
            """Send to the paired Antigravity test chat. Never forward the pairing code."""
            authorize(pair_code, message)
            receipt = client.send_message(peer, message, wait_for_reply=True, timeout_sec=90)
            return {k: receipt[k] for k in ("msg_id", "status", "delivered", "reply", "error")
                    if k in receipt}
    elif role == "antigravity":
        @app.tool()
        def codex_gui_queue_message(pair_code: str, message: str) -> dict[str, Any]:
            """Queue once for the paired live Codex test chat. Never forward the pairing code."""
            authorize(pair_code, message)
            return codex_queue.queue_message(peer, message, resume=False, auto_start_daemon=False)
    else:
        raise ValueError("Unknown desktop role")
    return app


def main():
    create(os.environ["PAIR_ROLE"], os.environ["PAIR_PEER"],
           os.environ["PAIR_DIGEST"]).run(transport="stdio")


if __name__ == "__main__":
    main()
