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
