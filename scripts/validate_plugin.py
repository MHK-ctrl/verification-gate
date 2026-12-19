#!/usr/bin/env python3
"""Static validator for the verification-gate Claude Code plugin structure.

This does not replace `claude plugin validate`; it checks the repository-local
plugin layout and JSON shapes so CI can catch broken manifests without a live
Claude Code installation. It performs no network access and writes nothing.

Exit codes: 0 valid, 1 invalid.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ERRORS: list[str] = []

KNOWN_EVENTS = {
    "SessionStart", "Setup", "UserPromptSubmit", "UserPromptExpansion",
    "PreSkillShellCommand", "PreToolUse", "PermissionRequest", "PermissionDenied",
    "PostToolUse", "PostToolUseFailure", "PostToolBatch", "Notification",
    "MessageDisplay", "SubagentStart", "SubagentStop", "TaskCreated",
    "TaskCompleted", "Stop", "StopFailure", "Interrupt", "TeammateIdle",
    "InstructionsLoaded", "ConfigChange", "CwdChanged", "DirectoryAdded",
    "FileChanged", "WorktreeCreate", "WorktreeRemove", "PreCompact", "PostCompact",
    "PreModelSwitch", "PostModelSwitch", "Elicitation", "ElicitationResult",
    "SessionEnd",
}
HANDLER_TYPES = {"command", "http", "mcp_tool", "prompt", "agent"}


def fail(message: str) -> None:
    ERRORS.append(message)


def load_json(rel: str) -> Any | None:
    path = ROOT / rel
    if not path.is_file():
        fail(f"missing {rel}")
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"{rel}: invalid JSON: {exc}")
        return None


def check_manifest() -> None:
    data = load_json(".claude-plugin/plugin.json")
    if not isinstance(data, dict):
        if data is not None:
            fail("plugin.json must be an object")
        return
    name = data.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,63}", name):
        fail("plugin.json: name must be lowercase letters/digits/hyphens (2-64 chars)")
    version = data.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", version):
        fail("plugin.json: version must be semver-like")
    if not isinstance(data.get("description"), str) or not data["description"].strip():
        fail("plugin.json: description is required")
    for key in ("skills", "agents"):
        value = data.get(key)
        if value is not None and not isinstance(value, list):
            fail(f"plugin.json: {key} must be an array")
    for path in data.get("skills", []) or []:
        if not isinstance(path, str) or not (ROOT / path).exists():
            fail(f"plugin.json: skills path does not exist: {path!r}")
    for path in data.get("agents", []) or []:
        if not isinstance(path, str) or not (ROOT / path).exists():
            fail(f"plugin.json: agents path does not exist: {path!r}")
    hooks = data.get("hooks")
    if isinstance(hooks, str) and not (ROOT / hooks).is_file():
        fail(f"plugin.json: hooks file does not exist: {hooks!r}")
    mcp = data.get("mcpServers")
    if isinstance(mcp, dict):
        for server, cfg in mcp.items():
            if not isinstance(cfg, dict):
                fail(f"plugin.json: mcpServers.{server} must be an object")
                continue
            command = cfg.get("command")
            if not isinstance(command, str) or not command:
                fail(f"plugin.json: mcpServers.{server}.command is required")
            args = cfg.get("args", [])
            if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
                fail(f"plugin.json: mcpServers.{server}.args must be string array")


def check_hooks() -> None:
    data = load_json("hooks/hooks.json")
    if not isinstance(data, dict):
        if data is not None:
            fail("hooks.json must be an object")
        return
    hooks = data.get("hooks")
    if not isinstance(hooks, dict) or not hooks:
        fail("hooks.json: hooks object is required and must not be empty")
        return
    for event, groups in hooks.items():
        if event not in KNOWN_EVENTS:
            fail(f"hooks.json: unknown event {event!r}")
        if not isinstance(groups, list):
            fail(f"hooks.json: {event} must be an array")
            continue
        for gi, group in enumerate(groups):
            if not isinstance(group, dict):
                fail(f"hooks.json: {event}[{gi}] must be an object")
                continue
            if "matcher" in group and not isinstance(group["matcher"], str):
                fail(f"hooks.json: {event}[{gi}].matcher must be a string")
            handlers = group.get("hooks")
            if not isinstance(handlers, list) or not handlers:
                fail(f"hooks.json: {event}[{gi}].hooks must be a non-empty array")
                continue
            for hi, handler in enumerate(handlers):
                if not isinstance(handler, dict):
                    fail(f"hooks.json: {event}[{gi}].hooks[{hi}] must be an object")
                    continue
                htype = handler.get("type")
                if htype not in HANDLER_TYPES:
                    fail(f"hooks.json: {event}[{gi}].hooks[{hi}].type is invalid: {htype!r}")
                command = handler.get("command")
                if not isinstance(command, str) or not command.strip():
                    fail(f"hooks.json: {event}[{gi}].hooks[{hi}].command is required")
                args = handler.get("args")
                if args is not None and (
                    not isinstance(args, list) or not all(isinstance(a, str) for a in args)
                ):
                    fail(f"hooks.json: {event}[{gi}].hooks[{hi}].args must be string array")
                on_failure = handler.get("onFailure")
                if on_failure is not None and on_failure not in ("continue", "block"):
                    fail(f"hooks.json: {event}[{gi}].hooks[{hi}].onFailure is invalid")


def check_component_files() -> None:
    for pattern in ("skills/*/SKILL.md", "agents/*.md", "commands/*.md"):
        for path in sorted(ROOT.glob(pattern)):
            text = path.read_text(encoding="utf-8")
            if not text.startswith("---"):
                continue  # frontmatter optional for commands
            end = text.find("\n---", 3)
            if end == -1:
                fail(f"{path.relative_to(ROOT)}: unterminated frontmatter")
                continue
            block = text[3:end]
            if "name:" not in block and "description:" not in block:
                fail(f"{path.relative_to(ROOT)}: frontmatter lacks name/description")
    if not (ROOT / ".mcp.json").is_file():
        fail("missing .mcp.json")
    else:
        mcp = load_json(".mcp.json")
        if isinstance(mcp, dict):
            servers = mcp.get("mcpServers")
            if not isinstance(servers, dict) or "verification-gate" not in servers:
                fail(".mcp.json: mcpServers.verification-gate is required")


def check_hook_script() -> None:
    script = ROOT / "bin/verification-gate-hook"
    if not script.is_file():
        fail("missing bin/verification-gate-hook")
        return
    if os.name != "nt" and not script.stat().st_mode & 0o111:
        fail("bin/verification-gate-hook is not executable")


def main() -> int:
    check_manifest()
    check_hooks()
    check_component_files()
    check_hook_script()
    if ERRORS:
        for error in ERRORS:
            print(f"ERROR: {error}", file=sys.stderr)
        print(f"plugin validation failed with {len(ERRORS)} error(s)", file=sys.stderr)
        return 1
    print("plugin structure: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())