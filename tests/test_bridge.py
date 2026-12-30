import asyncio
import json
import subprocess
from types import SimpleNamespace

import pytest

from codex_agy_family import server, tools
from codex_agy_family.access import Access


def assert_tool_hints(tool, *, read_only):
    # SDK 2 uses snake_case attributes. Both SDKs expose the same MCP wire keys.
    assert tool.annotations is not None
    hints = tool.annotations.model_dump(mode="json", by_alias=True, exclude_unset=True)
    assert hints["readOnlyHint"] is read_only
    assert hints["destructiveHint"] is (not read_only)
    assert hints["idempotentHint"] is read_only
    assert hints["openWorldHint"] is False


def payload(result):
    # 1.x returns a content/payload tuple, 2.x a CallToolResult.
    return result[1] if isinstance(result, tuple) else result.structured_content


def test_role_and_capabilities(tmp_path, monkeypatch):
    service = server.Standalone(project=tmp_path)
    assert len(asyncio.run(tools.create_mcp_server(service, role="codex").list_tools())) == 4
    assert len(asyncio.run(tools.create_mcp_server(service, role="antigravity").list_tools())) == 6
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


def test_all_ten_tools(tmp_path, monkeypatch):
    access = Access(True, frozenset({"thread-a"}), frozenset({"conversation-a"}), confirm_mode="client")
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
    for module, names in [(tools.codex_queue, ["queue_message","start_thread","list_threads","get_latest_reply"]),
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
        "codex_gui_start_thread": {"message":"hello new thread"},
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


def test_antigravity_peer_opt_in_allowlist_and_guards(tmp_path, monkeypatch):
    try:
        from mcp.server.mcpserver.exceptions import ToolError
    except ModuleNotFoundError:
        from mcp.server.fastmcp.exceptions import ToolError

    service = server.Standalone(project=tmp_path)
    # Disabled by default: role="antigravity" keeps 6 Codex tools only.
    assert len(asyncio.run(tools.create_mcp_server(service, role="antigravity").list_tools())) == 6

    # Enabled via Access(agy_peer=True): exposes the 3 agy_gui_* tools too (8 total).
    peer_access = Access(True, frozenset(), frozenset({"peer-conv-0001"}), agy_peer=True)
    app = tools.create_mcp_server(service, role="antigravity", access=peer_access)
    names = {t.name for t in asyncio.run(app.list_tools())}
    assert {"agy_gui_list_conversations", "agy_gui_send_message", "agy_gui_get_receipt"} <= names
    assert "agy_cli_send" not in names

    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "self-conv-9999")
    monkeypatch.setattr(
        tools.agy_gui_client,
        "list_conversations",
        lambda: {
            "status": "ok",
            "conversations": [
                {"id": "self-conv-9999", "run_state": "RUN_STATE_RUNNING"},
                {"id": "peer-conv-0001", "run_state": "RUN_STATE_IDLE"},
                {"id": "unlisted-0002", "run_state": "RUN_STATE_IDLE"},
            ],
        },
    )
    listed = payload(asyncio.run(app.call_tool("agy_gui_list_conversations", {})))
    by_id = {c["id"]: c for c in listed["conversations"]}
    assert by_id["self-conv-9999"]["is_self"] is True and by_id["self-conv-9999"]["allowed"] is False
    assert by_id["peer-conv-0001"]["is_self"] is False and by_id["peer-conv-0001"]["allowed"] is True
    assert by_id["unlisted-0002"]["allowed"] is False

    # Unlisted target is rejected by allowlist.
    with pytest.raises(ToolError):
        asyncio.run(app.call_tool("agy_gui_send_message", {"conversation_id": "unlisted-0002", "content": "hi"}))

    # Allowed target passes sender="agy", source_conversation_id, require_idle=True, hop=1, max_hops=1.
    captured = {}
    def fake_send(**kwargs):
        captured.update(kwargs)
        return {"status": "sent", "conversation_id": kwargs["conversation_id"]}
    monkeypatch.setattr(tools.agy_gui_client, "send_message", fake_send)
    res = payload(asyncio.run(app.call_tool("agy_gui_send_message", {"conversation_id": "peer-conv-0001", "content": "please commit"})))
    assert res["status"] == "sent"
    assert captured["sender"] == "agy"
    assert captured["source_conversation_id"] == "self-conv-9999"
    assert captured["require_idle"] is True
    assert captured["hop"] == 1 and captured["max_hops"] == 1


def test_client_confirm_mode_access_matrix_receipt_ownership_and_annotations(tmp_path, monkeypatch):
    try:
        from mcp.server.mcpserver.exceptions import ToolError
    except ModuleNotFoundError:
        from mcp.server.fastmcp.exceptions import ToolError

    # Explicit allowlist remains an authoritative upper bound even when confirm_mode='client'.
    bounded = Access(True, frozenset(), frozenset({"only-allowed"}), agy_peer=True, confirm_mode="client")
    bounded.require_agy_peer("only-allowed")
    with pytest.raises(PermissionError):
        bounded.require_agy_peer("other-conv")

    monkeypatch.setenv("FAMILY_DESKTOP", "1")
    monkeypatch.setenv("FAMILY_AGY_PEER", "1")
    monkeypatch.setenv("FAMILY_CONFIRM", "client")
    monkeypatch.delenv("FAMILY_AGY_CONVERSATIONS", raising=False)
    client_access = Access.from_env()
    assert client_access.uses_client_confirm() is True

    service = server.Standalone(project=tmp_path)
    app = tools.create_mcp_server(service, role="antigravity", access=client_access)

    # Send tool advertises destructiveHint=True so MCP clients show inline approval cards;
    # list/receipt tools advertise readOnlyHint=True.
    listed_tools = {t.name: t for t in asyncio.run(app.list_tools())}
    assert_tool_hints(listed_tools["agy_gui_send_message"], read_only=False)
    assert_tool_hints(listed_tools["agy_gui_list_conversations"], read_only=True)

    monkeypatch.setattr(
        tools.agy_gui_client,
        "send_message",
        lambda **kwargs: {"status": "sent", "msg_id": "msg_owned_001", "conversation_id": kwargs["conversation_id"]},
    )
    monkeypatch.setattr(
        tools.agy_gui_client,
        "get_receipt",
        lambda msg_id: {"msg_id": msg_id, "found": True, "status": "sent", "conversation_id": "any-conv-1234"},
    )

    # Reading an unowned receipt is blocked in client mode without a static allowlist.
    with pytest.raises(ToolError):
        asyncio.run(app.call_tool("agy_gui_get_receipt", {"msg_id": "msg_foreign_999"}))

    # Sending records ownership.
    sent = payload(asyncio.run(app.call_tool("agy_gui_send_message", {"conversation_id": "any-conv-1234", "content": "hi"})))
    assert sent["msg_id"] == "msg_owned_001"

    # Reading our own receipt now succeeds.
    receipt = payload(asyncio.run(app.call_tool("agy_gui_get_receipt", {"msg_id": "msg_owned_001"})))
    assert receipt["status"] == "sent"


def test_codex_gui_client_confirm_and_start_thread(tmp_path, monkeypatch):
    try:
        from mcp.server.mcpserver.exceptions import ToolError
    except ModuleNotFoundError:
        from mcp.server.fastmcp.exceptions import ToolError

    # Without FAMILY_CONFIRM=client, start_thread is denied.
    non_confirm = Access(True, frozenset({"thread-a"}), frozenset())
    with pytest.raises(PermissionError):
        non_confirm.require_start_thread()

    # With FAMILY_CONFIRM=client and no static thread allowlist, local threads and start_thread are allowed,
    # while remote/cd overrides remain blocked.
    client_access = Access(True, frozenset(), frozenset(), confirm_mode="client")
    client_access.require_thread("any-thread-001")
    client_access.require_start_thread()
    with pytest.raises(PermissionError):
        client_access.require_thread("any-thread-001", remote="ws://127.0.0.1:1234")
    with pytest.raises(PermissionError):
        client_access.require_thread("any-thread-001", cd=str(tmp_path))

    service = server.Standalone(project=tmp_path)
    app = tools.create_mcp_server(service, role="antigravity", access=client_access)
    listed_tools = {t.name: t for t in asyncio.run(app.list_tools())}
    assert_tool_hints(listed_tools["codex_gui_queue_message"], read_only=False)
    assert_tool_hints(listed_tools["codex_gui_start_thread"], read_only=False)
    assert_tool_hints(listed_tools["codex_gui_list_threads"], read_only=True)
    assert_tool_hints(listed_tools["codex_gui_get_latest_reply"], read_only=True)

    monkeypatch.setattr(
        tools.codex_queue,
        "list_threads",
        lambda **kwargs: {"status": "ok", "count": 1, "threads": [{"id": "t-123", "title": "demo"}]},
    )
    listed = payload(asyncio.run(app.call_tool("codex_gui_list_threads", {})))
    assert listed["threads"][0]["allowed"] is True

    # Mocked JSON-RPC --stdio thread/start + turn/start in codex_queue.start_thread.
    fake_codex = tmp_path / "codex.exe"
    fake_codex.write_text("stub", encoding="utf-8")
    sent_payloads = []

    class FakeProc:
        def __init__(self):
            self._responses = [
                json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"userAgent": "codex"}}) + "\n",
                json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"thread": {"id": "thr-new-001"}, "cwd": str(tmp_path), "model": "gpt-6.3"}}) + "\n",
                json.dumps({"jsonrpc": "2.0", "id": 3, "result": {"turn": {"id": "turn-001"}}}) + "\n",
                json.dumps({"jsonrpc": "2.0", "method": "item/completed", "params": {"item": {"type": "agentMessage", "text": "CODEX_OK"}}}) + "\n",
                json.dumps({"jsonrpc": "2.0", "method": "turn/completed", "params": {"threadId": "thr-new-001"}}) + "\n",
            ]
            self.stdin = self
            self.stdout = iter(self._responses)
            self.stderr = self
            self._terminated = False

        def write(self, data):
            sent_payloads.append(json.loads(data))

        def flush(self):
            pass

        def close(self):
            pass

        def read(self):
            return ""

        def poll(self):
            return 0 if self._terminated else None

        def terminate(self):
            self._terminated = True

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(tools.codex_queue.subprocess, "Popen", lambda *a, **kw: FakeProc())

    res = tools.codex_queue.start_thread(
        "kick off release check",
        cwd=str(tmp_path),
        model="gpt-6.3",
        wait_for_reply=True,
        codex_bin=str(fake_codex),
    )
    assert res["status"] == "completed"
    assert res["thread"] == "thr-new-001"
    assert res["turn_id"] == "turn-001"
    assert res["reply"] == "CODEX_OK"
    assert [p["method"] for p in sent_payloads] == ["initialize", "initialized", "thread/start", "turn/start"]
    assert sent_payloads[3]["params"]["input"][0]["text"] == "[from-agy] kick off release check"

    # Without confirm_mode, MCP tool call rejects start_thread.
    denied_app = tools.create_mcp_server(service, role="antigravity", access=non_confirm)
    with pytest.raises(ToolError):
        asyncio.run(denied_app.call_tool("codex_gui_start_thread", {"message": "nope"}))
