"""Antigravity native hooks.json protocol."""
import core


def paths(args):
    if isinstance(args, dict):
        for key, value in args.items():
            if key.lower().replace("_", "") in ("path", "file", "target", "filepath", "targetfile", "targetpath"):
                if isinstance(value, str):
                    yield value
            elif isinstance(value, (dict, list)):
                yield from paths(value)
    elif isinstance(args, list):
        for item in args:
            yield from paths(item)


def dispatch(data):
    event = data["hookEventName"]
    session = data.get("conversationId", "default")
    child = data.get("rootConversationId") and data["rootConversationId"] != session
    if child and event == "PostToolUse" and not data.get("error") and data["toolCall"]["name"] == "send_message":
        core.uml_review.receive(core.ROOT, session, data["toolCall"]["args"].get("Message"))
    if event == "PreToolUse":
        reason = core.protect(paths(data["toolCall"]["args"]), data.get("cwd"))
        if reason:
            return {"decision": "force_ask", "reason": reason}
    if event == "PreInvocation" and data.get("invocationNum", 0) > 0:
        message = core.feedback("antigravity", session)
        if message:
            return {"injectSteps": [{"systemMessage": {"systemMessage": message}}]}
    if event == "Stop" and not child and data.get("terminationReason") == "NO_TOOL_CALL":
        reason = core.stop("antigravity", session, data.get("continuationActive"))
        if reason:
            return {"decision": "continue", "reason": reason}
    return {}


def main():
    core.serve(dispatch)
