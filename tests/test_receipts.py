"""Focused regression tests for Antigravity codex-inbox sidecar daemon and Codex MCP/CLI client."""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from codex_agy_family import client as client_mod
from codex_agy_family import daemon as daemon_mod



class FakeConversationClient:
    def __init__(self, states: list[str] | None = None, conversations: list[dict[str, Any]] | None = None) -> None:
        self.ls_address = "127.0.0.1:9999"
        self.csrf_token = "test-token"
        self._states = list(states or ["RUN_STATE_IDLE"])
        self._conversations = list(conversations or [])
        self._idx = 0

    def is_configured(self) -> bool:
        return True

    def list_conversations(self, page_size: int = 30) -> list[dict[str, Any]]:
        return self._conversations[:page_size]

    def get_conversation(self, conversation_id: str) -> dict[str, Any]:
        state = self._states[min(self._idx, len(self._states) - 1)]
        self._idx += 1
        if state == "RAISE":
            raise RuntimeError("transient poll failure")
        return {"conversation": {"id": conversation_id, "state": {"runState": state}}}


def test_validation_rejects_traversal_flags_reserved_names_and_nul() -> None:
    for bad_id in ("../escape", "-leading-dash", "CON", "nul"):
        with pytest.raises(ValueError):
            daemon_mod.validate_msg_id(bad_id)

    for bad_conv in ("../../etc/passwd", "short", "--as-user-flag", "-12345678"):
        with pytest.raises(ValueError):
            daemon_mod.validate_conversation_id(bad_conv)

    with pytest.raises(ValueError):
        daemon_mod.validate_model("-badflag")
    with pytest.raises(ValueError):
        daemon_mod.format_codex_message("   ", "msg_1")
    with pytest.raises(ValueError):
        daemon_mod.format_codex_message("hello\x00world", "msg_1")
    with pytest.raises(ValueError):
        daemon_mod.format_codex_message("x" * (daemon_mod.MAX_CONTENT_CHARS + 1), "msg_1")

    formatted, marker = daemon_mod.format_codex_message("hello 中文", "msg_20261223_abcdef12")
    assert marker == "[from-codex id=msg_20261223_abcdef12]"
    assert formatted == f"{marker} hello 中文"
    formatted2, _ = daemon_mod.format_codex_message(formatted, "msg_20261223_abcdef12")
    assert formatted2 == formatted


def test_windows_cmdline_utf16_limit() -> None:
    daemon_mod.validate_windows_cmdline_length(["exe", "arg"])
    with pytest.raises(ValueError):
        daemon_mod.validate_windows_cmdline_length(["exe", "a" * 33_000])


def test_turn_correlation_ignores_unrelated_gui_turns_and_handles_compact_truncation(tmp_path: Path) -> None:
    conv_id = "dadd78b6-a26c-444d-ae65-64016b7d8b8d"
    full_path, compact_path = daemon_mod.resolve_transcript_paths(tmp_path, conv_id)
    full_path.parent.mkdir(parents=True)

    marker = daemon_mod.make_turn_marker("msg_target_001")
    full_lines = [
        {"step_index": 1, "type": "PLANNER_RESPONSE", "content": "old reply"},
        {"step_index": 2, "type": "USER_INPUT", "content": "direct GUI user message"},
        {"step_index": 3, "type": "PLANNER_RESPONSE", "content": "unrelated GUI reply"},
        {"step_index": 4, "type": "USER_INPUT", "content": f"<USER_REQUEST>\n{marker} actual codex prompt\n</USER_REQUEST>"},
        {"step_index": 5, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file"}]},
        {"step_index": 6, "type": "PLANNER_RESPONSE", "content": "correlated full reply", "model": "gemini-4-neon"},
        {"step_index": 7, "type": "USER_INPUT", "content": f"quoting {marker} in a later GUI message"},
        {"step_index": 8, "type": "PLANNER_RESPONSE", "content": "later unrelated reply"},
    ]
    full_path.write_text("\n".join([json.dumps(x) for x in full_lines] + ['"not-a-dict"']) + "\n", encoding="utf-8-sig")

    reply = daemon_mod.extract_turn_reply(full_path, compact_path, after_step_index=1, turn_marker=marker)
    assert reply is not None
    assert reply["step_index"] == 6
    assert reply["user_step_index"] == 4
    assert reply["content"] == "correlated full reply"
    assert reply["truncated"] is False

    other_marker = daemon_mod.make_turn_marker("msg_other_999")
    assert daemon_mod.extract_turn_reply(full_path, compact_path, after_step_index=1, turn_marker=other_marker) is None

    compact_lines = [
        {"step_index": 9, "type": "USER_INPUT", "content": f"{other_marker} compact only"},
        {"step_index": 10, "type": "PLANNER_RESPONSE", "content": "partial...", "truncated_fields": ["content"]},
    ]
    compact_path.write_text("\n".join(json.dumps(x) for x in compact_lines) + "\n", encoding="utf-8")
    compact_reply = daemon_mod.extract_turn_reply(full_path, compact_path, after_step_index=8, turn_marker=other_marker)
    assert compact_reply is not None
    assert compact_reply["step_index"] == 10
    assert compact_reply["truncated"] is True


def test_health_detects_missing_stale_and_future_skew(tmp_path: Path) -> None:
    assert client_mod.check_health(tmp_path)["healthy"] is False

    hb = tmp_path / "heartbeat.json"
    future_ts = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat().replace("+00:00", "Z")
    hb.write_text(
        json.dumps(
            {
                "pid": 1234,
                "updated_at": future_ts,
                "ls_address_set": True,
                "csrf_token_set": True,
                "agentapi_exe_set": True,
            }
        ),
        encoding="utf-8",
    )
    skew = client_mod.check_health(tmp_path)
    assert skew["healthy"] is False
    assert "future" in skew["reason"]


def test_startup_recovery_requeues_unsent_and_quarantines_ambiguous(tmp_path: Path) -> None:
    base_dir = tmp_path / "queue"
    d = daemon_mod.AgyInboxDaemon(
        base_dir=base_dir,
        app_data_dir=tmp_path / "app",
        agentapi_exe="",
        conv_client=FakeConversationClient(),
        logger=logging.getLogger("test_recovery"),
    )

    unsent = d.processing_dir / "msg_unsent_1.json"
    unsent.write_text(json.dumps({"msg_id": "msg_unsent_1"}), encoding="utf-8")

    ambiguous = d.processing_dir / "msg_ambig_2.json"
    ambiguous.write_text(json.dumps({"msg_id": "msg_ambig_2"}), encoding="utf-8")
    (d.processing_dir / "msg_ambig_2.dispatched").write_text("2026-12-23T00:00:00Z", encoding="utf-8")

    waited = d.processing_dir / "msg_wait_3.json"
    waited.write_text(json.dumps({"msg_id": "msg_wait_3"}), encoding="utf-8")
    (d.processing_dir / "msg_wait_3.dispatched").write_text("2026-12-23T00:00:00Z", encoding="utf-8")
    (d.outbox_dir / "msg_wait_3.json").write_text(
        json.dumps({"msg_id": "msg_wait_3", "status": "sent", "terminal": False, "delivered": True}),
        encoding="utf-8",
    )

    d.recover_processing_on_startup()

    assert (d.inbox_dir / "msg_unsent_1.json").is_file()
    assert (d.quarantine_dir / "msg_ambig_2.json").is_file()
    receipt = json.loads((d.outbox_dir / "msg_ambig_2.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "delivery_unknown_after_restart"

    assert (d.quarantine_dir / "msg_wait_3.json").is_file()
    waited_receipt = json.loads((d.outbox_dir / "msg_wait_3.json").read_text(encoding="utf-8"))
    assert waited_receipt["status"] == "reply_interrupted_after_restart"
    assert waited_receipt["terminal"] is True
    assert waited_receipt["delivered"] is True


def test_quarantine_retains_request_until_receipt_write_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base_dir = tmp_path / "queue"
    d = daemon_mod.AgyInboxDaemon(
        base_dir=base_dir,
        app_data_dir=tmp_path / "app",
        agentapi_exe="",
        conv_client=FakeConversationClient(),
        logger=logging.getLogger("test_quarantine_retry"),
    )
    req_path = d.processing_dir / "msg_retry_4.json"
    marker_path = d.processing_dir / "msg_retry_4.dispatched"
    req_path.write_text(json.dumps({"msg_id": "msg_retry_4"}), encoding="utf-8")
    marker_path.write_text("2026-12-23T00:00:00Z", encoding="utf-8")

    real_write = daemon_mod.atomic_write_json

    def fail_write(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("simulated transient write failure")

    monkeypatch.setattr(daemon_mod, "atomic_write_json", fail_write)
    d.recover_processing_on_startup()
    assert req_path.is_file()
    assert marker_path.is_file()
    assert not (d.quarantine_dir / "msg_retry_4.json").exists()

    monkeypatch.setattr(daemon_mod, "atomic_write_json", real_write)
    d.recover_processing_on_startup()
    assert not req_path.exists()
    assert not marker_path.exists()
    assert (d.quarantine_dir / "msg_retry_4.json").is_file()
    receipt = json.loads((d.outbox_dir / "msg_retry_4.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "delivery_unknown_after_restart"
    assert receipt["terminal"] is True


def test_expired_request_is_not_dispatched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base_dir = tmp_path / "queue"
    fake_exe = tmp_path / "fake.exe"
    fake_exe.write_text("stub", encoding="utf-8")
    d = daemon_mod.AgyInboxDaemon(
        base_dir=base_dir,
        app_data_dir=tmp_path / "app",
        agentapi_exe=str(fake_exe),
        conv_client=FakeConversationClient(),
        logger=logging.getLogger("test_expired"),
    )

    called = False

    def should_not_run(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("agentapi should not be invoked for expired request")

    monkeypatch.setattr(daemon_mod.subprocess, "run", should_not_run)

    claimed = d.processing_dir / "msg_old_1.json"
    claimed.write_text(
        json.dumps(
            {
                "msg_id": "msg_old_1",
                "action": "send_message",
                "conversation_id": "11111111-2222-3333-4444-555555555555",
                "content": "too late",
                "expires_at": "2020-01-01T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    d.process_file(claimed)

    assert called is False
    receipt = json.loads((d.outbox_dir / "msg_old_1.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "expired"


def test_end_to_end_correlated_reply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base_dir = tmp_path / "queue"
    app_data = tmp_path / "app_data"
    conv_id = "11111111-2222-3333-4444-555555555555"
    full_path, _ = daemon_mod.resolve_transcript_paths(app_data, conv_id)
    full_path.parent.mkdir(parents=True)
    full_path.write_text(
        json.dumps({"step_index": 0, "type": "PLANNER_RESPONSE", "content": "prior"}) + "\n",
        encoding="utf-8",
    )

    fake_exe = tmp_path / "fake_agentapi.exe"
    fake_exe.write_text("stub", encoding="utf-8")

    fake_conv = FakeConversationClient(
        states=["RAISE", "RUN_STATE_RUNNING", "RUN_STATE_IDLE"],
        conversations=[{"id": conv_id, "title": "Test GUI", "run_state": "RUN_STATE_IDLE"}],
    )
    d = daemon_mod.AgyInboxDaemon(
        base_dir=base_dir,
        app_data_dir=app_data,
        agentapi_exe=str(fake_exe),
        conv_client=fake_conv,
        logger=logging.getLogger("test_e2e"),
        poll_interval_sec=0.05,
        conversations_refresh_sec=60.0,
        heartbeat_interval_sec=60.0,
        flush_grace_sec=0.2,
        stabilize_sec=0.1,
    )

    captured_cmds: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured_cmds.append(cmd)
        sent_text = cmd[-1]
        with full_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"step_index": 1, "type": "USER_INPUT", "content": sent_text}) + "\n")
            fh.write(
                json.dumps(
                    {
                        "step_index": 2,
                        "type": "PLANNER_RESPONSE",
                        "content": "ACK from Antigravity GUI 中文测试",
                        "model": "gemini-4-neon",
                    }
                )
                + "\n"
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(daemon_mod.subprocess, "run", fake_run)

    worker = threading.Thread(target=d.run_forever, daemon=True)
    worker.start()
    try:
        time.sleep(0.2)
        listed = client_mod.list_conversations(base_dir)
        assert listed["sidecar_healthy"] is True
        assert len(listed["conversations"]) == 1

        res = client_mod.send_message(
            conv_id,
            "Please review step 1",
            wait_for_reply=True,
            timeout_sec=10.0,
            base_dir=base_dir,
        )
        assert res["status"] == "replied"
        assert res["reply"]["content"] == "ACK from Antigravity GUI 中文测试"
        assert len(captured_cmds) == 1
        assert captured_cmds[0][:4] == [str(fake_exe), "agentapi", "send-message", "--as-user"]
        assert captured_cmds[0][-1].startswith("[from-codex id=")
    finally:
        d.stop()
        worker.join(timeout=5.0)

def test_inbox_default_logs_are_user_local_and_outside_queue():
    assert daemon_mod.DEFAULT_LOG_DIR.is_relative_to(Path.home())
    assert not daemon_mod.DEFAULT_LOG_DIR.is_relative_to(daemon_mod.DEFAULT_INBOX_DIR)


def test_agy_peer_client_and_daemon_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codex_agy_family.access import Access

    # Client-side loop & self-send guards.
    self_res = client_mod.send_message(
        "conv-self-1111", "ping", sender="agy", source_conversation_id="conv-self-1111", require_idle=True
    )
    assert self_res["status"] == "loop_blocked"

    fwd_res = client_mod.send_message(
        "conv-peer-2222", "[from-agy id=msg_1 hop=1] forwarded", sender="agy", source_conversation_id="conv-self-1111"
    )
    assert fwd_res["status"] == "loop_blocked"

    codex_fwd = client_mod.send_message(
        "conv-peer-2222", "[from-codex id=msg_2] forwarded", sender="agy", source_conversation_id="conv-self-1111"
    )
    assert codex_fwd["status"] == "loop_blocked"

    hop_res = client_mod.send_message(
        "conv-peer-2222", "hello", sender="agy", source_conversation_id="conv-self-1111", hop=2, max_hops=2
    )
    assert hop_res["status"] == "loop_blocked"

    # Daemon-side message formatting & hop guard.
    formatted, marker = daemon_mod.format_codex_message("请收尾提交", "msg_agy_1", sender="agy", hop=1, max_hops=1)
    assert marker == "[from-agy id=msg_agy_1 hop=1]"
    assert formatted == "[from-agy id=msg_agy_1 hop=1] 请收尾提交"
    with pytest.raises(ValueError, match="Multi-hop"):
        daemon_mod.format_codex_message("hi", "msg_agy_2", sender="agy", hop=2, max_hops=2)
    with pytest.raises(ValueError, match="forwarding"):
        daemon_mod.format_codex_message("[from-agy id=old hop=1] hi", "msg_agy_3", sender="agy")

    # End-to-end daemon test: target_busy when RUN_STATE_RUNNING, and succeeds when RUN_STATE_IDLE.
    base_dir = tmp_path / "queue"
    app_data_dir = tmp_path / "antigravity"
    conv_id = "293e2237-0000-4000-8000-000000000001"
    full_path, _ = daemon_mod.resolve_transcript_paths(app_data_dir, conv_id)
    full_path.parent.mkdir(parents=True)
    full_path.write_text("", encoding="utf-8")

    fake_exe = tmp_path / "language_server.exe"
    fake_exe.write_text("stub", encoding="utf-8")
    access = Access(True, frozenset(), frozenset({conv_id}), agy_peer=True)

    # 1) Busy target -> target_busy receipt, subprocess never invoked.
    dispatched: list[list[str]] = []
    monkeypatch.setattr(daemon_mod.subprocess, "run", lambda cmd, **kw: dispatched.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))

    busy_client = FakeConversationClient(states=["RUN_STATE_RUNNING"], conversations=[{"id": conv_id, "run_state": "RUN_STATE_RUNNING"}])
    d_busy = daemon_mod.AgyInboxDaemon(
        base_dir=base_dir, app_data_dir=app_data_dir, agentapi_exe=str(fake_exe),
        conv_client=busy_client, logger=logging.getLogger("test_agy_peer_busy"),
        poll_interval_sec=0.05, stabilize_sec=0.05,
    )
    d_busy.access = access
    req_busy = base_dir / "inbox" / "msg_busy_001.json"
    daemon_mod.atomic_write_json(req_busy, {
        "msg_id": "msg_busy_001", "action": "send_message", "conversation_id": conv_id,
        "content": "please finish", "sender": "agy", "source_conversation_id": "f1bbdbf9-0000-4000-8000-000000000000",
        "require_idle": True, "hop": 1, "max_hops": 1, "wait_for_reply": False,
    })
    claimed_busy = d_busy._claim_exclusively(req_busy)
    assert claimed_busy is not None
    d_busy.process_file(claimed_busy)
    d_busy.stop()
    busy_receipt = client_mod.get_receipt("msg_busy_001", base_dir=base_dir)
    assert busy_receipt["status"] == "target_busy" and busy_receipt["delivered"] is False
    assert dispatched == []

    # 2) Idle target -> dispatched with [from-agy id=... hop=1] marker.
    idle_client = FakeConversationClient(states=["RUN_STATE_IDLE"], conversations=[{"id": conv_id, "run_state": "RUN_STATE_IDLE"}])
    d_idle = daemon_mod.AgyInboxDaemon(
        base_dir=base_dir, app_data_dir=app_data_dir, agentapi_exe=str(fake_exe),
        conv_client=idle_client, logger=logging.getLogger("test_agy_peer_idle"),
        poll_interval_sec=0.05, stabilize_sec=0.05,
    )
    d_idle.access = access
    req_idle = base_dir / "inbox" / "msg_idle_001.json"
    daemon_mod.atomic_write_json(req_idle, {
        "msg_id": "msg_idle_001", "action": "send_message", "conversation_id": conv_id,
        "content": "please finish", "sender": "agy", "source_conversation_id": "f1bbdbf9-0000-4000-8000-000000000000",
        "require_idle": True, "hop": 1, "max_hops": 1, "wait_for_reply": False,
    })
    claimed_idle = d_idle._claim_exclusively(req_idle)
    assert claimed_idle is not None
    d_idle.process_file(claimed_idle)
    d_idle.stop()
    idle_receipt = client_mod.get_receipt("msg_idle_001", base_dir=base_dir)
    assert idle_receipt["status"] == "sent" and idle_receipt["delivered"] is True
    assert len(dispatched) == 1
    assert dispatched[0][-1] == "[from-agy id=msg_idle_001 hop=1] please finish"


def test_daemon_client_confirm_mode_handles_top_level_get_conversation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codex_agy_family.access import Access

    base_dir = tmp_path / "queue"
    app_data_dir = tmp_path / "antigravity"
    conv_id = "293e2237-0000-4000-8000-000000000002"
    full_path, _ = daemon_mod.resolve_transcript_paths(app_data_dir, conv_id)
    full_path.parent.mkdir(parents=True)
    full_path.write_text("", encoding="utf-8")
    fake_exe = tmp_path / "language_server.exe"
    fake_exe.write_text("stub", encoding="utf-8")

    client_access = Access(True, frozenset(), frozenset(), agy_peer=True, confirm_mode="client")
    dispatched: list[list[str]] = []
    monkeypatch.setattr(daemon_mod.subprocess, "run", lambda cmd, **kw: dispatched.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))

    class TopLevelConvClient:
        def is_configured(self):
            return True

        def get_conversation(self, cid):
            return {
                "id": cid,
                "annotations": {"title": "Live Top-Level Title"},
                "state": {"runState": "RUN_STATE_IDLE"},
            }

    d_top = daemon_mod.AgyInboxDaemon(
        base_dir=base_dir, app_data_dir=app_data_dir, agentapi_exe=str(fake_exe),
        conv_client=TopLevelConvClient(), logger=logging.getLogger("test_top_level"),
        poll_interval_sec=0.05, stabilize_sec=0.05,
    )
    d_top.access = client_access
    req_path = base_dir / "inbox" / "msg_top_001.json"
    daemon_mod.atomic_write_json(req_path, {
        "msg_id": "msg_top_001", "action": "send_message", "conversation_id": conv_id,
        "content": "hello", "sender": "agy", "source_conversation_id": "f1bbdbf9-0000-4000-8000-000000000000",
        "require_idle": True, "hop": 1, "max_hops": 1,
    })
    d_top.process_file(d_top._claim_exclusively(req_path))
    rec = client_mod.get_receipt("msg_top_001", base_dir=base_dir)
    assert rec["status"] == "sent" and rec["delivered"] is True
    assert len(dispatched) == 1
