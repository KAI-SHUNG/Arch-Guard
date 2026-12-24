"""Claude Code settings.json hooks for file edits and turn completion."""
import core


def dispatch(data):
    event = data["hook_event_name"]
    if event == "SubagentStop":
        core.uml_review.receive(core.ROOT, data.get("agent_id"), data.get("last_assistant_message"))
    session = data.get("session_id", "default")
    if event == "PreToolUse":
        args = data["tool_input"]
        path = args.get("file_path") or args.get("notebook_path")
        reason = core.protect([path] if path else [], data.get("cwd"))
        if reason:
            return {"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "ask",
                                           "permissionDecisionReason": reason}}
    if event == "PostToolUse":
        message = core.feedback("claude", session)
        if message:
            return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": message}}
    if event == "Stop":
        reason = core.stop("claude", session, data.get("stop_hook_active"))
        if reason:
            return {"decision": "block", "reason": reason}
    return {}


def main():
    core.serve(dispatch)
