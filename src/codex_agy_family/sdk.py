"""Public server API shared by the MCP 1.x and 2.x entry points."""
try:
    from mcp.server.mcpserver import Context, MCPServer
except ModuleNotFoundError as exc:
    if exc.name != "mcp.server.mcpserver":
        raise
    from mcp.server.fastmcp import Context, FastMCP as MCPServer

__all__ = ["Context", "MCPServer"]
