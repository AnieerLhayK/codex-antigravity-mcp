"""Install a single local pair without sending messages or saving plaintext codes."""
import argparse
import asyncio
import getpass
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from uuid import UUID

import tomlkit
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .client import check_health
from .native import resolve_codex_binary

NAME = "family-pair"
CONFIRM_NAME = "family-confirm"
TOOLS = {"codex": "agy_gui_send_message", "antigravity": "codex_gui_queue_message"}


class SetupError(ValueError):
    pass


def locations():
    home = Path.home()
    codex = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    agy = home / ".gemini/config"
    return (codex / "config.toml", agy / "mcp_config.json",
            agy / "sidecars" / NAME / "sidecar.json")


def peer_locations():
    home = Path.home()
    codex = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    agy = home / ".gemini/config"
    return (codex / "config.toml", agy / "mcp_config.json",
            agy / "sidecars" / CONFIRM_NAME / "sidecar.json")


def canonical(value):
    try:
        parsed = UUID(value)
    except ValueError:
        parsed = None
    if str(parsed) != value or parsed is None:
        raise SetupError("Use the full lowercase conversation UUID")
    return value


def entries(paths, thread, conversation, digests, agentapi, binary):
    folder = paths[2].parent
    queue = str(folder / "queue")
    shared = {"AGY_INBOX_DIR": queue, "PYTHONUTF8": "1"}
    servers = []
    for role, peer in (("codex", conversation), ("antigravity", thread)):
        env = dict(shared, PAIR_ROLE=role, PAIR_PEER=canonical(peer),
                   PAIR_DIGEST=digests[role])
        if role == "antigravity":
            env.update(CODEX_BIN=str(binary), CODEX_HOME=str(paths[0].parent))
        servers.append(dict(command=sys.executable, args=["-I", "-m", "codex_agy_family.paired"],
                            env=env))
    servers[0]["tool_timeout_sec"] = 130
    worker = dict(display_name="Family Pair", description="Receive paired desktop messages",
                  command=sys.executable, args=["-I", "-m", "codex_agy_family.daemon"],
                  restart_policy="always",
                  env=dict(shared, FAMILY_PAIR_ONLY="1", FAMILY_DESKTOP="1", FAMILY_AGY_CONVERSATIONS=conversation,
                           AGY_INBOX_LOG_DIR=str(folder / "logs"),
                           ANTIGRAVITY_AGENTAPI_EXE=str(agentapi)))
    return servers[0], servers[1], worker


def peer_entries(paths, agentapi, binary):
    folder = paths[2].parent
    queue = str(folder / "queue")
    shared = {
        "AGY_INBOX_DIR": queue,
        "PYTHONUTF8": "1",
        "FAMILY_DESKTOP": "1",
        "FAMILY_CONFIRM": "client",
    }
    codex_server = dict(
        command=sys.executable,
        args=["-I", "-m", "codex_agy_family.server", "--role", "codex"],
        env=dict(shared),
        tool_timeout_sec=130,
    )
    agy_server = dict(
        command=sys.executable,
        args=["-I", "-m", "codex_agy_family.server", "--role", "antigravity"],
        env=dict(
            shared,
            FAMILY_AGY_PEER="1",
            CODEX_BIN=str(binary),
            CODEX_HOME=str(paths[0].parent),
        ),
    )
    worker = dict(
        display_name="Family Confirm",
        description="Receive interactive-confirmed desktop messages",
        command=sys.executable,
        args=["-I", "-m", "codex_agy_family.daemon"],
        restart_policy="always",
        env=dict(
            shared,
            FAMILY_AGY_PEER="1",
            AGY_INBOX_LOG_DIR=str(folder / "logs"),
            ANTIGRAVITY_AGENTAPI_EXE=str(agentapi),
        ),
    )
    return codex_server, agy_server, worker


def read(paths):
    raw = [p.read_bytes() if p.exists() else None for p in paths]
    codex = tomlkit.parse((raw[0] or b"").decode("utf-8-sig"))
    agy, worker = [json.loads(b if b is not None else b"{}") for b in raw[1:]]
    return raw, codex, agy, worker


def replace(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(content)
        except Exception:
            f.close()
            tmp.unlink()
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def install(paths, configs, rotate=False):
    raw, codex, agy, worker = read(paths)
    if any(path.is_symlink() for path in paths):
        raise SetupError("Use regular config files")
    if "mcp_servers" not in codex:
        codex["mcp_servers"] = tomlkit.table()
    tables = codex["mcp_servers"], agy.setdefault("mcpServers", {})
    if rotate and ((raw[2] is not None and (
            worker.get("display_name") != "Family Pair"
            or worker.get("args") != configs[2]["args"]))
                   or any(NAME in t and "codex_agy_family.paired" not in t[NAME].get("args", [])
                          for t in tables)):
        raise SetupError("family-pair name collision. Preserve the existing service")
    if not rotate and (any(NAME in t for t in tables) or raw[2] is not None):
        raise SetupError("family-pair already exists. Inspect it before using --rotate")
    for table, value in zip(tables, configs):
        table[NAME] = value
    new = [tomlkit.dumps(codex), json.dumps(agy, indent=2), json.dumps(configs[2], indent=2)]
    done = []
    try:
        for path, old, content in zip(paths, raw, new):
            if (path.read_bytes() if path.exists() else None) != old:
                raise SetupError("Config changed during setup. Retry when idle")
            encoded = content.encode("utf8")
            replace(path, encoded)
            done.append((path, old, encoded))
    except Exception:
        conflicts = []
        for path, old, written in reversed(done):
            try:
                if path.read_bytes() != written:
                    conflicts.append(path.name)
                elif old is None:
                    path.unlink()
                else:
                    replace(path, old)
            except OSError:
                conflicts.append(path.name)
        if conflicts:
            raise SetupError("Check partially restored files " + ", ".join(conflicts))
        raise


def _commit_files(paths, raw, new_contents):
    done = []
    try:
        for path, old, content in zip(paths, raw, new_contents):
            if (path.read_bytes() if path.exists() else None) != old:
                raise SetupError("Config changed during setup. Retry when idle")
            if content is None:
                if path.exists():
                    path.unlink()
                done.append((path, old, None))
            else:
                encoded = content.encode("utf8")
                replace(path, encoded)
                done.append((path, old, encoded))
    except Exception:
        conflicts = []
        for path, old, written in reversed(done):
            try:
                current = path.read_bytes() if path.exists() else None
                if current != written:
                    conflicts.append(path.name)
                elif old is None:
                    path.unlink(missing_ok=True)
                else:
                    replace(path, old)
            except OSError:
                conflicts.append(path.name)
        if conflicts:
            raise SetupError("Check partially restored files " + ", ".join(conflicts))
        raise


def peer_install(paths, configs, *, replace_existing=False):
    raw, codex, agy, worker = read(paths)
    if any(path.is_symlink() for path in paths):
        raise SetupError("Use regular config files")
    if "mcp_servers" not in codex:
        codex["mcp_servers"] = tomlkit.table()
    tables = codex["mcp_servers"], agy.setdefault("mcpServers", {})
    if replace_existing and (
        (raw[2] is not None and (
            worker.get("display_name") != "Family Confirm"
            or worker.get("args") != configs[2]["args"]))
        or any(CONFIRM_NAME in t and "codex_agy_family.server" not in t[CONFIRM_NAME].get("args", [])
               for t in tables)
    ):
        raise SetupError("family-confirm name collision. Preserve the existing service")
    if not replace_existing and (any(CONFIRM_NAME in t for t in tables) or raw[2] is not None):
        raise SetupError("family-confirm already exists. Pass --replace to update it")
    for table, value in zip(tables, configs):
        table[CONFIRM_NAME] = value
    new_contents = [tomlkit.dumps(codex), json.dumps(agy, indent=2), json.dumps(configs[2], indent=2)]
    _commit_files(paths, raw, new_contents)


def peer_remove(paths):
    raw, codex, agy, worker = read(paths)
    if any(path.is_symlink() for path in paths):
        raise SetupError("Use regular config files")
    tables = codex.get("mcp_servers") or {}, agy.get("mcpServers") or {}
    if (
        (raw[2] is not None and (
            worker.get("display_name") != "Family Confirm"
            or worker.get("args") != ["-I", "-m", "codex_agy_family.daemon"]))
        or any(CONFIRM_NAME in t and "codex_agy_family.server" not in t[CONFIRM_NAME].get("args", [])
               for t in tables)
    ):
        raise SetupError("family-confirm entry is not managed by family-pair; refusing removal")
    changed = False
    if "mcp_servers" in codex and CONFIRM_NAME in codex["mcp_servers"]:
        del codex["mcp_servers"][CONFIRM_NAME]
        changed = True
    if "mcpServers" in agy and CONFIRM_NAME in agy["mcpServers"]:
        del agy["mcpServers"][CONFIRM_NAME]
        changed = True
    if raw[2] is not None:
        changed = True
    if not changed:
        return False
    new_contents = [
        tomlkit.dumps(codex) if raw[0] is not None else None,
        json.dumps(agy, indent=2) if raw[1] is not None else None,
        None,
    ]
    _commit_files(paths, raw, new_contents)
    return True


async def discover(config, tool):
    params = StdioServerParameters(command=sys.executable, args=config["args"], env=config["env"])
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        return [t.name for t in (await session.list_tools()).tools] == [tool]


def supports(path, args, marker):
    if not path.is_absolute() or not path.is_file():
        return False
    try:
        result = subprocess.run([str(path), *args, "--help"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and marker in result.stdout


def doctor(paths):
    _, codex, agy, worker = read(paths)
    left = codex["mcp_servers"][NAME]
    right = agy["mcpServers"][NAME]
    api = Path(worker["env"]["ANTIGRAVITY_AGENTAPI_EXE"])
    binary = Path(right["env"]["CODEX_BIN"])
    digests = {role: cfg["env"]["PAIR_DIGEST"] for role, cfg in zip(TOOLS, (left, right))}
    expected = entries(paths, right["env"]["PAIR_PEER"], left["env"]["PAIR_PEER"],
                       digests, api, binary)
    if (left, right, worker) != expected or len(set(digests.values())) != 2:
        raise SetupError("Inconsistent pair or Python path. Run pair --rotate")
    print("OK  matching configuration and fixed recipients")
    ok = True
    for label, valid in (
        ("agentapi send-message", supports(api, ["agentapi", "send-message"], b"--as-user")),
        ("Codex queue", supports(binary, ["queue"], b"--thread")),
    ):
        print("OK " if valid else "FAIL", label)
        ok &= valid
    for role, cfg in zip(TOOLS, (left, right)):
        valid = asyncio.run(asyncio.wait_for(discover(cfg, TOOLS[role]), 25))
        print("OK " if valid else "FAIL", role, "stdio discovery")
        ok &= valid
    health = check_health(Path(worker["env"]["AGY_INBOX_DIR"]))
    ready = health["healthy"] and bool(health["heartbeat"].get("last_ls_ok_at")) and not (
        health["heartbeat"].get("last_ls_error"))
    print("OK  inbox online" if ready else
          "FAIL inbox. Enable Family Pair in Antigravity and check agentapi and LS authentication")
    return 0 if ok and ready else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    pair = commands.add_parser("pair", help="Configure both local desktops and the inbox")
    pair.add_argument("--rotate", action="store_true", help="Replace existing family-pair entries")
    pair.add_argument("--agentapi", type=Path)
    pair.add_argument("--codex-bin", type=Path)
    p_install = commands.add_parser(
        "peer-install",
        help="Install client-confirmed cross-session messaging (family-confirm) without static conversation UUIDs",
    )
    p_install.add_argument("--replace", action="store_true", help="Update existing family-confirm entries")
    p_install.add_argument("--agentapi", type=Path)
    p_install.add_argument("--codex-bin", type=Path)
    commands.add_parser("peer-remove", help="Remove managed family-confirm entries without touching family-pair")
    commands.add_parser("doctor", help="Check configuration and discovery without sending")
    args = parser.parse_args()
    paths = locations()
    try:
        if args.action == "doctor":
            return doctor(paths)
        if args.action == "peer-remove":
            removed = peer_remove(peer_locations())
            print("Removed family-confirm entries. Reload both clients when idle."
                  if removed else "family-confirm is not installed.")
            return 0
        if args.action == "peer-install":
            api = args.agentapi or (Path(os.environ.get("LOCALAPPDATA", "")) /
                                    "Programs/antigravity/resources/bin/language_server.exe")
            binary = args.codex_bin or Path(resolve_codex_binary())
            if not api.is_file() or not binary.is_file():
                raise SetupError("Provide native executables via --agentapi and --codex-bin")
            p_paths = peer_locations()
            configs = peer_entries(p_paths, api.resolve(), binary.resolve())
            peer_install(p_paths, configs, replace_existing=args.replace)
            print("Installed family-confirm (client-approval mode). Keep agy_gui_send_message on 'Ask' in your MCP client, "
                  "enable 'Family Confirm' in Antigravity Sidecars, and reload both clients.")
            return 0
        api = args.agentapi or (Path(os.environ.get("LOCALAPPDATA", "")) /
                                "Programs/antigravity/resources/bin/language_server.exe")
        binary = args.codex_bin or Path(resolve_codex_binary())
        if not api.is_file() or not binary.is_file():
            raise SetupError("Provide native executables via --agentapi and --codex-bin")
        thread = canonical(getpass.getpass("Codex test thread UUID (hidden): ").strip())
        conversation = canonical(getpass.getpass("Antigravity test UUID (hidden): ").strip())
        codes = {role: secrets.token_urlsafe(32) for role in TOOLS}
        digests = {role: hashlib.sha256(code.encode()).hexdigest() for role, code in codes.items()}
        configs = entries(paths, thread, conversation, digests, api.resolve(), binary.resolve())
        install(paths, configs, args.rotate)
        print("Private codes. Give each only to its named sender.")
        for role, code in codes.items():
            print(role, code)
        print("Reload both clients and enable Family Pair in Antigravity. Run family-pair doctor.")
        return 0
    except (ValueError, FileNotFoundError) as exc:
        if isinstance(exc, SetupError):
            print("FAIL", exc)
        else:
            print("FAIL Check UUIDs, config syntax and executable paths")
    except Exception as exc:
        print("FAIL", type(exc).__name__, "Check installation, both configs and the inbox")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
