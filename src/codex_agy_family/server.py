"""Standalone entry point. The child always runs read-only."""
import argparse
import asyncio
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .access import Access
from .codex_queue import resolve_native_codex_binary
from .native import build_codex_env, extract_assistant_text, extract_session_id
from .tools import create_mcp_server


def checked_file(root, name):
    path = root / name
    if (not name or Path(name).anchor or ":" in name or ".." in Path(name).parts
            or any(part.startswith(".") for part in Path(name).parts)
            or path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1):
        raise PermissionError("Expected an existing non-hidden project file without links")
    return path


class Standalone:
    def __init__(self, binary=None, project=None, write=False):
        self.binary = binary
        self.root = Path(project or Path.cwd()).resolve(strict=True)
        if not self.root.is_dir() or self.root == self.root.parent or (write and not project):
            raise ValueError("Specify a project directory for write access")
        self.write = write
        self.sessions = set()
        self.lock = asyncio.Lock()

    def run(self, prompt, options):
        if Path(options.get("worktree") or self.root).resolve() != self.root:
            raise PermissionError("Worktree outside configured project")
        session = options.get("session_id")
        if session and session not in self.sessions:
            raise PermissionError("Only sessions started by this server can resume")
        command = [resolve_native_codex_binary(self.binary), "--sandbox", "read-only",
                   "--ask-for-approval", "never", "exec", "--ignore-user-config", "--json",
                   "--skip-git-repo-check"]
        if options.get("model"):
            command.append("--model=" + options["model"])
        if options.get("reasoning_effort"):
            command.extend(["-c", "model_reasoning_effort=" + json.dumps(options["reasoning_effort"])])
        if session:
            command.extend(["resume", session])
        command.append("-")
        result = subprocess.run(command, input=prompt, cwd=self.root, env=build_codex_env(),
                                capture_output=True, text=True, encoding="utf8",
                                timeout=min(900, max(1, options["timeout_sec"])), check=False)
        if result.returncode:
            raise RuntimeError("Codex failed. Check login and CLI compatibility")
        answer = None
        for line in result.stdout.splitlines():
            event = json.loads(line)
            session = extract_session_id(event) or session
            answer = extract_assistant_text(event) or answer
        if not answer:
            raise RuntimeError("Codex returned no message")
        if session:
            self.sessions.add(session)
        return {"status": "ok", "answer": answer, "session_id": session}

    async def discuss_and_review(self, prompt, **options):
        context = {key: options.get(key) for key in ("scope_paths", "review_kind")}
        return await asyncio.to_thread(self.run, json.dumps(context) + "\n" + prompt, options)

    async def implement(self, **options):
        if not self.write or not options["allowed_paths"]:
            raise PermissionError("Enable --write with an explicit --project and file list")
        async with self.lock:
            files = {n: checked_file(self.root, n) for n in options["allowed_paths"]}
            if len(set(files.values())) != len(files):
                raise ValueError("Duplicate file aliases")
            before = {n: f.read_bytes() for n, f in files.items()}
            request = {k: options[k] for k in ("allowed_paths", "plan", "acceptance_criteria", "checks")}
            prompt = ("Propose replacements for existing files. Return only a JSON object mapping exact "
                      "allowed relative names to complete UTF-8 file contents. Do not run checks.\n"
                      + json.dumps(request))
            result = await asyncio.to_thread(self.run, prompt, options)
            changes = json.loads(result["answer"])
            if not isinstance(changes, dict) or not changes or not changes.keys() <= files.keys():
                raise PermissionError("No valid scoped replacements")
            payload = {n: data.encode("utf8") for n, data in changes.items()}
            for n in changes:
                if checked_file(self.root, n).read_bytes() != before[n]:
                    raise RuntimeError("File changed during delegation")
            for n, data in payload.items():
                path = checked_file(self.root, n)
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                    tmp.write(data)
                try:
                    os.chmod(tmp.name, path.stat().st_mode)
                    os.replace(tmp.name, path)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
            return {"status": "applied", "changed": list(changes), "session_id": result["session_id"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=("all", "codex", "antigravity"), default="all")
    parser.add_argument("--project")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--codex-bin")
    parser.add_argument("--agy-bin")
    args = parser.parse_args(argv)
    service = Standalone(args.codex_bin, args.project, args.write)
    server = create_mcp_server(service, role=args.role, access=Access.from_env(),
                               codex_bin=args.codex_bin, agy_bin=args.agy_bin)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
