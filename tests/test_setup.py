import hashlib
import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from codex_agy_family import setup


@pytest.fixture
def pair(tmp_path):
    paths = tmp_path / "config.toml", tmp_path / "mcp.json", tmp_path / "worker.json"
    paths[0].write_text('# keep\n[mcp_servers.other]\ncommand = "other"\n')
    paths[1].write_text('{"mcpServers":{"other":{"command":"other"}}}')
    digests = {k: hashlib.sha256(k.encode()).hexdigest() for k in setup.TOOLS}
    exe = Path(sys.executable)
    return paths, setup.entries(paths, str(uuid4()), str(uuid4()), digests, exe, exe)


def test_install_rotate(pair):
    paths, entries = pair
    setup.install(paths, entries)
    _, left, right, worker = setup.read(paths)
    assert left["mcp_servers"]["other"]["command"] == "other"
    assert "# keep" in paths[0].read_text()
    assert right["mcpServers"]["other"]["command"] == "other"
    assert worker["env"]["FAMILY_AGY_CONVERSATIONS"] == entries[0]["env"]["PAIR_PEER"]
    assert "FAMILY_CODEX_THREADS" not in worker["env"]
    with pytest.raises(setup.SetupError):
        setup.install(paths, entries)
    entries[0]["env"]["PAIR_DIGEST"] = "0" * 64
    setup.install(paths, entries, rotate=True)
    assert setup.read(paths)[1]["mcp_servers"][setup.NAME] == entries[0]


def test_rollback(pair, monkeypatch):
    paths, entries = pair
    before = setup.read(paths)[0]
    original = setup.replace

    def fail(path, value):
        if path == paths[2]:
            raise OSError()
        original(path, value)

    monkeypatch.setattr(setup, "replace", fail)
    with pytest.raises(OSError):
        setup.install(paths, entries)
    assert setup.read(paths)[0] == before


def test_concurrent_removal(pair, monkeypatch):
    paths, entries = pair
    before = paths[0].read_bytes()
    original = setup.replace

    def fail(path, value):
        if path == paths[2]:
            paths[1].unlink()
            raise OSError()
        original(path, value)

    monkeypatch.setattr(setup, "replace", fail)
    with pytest.raises(setup.SetupError, match="partially restored"):
        setup.install(paths, entries)
    assert paths[0].read_bytes() == before
    assert not paths[1].exists()


def test_worker_collision(pair):
    paths, entries = pair
    paths[2].write_text(json.dumps(dict(entries[2], args=["unrelated"])))
    before = setup.read(paths)[0]
    with pytest.raises(setup.SetupError, match="collision"):
        setup.install(paths, entries, rotate=True)
    assert setup.read(paths)[0] == before


def test_doctor(pair, monkeypatch, capsys):
    paths, entries = pair
    setup.install(paths, entries)

    async def discover(config, name):
        return True

    monkeypatch.setattr(setup, "discover", discover)
    monkeypatch.setattr(setup, "supports", lambda *args: True)
    assert setup.doctor(paths) == 1
    monkeypatch.setattr(setup, "check_health", lambda p: {
        "healthy": True, "heartbeat": {"last_ls_ok_at": "now"}})
    assert setup.doctor(paths) == 0
    assert entries[0]["env"]["PAIR_PEER"] not in capsys.readouterr().out
    entries[2]["env"]["FAMILY_AGY_CONVERSATIONS"] += ",other"
    paths[2].write_text(json.dumps(entries[2]))
    with pytest.raises(setup.SetupError):
        setup.doctor(paths)


def test_wrong_executable():
    assert not setup.supports(Path(sys.executable), ["-h"], b"--as-user")


def test_pair_only_refresh(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from codex_agy_family.daemon import AgyInboxDaemon

    peer = str(uuid4())
    worker = object.__new__(AgyInboxDaemon)
    worker.pair_only = True
    worker.conv_client = Mock()
    worker.access = SimpleNamespace(conversations={peer})
    worker.conversations_path = tmp_path / "listing.json"
    assert worker.refresh_conversations() == [{"id": peer}]
    worker.conv_client.get_conversation.assert_called_once_with(peer)
    worker.conv_client.list_conversations.assert_not_called()


def test_wizard(pair, monkeypatch, capsys):
    paths, _ = pair
    ids = iter([str(uuid4()), str(uuid4())])
    monkeypatch.setattr(setup, "locations", lambda: paths)
    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt: next(ids))
    monkeypatch.setattr(sys, "argv", ["family-pair", "pair", "--agentapi", sys.executable,
                                     "--codex-bin", sys.executable])
    assert setup.main() == 0
    lines = capsys.readouterr().out.splitlines()
    raw, left, right, _ = setup.read(paths)
    for line, table in zip(lines[1:3], (left["mcp_servers"], right["mcpServers"])):
        role, code = line.split()
        assert code.encode() not in b"".join(raw)
        assert table[setup.NAME]["env"]["PAIR_ROLE"] == role
        assert table[setup.NAME]["env"]["PAIR_DIGEST"] == hashlib.sha256(code.encode()).hexdigest()


@pytest.mark.parametrize("value", ["", "bogus", str(uuid4()).upper()])
def test_invalid_id(value):
    with pytest.raises(setup.SetupError):
        setup.canonical(value)


def test_peer_remove_preserves_custom_sidecar(pair):
    paths, _ = pair
    worker = paths[1].parent / "sidecars" / setup.CONFIRM_NAME / "sidecar.json"
    worker.parent.mkdir(parents=True, exist_ok=True)
    worker.write_text(json.dumps({"display_name": "Family Confirm", "args": ["custom"]}))
    before = worker.read_bytes()
    with pytest.raises(setup.SetupError, match="refusing removal"):
        setup.peer_remove((paths[0], paths[1], worker))
    assert worker.read_bytes() == before


def test_peer_install_and_remove_coexist_with_family_pair(pair, monkeypatch):
    paths, entries = pair
    setup.install(paths, entries)
    peer_paths = (paths[0], paths[1], paths[1].parent / "sidecars" / setup.CONFIRM_NAME / "sidecar.json")
    # Default confirm_mode is "client" (native MCP chat approval card, no Tk popup).
    configs = setup.peer_entries(
        peer_paths,
        Path(sys.executable),
        Path(sys.executable),
    )
    setup.peer_install(peer_paths, configs)

    codex_cfg = setup.tomlkit.parse(peer_paths[0].read_text(encoding="utf-8"))
    agy_cfg = json.loads(peer_paths[1].read_text(encoding="utf-8"))
    sidecar = json.loads(peer_paths[2].read_text(encoding="utf-8"))

    # Existing family-pair entry stays untouched; family-confirm is separate.
    assert setup.NAME in codex_cfg["mcp_servers"]
    assert setup.CONFIRM_NAME in codex_cfg["mcp_servers"]
    assert setup.NAME in agy_cfg["mcpServers"]
    assert setup.CONFIRM_NAME in agy_cfg["mcpServers"]

    codex_env = codex_cfg["mcp_servers"][setup.CONFIRM_NAME]["env"]
    agy_env = agy_cfg["mcpServers"][setup.CONFIRM_NAME]["env"]
    assert codex_env["FAMILY_CONFIRM"] == "client"
    assert "FAMILY_AGY_CONVERSATIONS" not in codex_env
    assert agy_env["FAMILY_AGY_PEER"] == "1"
    assert agy_env["FAMILY_CONFIRM"] == "client"
    assert sidecar["env"]["FAMILY_CONFIRM"] == "client"

    # Re-running without --replace fails closed.
    with pytest.raises(setup.SetupError):
        setup.peer_install(peer_paths, configs)

    # Re-running with replace_existing=True updates cleanly.
    setup.peer_install(peer_paths, configs, replace_existing=True)

    # peer_remove cleans up family-confirm without disturbing family-pair.
    assert setup.peer_remove(peer_paths) is True
    codex_after = setup.tomlkit.parse(peer_paths[0].read_text(encoding="utf-8"))
    agy_after = json.loads(peer_paths[1].read_text(encoding="utf-8"))
    assert setup.CONFIRM_NAME not in codex_after["mcp_servers"]
    assert setup.CONFIRM_NAME not in agy_after["mcpServers"]
    assert setup.NAME in codex_after["mcp_servers"]
    assert setup.NAME in agy_after["mcpServers"]
    assert not peer_paths[2].exists()
    assert setup.peer_remove(peer_paths) is False
