"""Desktop capabilities come only from the local launch environment."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Access:
    desktop: bool = False
    threads: frozenset[str] = frozenset()
    conversations: frozenset[str] = frozenset()

    @classmethod
    def from_env(cls):
        def ids(key):
            return frozenset(v.strip() for v in os.getenv(key, "").split(",") if v.strip())
        return cls(os.getenv("FAMILY_DESKTOP") == "1", ids("FAMILY_CODEX_THREADS"),
                   ids("FAMILY_AGY_CONVERSATIONS"))

    def require_desktop(self):
        if not self.desktop:
            raise PermissionError("Desktop access disabled by the local operator")

    def require_thread(self, thread, remote=None, cd=None):
        self.require_desktop()
        if thread not in self.threads or remote is not None or cd is not None:
            raise PermissionError("Only explicitly granted local threads without overrides are allowed")

    def require_conversation(self, conversation):
        self.require_desktop()
        if conversation not in self.conversations:
            raise PermissionError("Conversation not granted by the local operator")
