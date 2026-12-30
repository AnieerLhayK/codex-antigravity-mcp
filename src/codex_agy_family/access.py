"""Desktop capabilities come only from the local launch environment."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Access:
    desktop: bool = False
    threads: frozenset[str] = frozenset()
    conversations: frozenset[str] = frozenset()
    agy_peer: bool = False
    confirm_mode: str = "off"

    @classmethod
    def from_env(cls):
        def ids(key):
            return frozenset(v.strip() for v in os.getenv(key, "").split(",") if v.strip())
        raw_mode = (os.getenv("FAMILY_CONFIRM") or "").strip().lower()
        confirm_mode = "client" if raw_mode == "client" else "off"
        return cls(
            os.getenv("FAMILY_DESKTOP") == "1",
            ids("FAMILY_CODEX_THREADS"),
            ids("FAMILY_AGY_CONVERSATIONS"),
            os.getenv("FAMILY_AGY_PEER") == "1",
            confirm_mode,
        )

    def uses_client_confirm(self) -> bool:
        return self.confirm_mode == "client"

    def require_desktop(self):
        if not self.desktop:
            raise PermissionError("Desktop access disabled by the local operator")

    def require_thread(self, thread, remote=None, cd=None):
        self.require_desktop()
        if remote is not None or cd is not None:
            raise PermissionError("Only explicitly granted local threads without overrides are allowed")
        if self.threads:
            if thread not in self.threads:
                raise PermissionError("Only explicitly granted local threads without overrides are allowed")
            return
        if self.uses_client_confirm():
            if not isinstance(thread, str) or not thread.strip():
                raise PermissionError("Thread ID is required")
            return
        raise PermissionError("Only explicitly granted local threads without overrides are allowed")

    def require_start_thread(self):
        self.require_desktop()
        if not self.uses_client_confirm():
            raise PermissionError("Starting a new Codex Desktop thread requires FAMILY_CONFIRM=client")

    def require_conversation(self, conversation):
        self.require_desktop()
        if self.conversations:
            if conversation not in self.conversations:
                raise PermissionError("Conversation not granted by the local operator")
            return
        if self.uses_client_confirm():
            if not isinstance(conversation, str) or not conversation.strip():
                raise PermissionError("Conversation ID is required")
            return
        raise PermissionError("Conversation not granted by the local operator")

    def require_agy_peer(self, conversation):
        if not self.agy_peer:
            raise PermissionError("Antigravity peer messaging disabled by the local operator")
        self.require_conversation(conversation)
