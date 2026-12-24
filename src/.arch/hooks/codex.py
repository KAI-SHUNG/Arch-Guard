"""Codex project hooks. apply_patch can touch multiple files and move paths."""
import re

import core

PATCH_PATH = re.compile(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", re.MULTILINE)


def dispatch(data):
    event = data["hook_event_name"]
    if event == "SubagentStop":
        core.uml_review.receive(core.ROOT, data.get("agent_id"), data.get("last_assistant_message"))
    session = data.get("session_id", "default")
    if event == "PreToolUse":
        patch = data["tool_input"].get("command", "")
        reason = core.protect([p.rstrip("\r") for p in PATCH_PATH.findall(patch)], data.get("cwd"))
        if reason:
            return {"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "deny",
                                           "permissionDecisionReason": reason}}
    if event == "PostToolUse":
        message = core.feedback("codex", session)
        if message:
            return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": message}}
    if event == "Stop":
        reason = core.stop("codex", session, data.get("stop_hook_active"))
        if reason:
            return {"decision": "block", "reason": reason}
    return {}


def main():
    core.serve(dispatch)
