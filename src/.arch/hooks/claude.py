"""Claude Code settings.json hooks adapter."""
import core


def dispatch(data):
    event = data["hook_event_name"]
    session = data.get("session_id", "default")
    if event == "PreToolUse":
        args = data["tool_input"]
        path = args.get("file_path") or args.get("notebook_path")
        if reason := core.protect([path] if path else [], data.get("cwd")):
            return {"hookSpecificOutput": {
                "hookEventName": event, "permissionDecision": "ask", "permissionDecisionReason": reason,
            }}
    if event == "PostToolUse":
        if msg := core.feedback("claude", session):
            return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": msg}}
    if event == "Stop":
        if reason := core.stop("claude", session, bool(data.get("stop_hook_active"))):
            return {"decision": "block", "reason": reason}
    return {}


def main():
    core.serve(dispatch)
