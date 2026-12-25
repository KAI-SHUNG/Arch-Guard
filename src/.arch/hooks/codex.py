"""Codex CLI hooks.json adapter."""
import re

import core

PATCH_PATH = re.compile(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", re.MULTILINE)


def dispatch(data):
    event = data["hook_event_name"]
    session = data.get("session_id", "default")
    if event == "PreToolUse":
        patch = data["tool_input"].get("command", "")
        if reason := core.protect([p.rstrip("\r") for p in PATCH_PATH.findall(patch)], data.get("cwd")):
            return {"hookSpecificOutput": {
                "hookEventName": event, "permissionDecision": "deny", "permissionDecisionReason": reason,
            }}
    if event == "PostToolUse":
        if msg := core.feedback("codex", session):
            return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": msg}}
    if event == "Stop":
        if reason := core.stop("codex", session, bool(data.get("stop_hook_active"))):
            return {"decision": "block", "reason": reason}
    return {}


def main():
    core.serve(dispatch)
