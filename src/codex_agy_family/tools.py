"""Shared MCP tool definitions."""
from __future__ import annotations

import asyncio
import os
from typing import Any, Literal
from .sdk import Context, MCPServer
from . import agy_cli, codex_queue, client as agy_gui_client
from .access import Access

try:
    from mcp.types import ToolAnnotations
except ImportError:  # pragma: no cover - fallback for older stubs
    ToolAnnotations = None  # type: ignore[assignment]

ReviewKind = Literal["debate", "defensive_review", "followup"]
ReasoningEffort = Literal["low", "medium", "high", "xhigh"]
FamilyRole = Literal["all", "antigravity", "codex"]
_FAMILY_INSTRUCTIONS = (
    "Unified codex-agy-family MCP (2x2 Antigravity <-> Codex CLI & Desktop GUI bridge).\n"
    "Naming convention: <target>_<surface>_<action>.\n"
    "- Codex CLI (governed sub-agent): codex_cli_discuss_and_review, codex_cli_implement.\n"
    "- Codex GUI / shared thread: codex_gui_list_threads, codex_gui_queue_message, codex_gui_start_thread, codex_gui_get_latest_reply.\n"
    "- Antigravity CLI (sub-agent): agy_cli_send (tags [from-codex], supports conversation_id resume).\n"
    "- Antigravity Desktop GUI: agy_gui_list_conversations, agy_gui_send_message, agy_gui_get_receipt.\n"
    "Opt-in Antigravity peer mode (FAMILY_AGY_PEER=1 + FAMILY_DESKTOP=1 + FAMILY_AGY_CONVERSATIONS): "
    "allows sending single-hop [from-agy] messages only to allowlisted IDLE peer conversations (never self).\n"
    "Desktop messages run under the receiving client permissions. Never forward automatically.\n"
)


def create_mcp_server(
    service: Any = None,
    *,
    access: Access | None = None,
    instructions: str = "",
    role: FamilyRole = "all",
    codex_bin: str | None = None,
    agy_bin: str | None = None,
) -> MCPServer:
    """Create the unified `codex-agy-family` MCP server scoped by `role`."""
    access = access or Access()
    if role not in ("all", "antigravity", "codex"):
        raise ValueError(f"Unsupported role: {role!r}")

    mcp = MCPServer("codex-agy-family", instructions=_FAMILY_INSTRUCTIONS + instructions)
    _read_only_ann = (
        ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
        if ToolAnnotations is not None
        else None
    )
    _codex_queue_ann = (
        ToolAnnotations(
            title="Queue Codex Thread Message",
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
            openWorldHint=False,
        )
        if ToolAnnotations is not None
        else None
    )
    _codex_start_ann = (
        ToolAnnotations(
            title="Start New Codex Desktop Thread",
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
            openWorldHint=False,
        )
        if ToolAnnotations is not None
        else None
    )

    if role in ("all", "antigravity"):
        if service is None:
            raise ValueError("service is required when role includes 'antigravity'")

        @mcp.tool()
        async def codex_cli_discuss_and_review(
            prompt: str,
            worktree: str | None = None,
            scope_paths: list[str] | None = None,
            session_id: str | None = None,
            review_kind: ReviewKind = "defensive_review",
            model: str | None = None,
            reasoning_effort: ReasoningEffort | None = None,
            timeout_sec: int = 150,
            ctx: Context | None = None,
        ) -> dict[str, Any]:
            """Run a strictly read-only design debate or defensive code review via Codex CLI."""
            progress_cb = None
            if ctx is not None:

                async def _notify(msg: str, progress: int, total: int | None) -> None:
                    await ctx.report_progress(progress=float(progress), total=total, message=msg)

                progress_cb = _notify

            return await service.discuss_and_review(
                prompt=prompt,
                worktree=worktree,
                scope_paths=scope_paths,
                session_id=session_id,
                review_kind=review_kind,
                model=model,
                reasoning_effort=reasoning_effort,
                timeout_sec=timeout_sec,
                progress_cb=progress_cb,
            )

        @mcp.tool()
        async def codex_cli_implement(
            record_id: str,
            worktree: str,
            allowed_paths: list[str],
            plan: str,
            acceptance_criteria: list[str],
            checks: list[str] | None = None,
            session_id: str | None = None,
            model: str | None = None,
            reasoning_effort: ReasoningEffort | None = None,
            timeout_sec: int = 600,
            ctx: Context | None = None,
        ) -> dict[str, Any]:
            """Delegate an authorized code change to Codex CLI with project authorization."""
            progress_cb = None
            if ctx is not None:

                async def _notify(msg: str, progress: int, total: int | None) -> None:
                    await ctx.report_progress(progress=float(progress), total=total, message=msg)

                progress_cb = _notify

            return await service.implement(
                record_id=record_id,
                worktree=worktree,
                allowed_paths=allowed_paths,
                plan=plan,
                acceptance_criteria=acceptance_criteria,
                checks=checks,
                session_id=session_id,
                model=model,
                reasoning_effort=reasoning_effort,
                timeout_sec=timeout_sec,
                progress_cb=progress_cb,
            )

        @mcp.tool(annotations=_read_only_ann)
        async def codex_gui_list_threads(
            limit: int = 20,
            include_subagents: bool = False,
            cwd_filter: str | None = None,
        ) -> dict[str, Any]:
            """List recent non-archived Codex Desktop/TUI threads from local read-only state DB."""
            access.require_desktop()
            result = await asyncio.to_thread(
                codex_queue.list_threads,
                limit=limit,
                include_subagents=include_subagents,
                cwd_filter=cwd_filter,
            )
            if isinstance(result, dict) and isinstance(result.get("threads"), list):
                annotated = []
                for item in result["threads"]:
                    if isinstance(item, dict):
                        tid = item.get("id")
                        allowed = (tid in access.threads) if access.threads else access.uses_client_confirm()
                        annotated.append({**item, "allowed": allowed})
                    else:
                        annotated.append(item)
                return {**result, "threads": annotated}
            return result

        @mcp.tool(annotations=_codex_queue_ann)
        async def codex_gui_queue_message(
            thread: str,
            message: str,
            resume: bool = True,
            auto_start_daemon: bool = True,
            remote: str | None = None,
            cd: str | None = None,
            timeout_sec: int = 30,
        ) -> dict[str, Any]:
            """Queue a `[from-agy]` message into an existing Codex thread / Desktop GUI session."""
            access.require_thread(thread, remote, cd)
            return await asyncio.to_thread(
                codex_queue.queue_message,
                thread=thread,
                message=message,
                resume=resume,
                auto_start_daemon=auto_start_daemon,
                remote=remote,
                cd=cd,
                timeout_sec=float(timeout_sec),
                codex_bin=codex_bin,
            )

        @mcp.tool(annotations=_codex_start_ann)
        async def codex_gui_start_thread(
            message: str,
            cwd: str | None = None,
            model: str | None = None,
            wait_for_reply: bool = False,
            auto_start_daemon: bool = True,
            timeout_sec: int = 60,
        ) -> dict[str, Any]:
            """Start a new Codex Desktop thread and send an initial `[from-agy]` message."""
            access.require_start_thread()
            return await asyncio.to_thread(
                codex_queue.start_thread,
                message=message,
                cwd=cwd,
                model=model,
                wait_for_reply=wait_for_reply,
                auto_start_daemon=auto_start_daemon,
                timeout_sec=float(timeout_sec),
                codex_bin=codex_bin,
            )

        @mcp.tool(annotations=_read_only_ann)
        async def codex_gui_get_latest_reply(
            thread: str,
            after_ordinal: int | None = None,
        ) -> dict[str, Any]:
            """Read the latest assistant reply for a Codex thread from its local rollout log."""
            access.require_thread(thread)
            return await asyncio.to_thread(
                codex_queue.get_latest_reply,
                thread=thread,
                after_ordinal=after_ordinal,
            )

    if role in ("all", "codex"):

        @mcp.tool()
        async def agy_cli_send(
            prompt: str,
            conversation_id: str | None = None,
            model: str | None = None,
            effort: str | None = None,
            timeout_sec: int = 120,
        ) -> dict[str, Any]:
            """Send a `[from-codex]` prompt to Antigravity CLI (`agy -p`) with optional conversation resume."""
            return await asyncio.to_thread(
                agy_cli.send_prompt,
                prompt=prompt,
                conversation_id=conversation_id,
                model=model,
                effort=effort,
                timeout_sec=float(timeout_sec),
                agy_bin=agy_bin,
                cwd=getattr(service, "root", None),
            )

    if role in ("all", "codex") or (role == "antigravity" and access.agy_peer):
        is_agy_peer = role == "antigravity"
        owned_msg_ids: set[str] = set()
        _send_ann = (
            ToolAnnotations(
                title="Send Antigravity Conversation Message",
                readOnlyHint=False,
                destructiveHint=True,
                idempotentHint=False,
                openWorldHint=False,
            )
            if ToolAnnotations is not None
            else None
        )

        @mcp.tool(annotations=_read_only_ann)
        async def agy_gui_list_conversations() -> dict[str, Any]:
            """List recent non-archived Antigravity Desktop GUI conversations and sidecar health."""
            access.require_desktop()
            if is_agy_peer and not access.agy_peer:
                raise PermissionError("Antigravity peer messaging disabled by the local operator")
            result = await asyncio.to_thread(agy_gui_client.list_conversations)
            if is_agy_peer and isinstance(result, dict) and isinstance(result.get("conversations"), list):
                caller_cid = (os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
                annotated = []
                for item in result["conversations"]:
                    if isinstance(item, dict):
                        cid = item.get("id")
                        is_self = bool(caller_cid and cid == caller_cid)
                        allowed = (cid in access.conversations) if access.conversations else (access.uses_client_confirm() and not is_self)
                        annotated.append({
                            **item,
                            "allowed": allowed,
                            "is_self": is_self,
                        })
                    else:
                        annotated.append(item)
                return {**result, "conversations": annotated}
            return result

        @mcp.tool(annotations=_send_ann)
        async def agy_gui_send_message(
            conversation_id: str,
            content: str,
            title: str | None = None,
            model: str | None = None,
            wait_for_reply: bool = False,
            timeout_sec: int = 120,
        ) -> dict[str, Any]:
            """Inject a message into a live Antigravity Desktop GUI conversation."""
            if is_agy_peer:
                access.require_agy_peer(conversation_id)
                caller_cid = (os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip() or None
                res = await asyncio.to_thread(
                    agy_gui_client.send_message,
                    conversation_id=conversation_id,
                    content=content,
                    title=title,
                    model=model,
                    wait_for_reply=wait_for_reply,
                    timeout_sec=float(timeout_sec),
                    sender="agy",
                    source_conversation_id=caller_cid,
                    require_idle=True,
                    hop=1,
                    max_hops=1,
                )
            else:
                access.require_conversation(conversation_id)
                res = await asyncio.to_thread(
                    agy_gui_client.send_message,
                    conversation_id=conversation_id,
                    content=content,
                    title=title,
                    model=model,
                    wait_for_reply=wait_for_reply,
                    timeout_sec=float(timeout_sec),
                )
            if isinstance(res, dict) and isinstance(res.get("msg_id"), str) and res["msg_id"]:
                owned_msg_ids.add(res["msg_id"])
            return res

        @mcp.tool(annotations=_read_only_ann)
        async def agy_gui_get_receipt(msg_id: str) -> dict[str, Any]:
            """Fetch the delivery receipt or correlated reply for an Antigravity GUI message."""
            access.require_desktop()
            if access.uses_client_confirm() and not access.conversations and msg_id not in owned_msg_ids:
                raise PermissionError("Receipt not owned by this MCP session")
            result = await asyncio.to_thread(agy_gui_client.get_receipt, msg_id)
            if result.get("found") is not False:
                if is_agy_peer:
                    access.require_agy_peer(result.get("conversation_id"))
                else:
                    access.require_conversation(result.get("conversation_id"))
            return result

    return mcp
