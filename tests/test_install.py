import json
import tomllib
from pathlib import Path

from codex_agy_family import daemon, server


def test_examples_and_entrypoints():
    root = Path(__file__).resolve().parents[1] / "examples"
    codex = tomllib.loads((root / "codex-config.toml").read_text())["mcp_servers"]
    agy = json.loads((root / "antigravity-config.json").read_text())["mcpServers"]
    assert callable(daemon.main) and callable(server.main)
    for config in (codex, agy):
        assert config["codex-agy-family"]["command"] == "codex-antigravity-mcp"


def test_stdio_discovery(tmp_path):
    import asyncio
    import sys
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def discover():
        for role, count, prefix in (("codex", 4, "agy_"), ("antigravity", 5, "codex_")):
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "codex_agy_family.server", "--role", role, "--project", str(tmp_path)],
                env={"PYTHONPATH": str(Path(server.__file__).resolve().parents[1]),
                     "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"},
                cwd=str(tmp_path),
            )
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                    assert len(tools) == count
                    assert all(tool.name.startswith(prefix) for tool in tools)
    asyncio.run(asyncio.wait_for(discover(), timeout=60))
