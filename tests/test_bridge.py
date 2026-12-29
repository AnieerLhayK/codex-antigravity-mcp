import asyncio
import json
import subprocess
from types import SimpleNamespace

import pytest

from codex_agy_family import server, tools
from codex_agy_family.access import Access


def payload(result):
    # 1.x returns a content/payload tuple, 2.x a CallToolResult.
    return result[1] if isinstance(result, tuple) else result.structured_content


def test_role_and_capabilities(tmp_path, monkeypatch):
    service = server.Standalone(project=tmp_path)
    assert len(asyncio.run(tools.create_mcp_server(service, role="codex").list_tools())) == 4
    assert len(asyncio.run(tools.create_mcp_server(service, role="antigravity").list_tools())) == 5
    access = Access(True, frozenset({"thread-a"}), frozenset({"conversation-a"}))
    for call in (Access().require_desktop, lambda: access.require_conversation("other"),
                 lambda: access.require_thread("other"), lambda: access.require_thread("thread-a", "remote")):
        with pytest.raises(PermissionError):
            call()
    with pytest.raises(PermissionError):
        asyncio.run(service.implement(allowed_paths=["a"]))
    with pytest.raises(PermissionError):
        asyncio.run(service.discuss_and_review("review", worktree=tmp_path.parent))
    with pytest.raises(PermissionError):
        asyncio.run(service.discuss_and_review("review", session_id="other"))


def test_all_nine_tools(tmp_path, monkeypatch):
    access = Access(True, frozenset({"thread-a"}), frozenset({"conversation-a"}))
    service = server.Standalone(project=tmp_path, write=True)
    (tmp_path / "a").write_text("old")
    monkeypatch.setattr(server, "resolve_native_codex_binary", lambda _: "codex")
    def codex(cmd, **kwargs):
        assert "read-only" in cmd and "--ignore-user-config" in cmd
        text = '{"a":"new"}' if "Propose replacements" in kwargs["input"] else "reviewed"
        return SimpleNamespace(returncode=0, stdout=json.dumps({"type":"thread.started","thread_id":"s1"})
                               + "\n" + json.dumps({"type":"final_message","text":text}))
    monkeypatch.setattr(subprocess, "run", codex)
    def response(*args, **kwargs):
        return {"status":"ok","conversation_id":"conversation-a"}
    for module, names in [(tools.codex_queue, ["queue_message","list_threads","get_latest_reply"]),
                          (tools.agy_cli, ["send_prompt"]),
                          (tools.agy_gui_client, ["get_receipt","send_message","list_conversations"])]:
        for name in names:
            monkeypatch.setattr(module, name, response)
    def agy(**kwargs):
        assert kwargs["cwd"] == tmp_path.resolve()
        return response()
    monkeypatch.setattr(tools.agy_cli, "send_prompt", agy)
    app = tools.create_mcp_server(service, access=access)
    cases = {
        "codex_cli_discuss_and_review": {"prompt":"review"},
        "codex_cli_implement": {"plan":"edit","record_id":"local","worktree":str(tmp_path),
                                "allowed_paths":["a"],"acceptance_criteria":["changed"],"session_id":"s1"},
        "codex_gui_list_threads": {},
        "codex_gui_queue_message": {"thread":"thread-a","message":"hi"},
        "codex_gui_get_latest_reply": {"thread":"thread-a"},
        "agy_cli_send": {"prompt":"hello"},
        "agy_gui_list_conversations": {},
        "agy_gui_send_message": {"conversation_id":"conversation-a","content":"hi"},
        "agy_gui_get_receipt": {"msg_id":"message1"},
    }
    assert set(cases) == {tool.name for tool in asyncio.run(app.list_tools())}
    async def run():
        for name, args in cases.items():
            result = payload(await app.call_tool(name, args))
            assert result["status"] in ("ok","applied")
    asyncio.run(run())
    assert (tmp_path / "a").read_text() == "new"


def test_proposal_rejects_unlisted_file(tmp_path, monkeypatch):
    project = server.Standalone(project=tmp_path, write=True)
    (tmp_path / "a").write_text("old")
    monkeypatch.setattr(project, "run", lambda *_: {"answer": '{"a":"new","b":"bad"}'})
    with pytest.raises(PermissionError):
        asyncio.run(project.implement(allowed_paths=["a"], plan="edit", checks=[], acceptance_criteria=[]))
    assert (tmp_path / "a").read_text() == "old"
    for name in ("../out", ".git/config", "missing", str(tmp_path / "a")):
        with pytest.raises(PermissionError):
            server.checked_file(tmp_path, name)


@pytest.mark.parametrize("role", ["codex", "antigravity"])
def test_paired_channel(role):
    import hashlib
    import secrets
    import uuid
    from unittest.mock import patch
    try:
        from mcp.server.mcpserver.exceptions import ToolError
    except ModuleNotFoundError:
        from mcp.server.fastmcp.exceptions import ToolError
    from codex_agy_family import paired

    peer = str(uuid.uuid4())
    code = secrets.token_hex(16)
    app = paired.create(role, peer, hashlib.sha256(code.encode()).hexdigest())
    tool, = asyncio.run(app.list_tools())
    assert set(tool.model_dump(by_alias=True)["inputSchema"]["properties"]) == {"message", "pair_code"}

    def call(key, content):
        return asyncio.run(app.call_tool(tool.name, {"pair_code": key, "message": content}))

    with patch.object(paired.client, "send_message", return_value={"status": "replied"}) as send, \
            patch.object(paired.codex_queue, "queue_message", return_value={"status": "queued"}) as queue:
        for key, content in [("wrong", "ping"), (code, code), (code, " ")]:
            with pytest.raises(ToolError):
                call(key, content)
        send.assert_not_called()
        queue.assert_not_called()
        assert payload(call(code, "ping"))["status"] == ("replied" if role == "codex" else "queued")
        if role == "codex":
            send.assert_called_once_with(peer, "ping", wait_for_reply=True, timeout_sec=90)
            queue.assert_not_called()
        else:
            queue.assert_called_once_with(peer, "ping", resume=False, auto_start_daemon=False)
            send.assert_not_called()
