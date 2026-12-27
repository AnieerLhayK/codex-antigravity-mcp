import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

# Env keys explicitly preserved for Windows + Codex CLI authentication.
_PRESERVED_ENV_KEYS = (
    "CODEX_HOME",
    "USERPROFILE",
    "HOME",
    "APPDATA",
    "LOCALAPPDATA",
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "COMSPEC",
    "TEMP",
    "TMP",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
)


def resolve_codex_binary(explicit_bin: str | None = None) -> str:
    """Resolve the Codex CLI executable path without invoking a shell."""
    candidate = explicit_bin or os.environ.get("CODEX_BIN")
    if candidate:
        return candidate
    found = shutil.which("codex")
    if not found:
        raise FileNotFoundError(
            "Codex CLI binary 'codex' not found in PATH; set CODEX_BIN or install @openai/codex."
        )
    if sys.platform == "win32" and Path(found).suffix.lower() != ".exe":
        vendor = (
            Path(found).parent
            / "node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor"
        )
        native = vendor / "x86_64-pc-windows-msvc/bin/codex.exe"
        if not native.is_file():
            raise FileNotFoundError("Configure CODEX_BIN to the native codex.exe")
        return str(native)
    return found


def build_codex_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Build subprocess environment preserving Codex auth and Windows essentials."""
    env: dict[str, str] = {}
    for key in _PRESERVED_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    # Keep color off and force UTF-8 I/O on Windows.
    env["NO_COLOR"] = "1"
    env["PYTHONUTF8"] = "1"
    if extra_env:
        env.update(extra_env)
    return env


def extract_session_id(event: dict[str, Any]) -> str | None:
    value = event.get("thread_id")
    if (
        event.get("type") == "thread.started"
        and isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value)
    ):
        return value
    return None


def extract_assistant_text(event: dict[str, Any]) -> str | None:
    """Extract assistant message text from a Codex JSONL event if present."""
    event_type = str(event.get("type", ""))
    if event_type in ("item.completed", "item.updated"):
        item = event.get("item")
        if isinstance(item, dict) and item.get("phase", "final_answer") == "final_answer":
            item_type = str(item.get("type", ""))
            if item_type in ("agent_message", "assistant_message", "message"):
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    return text
                content = item.get("content")
                if isinstance(content, list):
                    parts = [
                        part.get("text", "")
                        for part in content
                        if isinstance(part, dict) and isinstance(part.get("text"), str)
                    ]
                    joined = "\n".join(p for p in parts if p)
                    if joined.strip():
                        return joined
    if event_type in ("agent_message", "assistant_message", "final_message"):
        for key in ("text", "message", "content"):
            val = event.get(key)
            if isinstance(val, str) and val.strip():
                return val
    return None
