"""Antigravity -> Codex shared thread / Desktop GUI transport via `codex queue` and read-only session inspection."""

from __future__ import annotations

import json
import math
import os
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .native import build_codex_env, resolve_codex_binary

MAX_MESSAGE_CHARS = 12_000
MAX_THREAD_CHARS = 128
MAX_TITLE_CHARS = 160
WINDOWS_CMDLINE_UTF16_LIMIT = 32_767
QUEUED_OUTPUT_RE = re.compile(r"Queued message\s+(\S+)\s+for thread\s+(\S+?)\.?(?:\s|$)")
STATE_DB_RE = re.compile(r"^state_(\d+)\.sqlite$")


def _validate_windows_cmdline_length(cmd: list[str]) -> None:
    cmdline = subprocess.list2cmdline(cmd)
    utf16_units = (len(cmdline.encode("utf-16-le")) // 2) + 1
    if utf16_units > WINDOWS_CMDLINE_UTF16_LIMIT:
        raise ValueError(
            f"Windows command line exceeds {WINDOWS_CMDLINE_UTF16_LIMIT} UTF-16 code units ({utf16_units})"
        )


def _validate_thread(thread: Any) -> str:
    if not isinstance(thread, str):
        raise ValueError("thread must be a string")
    if "\x00" in thread or "\r" in thread or "\n" in thread:
        raise ValueError("thread must not contain NUL or newline characters")
    stripped = thread.strip()
    if not stripped:
        raise ValueError("thread must not be empty")
    if stripped.startswith("-"):
        raise ValueError("thread must not start with '-'")
    if len(stripped) > MAX_THREAD_CHARS:
        raise ValueError(f"thread exceeds {MAX_THREAD_CHARS} chars")
    return stripped


def _format_agy_message(message: Any) -> str:
    if not isinstance(message, str):
        raise ValueError("message must be a string")
    if "\x00" in message:
        raise ValueError("message must not contain NUL bytes")
    stripped = message.strip()
    if not stripped:
        raise ValueError("message must not be empty")
    if len(stripped) > MAX_MESSAGE_CHARS:
        raise ValueError(f"message exceeds {MAX_MESSAGE_CHARS} chars")
    if stripped.startswith("[from-agy]"):
        return stripped
    return f"[from-agy] {stripped}"


def _strip_win_extended_prefix(path_str: str) -> str:
    if path_str.startswith("\\\\?\\"):
        return path_str[4:]
    return path_str


def resolve_codex_home(codex_home: str | Path | None = None) -> Path:
    if codex_home is not None:
        return Path(codex_home)
    env_home = os.environ.get("CODEX_HOME", "").strip()
    if env_home:
        return Path(env_home)
    return Path.home() / ".codex"


def _find_latest_state_db(codex_home: Path) -> Path:
    if not codex_home.is_dir():
        raise FileNotFoundError(f"CODEX_HOME directory not found: {codex_home}")
    canonical_home = codex_home.resolve()
    best_num = -1
    best_path: Path | None = None
    for entry in canonical_home.iterdir():
        if entry.is_symlink() or not entry.is_file():
            continue
        match = STATE_DB_RE.fullmatch(entry.name)
        if match:
            resolved = entry.resolve()
            if resolved.parent != canonical_home:
                continue
            num = int(match.group(1))
            if num > best_num:
                best_num = num
                best_path = resolved
    if best_path is None:
        raise FileNotFoundError(f"No state_*.sqlite database found in {canonical_home}")
    return best_path


def _open_readonly_sqlite(db_path: Path, codex_home: Path) -> sqlite3.Connection:
    canonical_home = codex_home.resolve()
    resolved = db_path.resolve()
    if db_path.is_symlink() or resolved.parent != canonical_home:
        raise ValueError(f"SQLite DB path escapes CODEX_HOME: {db_path}")
    uri = f"{resolved.as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=5.0)


def _epoch_to_iso(value: Any) -> str | None:
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    # Handle both seconds and milliseconds gracefully.
    sec = float(value) / 1000.0 if value > 10_000_000_000 else float(value)
    try:
        return datetime.fromtimestamp(sec, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except (OSError, OverflowError, ValueError):
        return None


def resolve_native_codex_binary(codex_bin: str | None = None) -> str:
    """Resolve and validate that the Codex executable exists and is a native .exe on Windows."""
    exe = resolve_codex_binary(codex_bin)
    exe_path = Path(exe)
    if not exe_path.is_file():
        raise FileNotFoundError(f"Codex executable not found: {exe!r}")
    if sys.platform == "win32" and exe_path.suffix.lower() != ".exe":
        raise ValueError(f"Windows requires a native .exe codex binary, got: {exe!r}")
    return str(exe_path)


def ensure_daemon_running(
    *,
    codex_bin: str | None = None,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    """Check whether the local Codex app-server daemon is running and start it if needed."""
    try:
        exe = resolve_native_codex_binary(codex_bin)
    except FileNotFoundError as exc:
        return {"running": False, "started": False, "error": str(exc)}
    except ValueError as exc:
        return {"running": False, "started": False, "error": str(exc)}

    env = build_codex_env()
    clamped = max(5.0, min(float(timeout_sec), 60.0))
    probe_timeout = min(clamped, 10.0)
    phase = "version_probe"
    active_timeout = probe_timeout

    try:
        check_proc = subprocess.run(
            [exe, "app-server", "daemon", "version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=probe_timeout,
            check=False,
        )
        if check_proc.returncode == 0:
            return {"running": True, "started": False, "stdout": check_proc.stdout.strip()}

        phase = "daemon_start"
        active_timeout = clamped
        start_proc = subprocess.run(
            [exe, "app-server", "daemon", "start"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=clamped,
            check=False,
        )
        if start_proc.returncode == 0:
            return {"running": True, "started": True, "stdout": start_proc.stdout.strip()}
        return {
            "running": False,
            "started": False,
            "exit_code": start_proc.returncode,
            "stderr": start_proc.stderr.strip(),
            "stdout": start_proc.stdout.strip(),
        }
    except subprocess.TimeoutExpired:
        return {
            "running": False,
            "started": False,
            "error": f"daemon {phase} timed out after {active_timeout:.1f}s",
        }
    except OSError as exc:
        return {"running": False, "started": False, "error": str(exc)}


def list_threads(
    *,
    limit: int = 20,
    include_subagents: bool = False,
    cwd_filter: str | None = None,
    codex_home: str | Path | None = None,
) -> dict[str, Any]:
    """List recent non-archived Codex threads from local state_*.sqlite (strictly read-only)."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return {"status": "validation_error", "error": "limit must be a positive integer"}
    if not isinstance(include_subagents, bool):
        return {"status": "validation_error", "error": "include_subagents must be a boolean"}
    if cwd_filter is not None and (not isinstance(cwd_filter, str) or "\x00" in cwd_filter):
        return {"status": "validation_error", "error": "cwd_filter must be a string without NUL bytes"}

    clamped_limit = min(limit, 100)
    home = resolve_codex_home(codex_home)
    try:
        db_path = _find_latest_state_db(home)
    except FileNotFoundError as exc:
        return {"status": "not_found", "error": str(exc), "threads": []}

    cwd_needle = cwd_filter.strip().lower() if cwd_filter else None
    fetch_limit = clamped_limit * 5 if (not include_subagents or cwd_needle) else clamped_limit

    try:
        con = _open_readonly_sqlite(db_path, home)
        try:
            cols = {row[1] for row in con.execute("PRAGMA table_info(threads)")}
            has_name = "name" in cols
            has_pinned = "is_pinned" in cols
            has_model = "model" in cols
            select_cols = [
                "id",
                "name" if has_name else "NULL AS name",
                "title",
                "cwd",
                "updated_at",
                "source",
                "is_pinned" if has_pinned else "0 AS is_pinned",
                "model" if has_model else "NULL AS model",
            ]
            sql = (
                f"SELECT {', '.join(select_cols)} FROM threads "
                "WHERE archived = 0 ORDER BY updated_at DESC LIMIT ?"
            )
            rows = con.execute(sql, (fetch_limit,)).fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        return {"status": "read_error", "error": str(exc), "threads": []}

    threads: list[dict[str, Any]] = []
    for row in rows:
        tid, name, title, cwd, updated_at, source, is_pinned, model = row
        source_str = str(source or "")
        is_subagent = source_str.lstrip().startswith('{"subagent":')
        if is_subagent and not include_subagents:
            continue
        clean_cwd = _strip_win_extended_prefix(str(cwd or ""))
        if cwd_needle and cwd_needle not in clean_cwd.lower():
            continue
        raw_title = (str(name).strip() if name else "") or str(title or "").strip()
        one_line_title = " ".join(raw_title.splitlines()).strip()
        if len(one_line_title) > MAX_TITLE_CHARS:
            one_line_title = one_line_title[:MAX_TITLE_CHARS] + "..."
        threads.append(
            {
                "id": str(tid),
                "name": str(name) if name else None,
                "title": one_line_title,
                "cwd": clean_cwd,
                "updated_at": _epoch_to_iso(updated_at),
                "source": "subagent" if is_subagent else source_str,
                "pinned": bool(is_pinned),
                "model": str(model) if model else None,
            }
        )
        if len(threads) >= clamped_limit:
            break

    return {
        "status": "ok",
        "db_path": str(db_path),
        "count": len(threads),
        "threads": threads,
    }


def _extract_assistant_text(payload: dict[str, Any]) -> str:
    content = payload.get("content")
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type in ("output_text", "text"):
            text = item.get("text")
            if isinstance(text, str) and text:
                parts.append(text)
    return "\n".join(parts).strip()


def get_latest_reply(
    thread: str,
    *,
    after_ordinal: int | None = None,
    codex_home: str | Path | None = None,
) -> dict[str, Any]:
    """Read the latest assistant reply for a Codex thread from its rollout JSONL (read-only)."""
    try:
        clean_thread = _validate_thread(thread)
        if after_ordinal is not None and (isinstance(after_ordinal, bool) or not isinstance(after_ordinal, int)):
            raise ValueError("after_ordinal must be an integer")
    except ValueError as exc:
        return {"status": "validation_error", "error": str(exc)}

    home = resolve_codex_home(codex_home)
    try:
        db_path = _find_latest_state_db(home)
    except FileNotFoundError as exc:
        return {"status": "not_found", "thread": clean_thread, "error": str(exc)}

    try:
        con = _open_readonly_sqlite(db_path, home)
        try:
            row = con.execute(
                "SELECT id, rollout_path, updated_at FROM threads WHERE id = ? LIMIT 1",
                (clean_thread,),
            ).fetchone()
        finally:
            con.close()
    except sqlite3.Error as exc:
        return {"status": "read_error", "thread": clean_thread, "error": str(exc)}

    if row is None:
        return {"status": "not_found", "thread": clean_thread, "error": f"Thread not found: {clean_thread}"}

    resolved_id, raw_rollout, updated_at = row
    rollout_str = _strip_win_extended_prefix(str(raw_rollout or ""))
    if not rollout_str:
        return {"status": "not_found", "thread": str(resolved_id), "error": "Thread has no rollout_path"}

    raw_candidate = Path(rollout_str)
    if raw_candidate.is_symlink():
        return {
            "status": "validation_error",
            "thread": str(resolved_id),
            "error": "Symlinked rollout file is not allowed",
        }
    rollout_path = raw_candidate.resolve()
    home_resolved = home.resolve()
    try:
        rollout_path.relative_to(home_resolved)
    except ValueError:
        return {
            "status": "validation_error",
            "thread": str(resolved_id),
            "error": "Rollout path escapes CODEX_HOME directory",
        }

    if not rollout_path.is_file():
        return {
            "status": "not_found",
            "thread": str(resolved_id),
            "error": f"Rollout file not found: {rollout_path}",
        }

    latest_reply: dict[str, Any] | None = None
    last_task_complete_ordinal = -1
    max_ordinal = -1

    try:
        expected_stat = os.lstat(rollout_path)
        with rollout_path.open("r", encoding="utf-8-sig", errors="replace") as fh:
            opened_stat = os.fstat(fh.fileno())
            if (opened_stat.st_ino, opened_stat.st_dev) != (expected_stat.st_ino, expected_stat.st_dev):
                return {
                    "status": "validation_error",
                    "thread": str(resolved_id),
                    "error": "Rollout file changed identity between validation and open",
                }
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                ordinal = entry.get("ordinal")
                ord_int = ordinal if isinstance(ordinal, int) else -1
                if ord_int > max_ordinal:
                    max_ordinal = ord_int

                entry_type = entry.get("type")
                payload = entry.get("payload")
                if not isinstance(payload, dict):
                    continue

                if entry_type == "event_msg" and payload.get("type") == "task_complete":
                    if ord_int > last_task_complete_ordinal:
                        last_task_complete_ordinal = ord_int
                    continue

                if entry_type == "response_item" and payload.get("type") == "message" and payload.get("role") == "assistant":
                    if after_ordinal is not None and ord_int <= after_ordinal:
                        continue
                    text = _extract_assistant_text(payload)
                    if text:
                        latest_reply = {
                            "ordinal": ord_int,
                            "timestamp": entry.get("timestamp"),
                            "message_id": payload.get("id"),
                            "status": payload.get("status"),
                            "content": text,
                        }
    except OSError as exc:
        return {"status": "read_error", "thread": str(resolved_id), "error": str(exc)}

    if latest_reply is None:
        return {
            "status": "no_reply",
            "thread": str(resolved_id),
            "max_ordinal": max_ordinal,
            "updated_at": _epoch_to_iso(updated_at),
            "reply": None,
        }

    latest_reply["task_completed"] = last_task_complete_ordinal >= latest_reply["ordinal"]
    return {
        "status": "ok",
        "thread": str(resolved_id),
        "max_ordinal": max_ordinal,
        "updated_at": _epoch_to_iso(updated_at),
        "reply": latest_reply,
    }


def queue_message(
    thread: str,
    message: str,
    *,
    resume: bool = True,
    auto_start_daemon: bool = True,
    remote: str | None = None,
    cd: str | None = None,
    timeout_sec: float = 30.0,
    codex_bin: str | None = None,
) -> dict[str, Any]:
    """Queue a message into an existing Codex session/thread via `codex queue`."""
    try:
        clean_thread = _validate_thread(thread)
        formatted_msg = _format_agy_message(message)
        if not isinstance(resume, bool):
            raise ValueError("resume must be a boolean")
        if not isinstance(auto_start_daemon, bool):
            raise ValueError("auto_start_daemon must be a boolean")
        if remote is not None:
            if not isinstance(remote, str) or "\x00" in remote or remote.strip().startswith("-"):
                raise ValueError("remote must be a valid endpoint string")
            remote = remote.strip() or None
        if cd is not None:
            if not isinstance(cd, str) or "\x00" in cd or cd.strip().startswith("-"):
                raise ValueError("cd must be a valid directory string")
            cd = cd.strip() or None
        if isinstance(timeout_sec, bool) or not isinstance(timeout_sec, (int, float)) or not math.isfinite(timeout_sec):
            raise ValueError("timeout_sec must be a finite number")
        clamped_timeout = max(5.0, min(float(timeout_sec), 120.0))
    except ValueError as exc:
        return {"status": "validation_error", "error": str(exc)}

    try:
        exe = resolve_native_codex_binary(codex_bin)
    except FileNotFoundError as exc:
        return {"status": "binary_not_found", "error": str(exc)}
    except ValueError as exc:
        return {"status": "validation_error", "error": str(exc)}

    cmd = [exe, "queue", f"--thread={clean_thread}", f"--message={formatted_msg}"]
    if resume:
        cmd.append("--resume")
    if remote:
        cmd.append(f"--remote={remote}")
    elif cd:
        cmd.append(f"--cd={cd}")

    try:
        _validate_windows_cmdline_length(cmd)
    except ValueError as exc:
        return {"status": "validation_error", "error": str(exc)}

    daemon_info: dict[str, Any] | None = None
    if resume and auto_start_daemon and remote is None:
        daemon_info = ensure_daemon_running(codex_bin=exe, timeout_sec=min(clamped_timeout, 15.0))

    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=build_codex_env(),
            timeout=clamped_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "status": "timeout",
            "thread": clean_thread,
            "daemon": daemon_info,
            "error": f"codex queue timed out after {clamped_timeout:.1f}s",
        }
    except OSError as exc:
        return {"status": "failed", "thread": clean_thread, "daemon": daemon_info, "error": str(exc)}

    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()
    if proc.returncode != 0:
        return {
            "status": "failed",
            "thread": clean_thread,
            "exit_code": proc.returncode,
            "daemon": daemon_info,
            "stdout": stdout,
            "stderr": stderr,
        }

    queued_message_id: str | None = None
    resolved_thread = clean_thread
    match = QUEUED_OUTPUT_RE.search(stdout)
    if match:
        queued_message_id = match.group(1)
        resolved_thread = match.group(2)

    return {
        "status": "queued",
        "thread": resolved_thread,
        "queued_message_id": queued_message_id,
        "resume": resume,
        "daemon": daemon_info,
        "stdout": stdout,
        "stderr": stderr,
    }


def _close_proc(proc: subprocess.Popen[Any], reader_thread: threading.Thread) -> None:
    if proc.stdin is not None:
        try:
            proc.stdin.close()
        except OSError:
            pass
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3.0)
    reader_thread.join(timeout=1.0)


def _rpc_start_thread_stdio(
    exe: str,
    *,
    formatted_msg: str,
    cwd: str | None,
    model: str | None,
    wait_for_reply: bool,
    timeout_sec: float,
) -> dict[str, Any]:
    """Create a persisted Codex thread and start its first turn via `codex app-server --stdio`."""
    proc = subprocess.Popen(
        [exe, "app-server", "--stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=build_codex_env(),
    )
    lines: queue.Queue[str | None] = queue.Queue()

    def _reader() -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                lines.put(line)
        finally:
            lines.put(None)

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()
    deadline = time.monotonic() + timeout_sec
    hand_off_to_bg = False

    def _send(payload: dict[str, Any]) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def _next_msg(label: str) -> dict[str, Any]:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"codex app-server --stdio timed out waiting for {label}")
            try:
                raw = lines.get(timeout=min(remaining, 1.0))
            except queue.Empty:
                continue
            if raw is None:
                err_text = proc.stderr.read().strip() if proc.stderr is not None else ""
                raise RuntimeError(
                    f"codex app-server --stdio closed before {label}"
                    + (f": {err_text}" if err_text else "")
                )
            text = raw.strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict):
                return msg

    def _recv_id(expected_id: int) -> dict[str, Any]:
        while True:
            msg = _next_msg(f"rpc id={expected_id}")
            if msg.get("id") == expected_id:
                if "error" in msg and msg["error"] is not None:
                    raise RuntimeError(f"JSON-RPC error on id={expected_id}: {msg['error']}")
                return msg

    try:
        _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "codex-agy-family", "version": "0.2.2"}},
            }
        )
        _recv_id(1)
        _send({"jsonrpc": "2.0", "method": "initialized"})

        thread_params: dict[str, Any] = {"ephemeral": False}
        if cwd is not None:
            thread_params["cwd"] = cwd
        if model is not None:
            thread_params["model"] = model
        _send({"jsonrpc": "2.0", "id": 2, "method": "thread/start", "params": thread_params})
        thread_resp = _recv_id(2)
        thread_result = thread_resp.get("result") if isinstance(thread_resp.get("result"), dict) else {}
        thread_obj = thread_result.get("thread") if isinstance(thread_result.get("thread"), dict) else {}
        thread_id = str(thread_obj.get("id") or "").strip()
        if not thread_id:
            raise RuntimeError("codex app-server thread/start did not return a thread id")

        _send(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "turn/start",
                "params": {
                    "threadId": thread_id,
                    "input": [{"type": "text", "text": formatted_msg}],
                },
            }
        )
        turn_resp = _recv_id(3)
        turn_result = turn_resp.get("result") if isinstance(turn_resp.get("result"), dict) else {}
        turn_obj = turn_result.get("turn") if isinstance(turn_result.get("turn"), dict) else {}
        turn_id = str(turn_obj.get("id") or "").strip() or None

        if wait_for_reply:
            reply_text: str | None = None
            while True:
                msg = _next_msg("turn/completed")
                method = msg.get("method")
                params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                if method == "item/completed":
                    item = params.get("item") if isinstance(params.get("item"), dict) else {}
                    if item.get("type") == "agentMessage" and isinstance(item.get("text"), str):
                        reply_text = item["text"]
                elif method == "turn/completed":
                    break
            return {
                "status": "completed",
                "thread": thread_id,
                "turn_id": turn_id,
                "reply": reply_text,
                "cwd": thread_result.get("cwd") or cwd,
                "model": thread_result.get("model") or model,
            }

        def _drain_bg() -> None:
            try:
                while True:
                    raw = lines.get()
                    if raw is None:
                        break
                    text = raw.strip()
                    if not text:
                        continue
                    try:
                        evt = json.loads(text)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(evt, dict) and evt.get("method") == "turn/completed":
                        break
            finally:
                _close_proc(proc, reader_thread)

        hand_off_to_bg = True
        threading.Thread(target=_drain_bg, daemon=True).start()
        return {
            "status": "started",
            "thread": thread_id,
            "turn_id": turn_id,
            "cwd": thread_result.get("cwd") or cwd,
            "model": thread_result.get("model") or model,
        }
    finally:
        if not hand_off_to_bg:
            _close_proc(proc, reader_thread)


def start_thread(
    message: str,
    *,
    cwd: str | None = None,
    model: str | None = None,
    wait_for_reply: bool = False,
    auto_start_daemon: bool = True,
    timeout_sec: float = 60.0,
    codex_bin: str | None = None,
) -> dict[str, Any]:
    """Start a new Codex Desktop thread and send an initial `[from-agy]` message."""
    try:
        formatted_msg = _format_agy_message(message)
        if not isinstance(wait_for_reply, bool):
            raise ValueError("wait_for_reply must be a boolean")
        if not isinstance(auto_start_daemon, bool):
            raise ValueError("auto_start_daemon must be a boolean")
        clean_cwd: str | None = None
        if cwd is not None:
            if not isinstance(cwd, str) or "\x00" in cwd or "\r" in cwd or "\n" in cwd:
                raise ValueError("cwd must be a valid directory string")
            stripped_cwd = cwd.strip()
            if not stripped_cwd or stripped_cwd.startswith("-"):
                raise ValueError("cwd must be a valid directory string")
            resolved_cwd = Path(stripped_cwd).resolve()
            if not resolved_cwd.is_dir():
                raise ValueError(f"cwd directory does not exist: {stripped_cwd}")
            clean_cwd = str(resolved_cwd)
        clean_model: str | None = None
        if model is not None:
            if not isinstance(model, str) or "\x00" in model or "\r" in model or "\n" in model:
                raise ValueError("model must be a valid string")
            stripped_model = model.strip()
            if not stripped_model or stripped_model.startswith("-"):
                raise ValueError("model must be a valid string")
            clean_model = stripped_model
        if isinstance(timeout_sec, bool) or not isinstance(timeout_sec, (int, float)) or not math.isfinite(timeout_sec):
            raise ValueError("timeout_sec must be a finite number")
        clamped_timeout = max(5.0, min(float(timeout_sec), 180.0))
    except ValueError as exc:
        return {"status": "validation_error", "error": str(exc)}

    try:
        exe = resolve_native_codex_binary(codex_bin)
    except FileNotFoundError as exc:
        return {"status": "binary_not_found", "error": str(exc)}
    except ValueError as exc:
        return {"status": "validation_error", "error": str(exc)}

    try:
        return _rpc_start_thread_stdio(
            exe,
            formatted_msg=formatted_msg,
            cwd=clean_cwd,
            model=clean_model,
            wait_for_reply=wait_for_reply,
            timeout_sec=clamped_timeout,
        )
    except TimeoutError as exc:
        return {"status": "timeout", "error": str(exc)}
    except (OSError, RuntimeError) as exc:
        return {"status": "failed", "error": str(exc)}
