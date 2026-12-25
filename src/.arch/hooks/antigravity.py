"""Antigravity hooks.json adapter."""
import core


def _paths(args):
    if isinstance(args, dict):
        for k, v in args.items():
            if k.lower().replace("_", "") in ("path", "file", "target", "filepath", "targetfile", "targetpath"):
                if isinstance(v, str):
                    yield v
            elif isinstance(v, (dict, list)):
                yield from _paths(v)
    elif isinstance(args, list):
        for item in args:
            yield from _paths(item)


def dispatch(data):
    event = data["hookEventName"]
    session = data.get("conversationId", "default")
    child = data.get("rootConversationId") and data["rootConversationId"] != session
    if event == "PreToolUse":
        if reason := core.protect(_paths(data["toolCall"]["args"]), data.get("cwd")):
            return {"decision": "force_ask", "reason": reason}
    if event == "PreInvocation" and data.get("invocationNum", 0) > 0:
        if msg := core.feedback("antigravity", session):
            return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}
    if event == "Stop" and not child and data.get("terminationReason") == "NO_TOOL_CALL":
        if reason := core.stop("antigravity", session, bool(data.get("continuationActive")),
                               data.get("lastUserInput", "")):
            return {"decision": "continue", "reason": reason}
    return {}


def main():
    core.serve(dispatch)
