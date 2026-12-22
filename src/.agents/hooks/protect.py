#!/usr/bin/env python3
"""PreToolUse：阻止 Agent 通过“修改规则/检查器/已提交的测试”来“通过检查”。

命中受保护路径 → force_ask（每次都要人类确认）；否则不表态。
挂在文件编辑类工具上（见 hooks.json 的 matcher）。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import TEST_FILE, is_committed, is_protected, load_gate_cfg, to_rel  # noqa: E402

PATH_KEYS = ("path", "file", "target")


def candidate_paths(args) -> list[str]:
    found = []
    if isinstance(args, dict):
        for k, v in args.items():
            if isinstance(v, str) and any(x in k.lower() for x in PATH_KEYS):
                found.append(v)
            elif isinstance(v, (dict, list)):
                found += candidate_paths(v)
    elif isinstance(args, list):
        for v in args:
            found += candidate_paths(v)
    return found


def main() -> None:
    inp = json.load(sys.stdin)
    call = inp.get("toolCall", {})
    if (Path(__file__).parent / "DEBUG").exists():          # 用于确认真实工具名与参数名
        with open(Path(__file__).parent / "seen_tools.log", "a", encoding="utf-8") as f:
            f.write(json.dumps({"name": call.get("name"), "argKeys": list(call.get("args", {}))}) + "\n")
    cfg = load_gate_cfg()
    for raw in candidate_paths(call.get("args", {})):
        rel = to_rel(raw)
        if rel is None:
            continue
        if is_protected(rel):
            reason = f"`{rel}` 是受保护的架构规则/检查配置。Agent 不得为通过检查而修改它；如确需修改，请说明理由并等待人类批准。"
            print(json.dumps({"decision": "force_ask", "reason": reason}, ensure_ascii=False))
            return
        if cfg["protect_committed_tests"] and TEST_FILE.search(rel) and is_committed(rel):
            reason = f"`{rel}` 是已提交的测试。禁止为了让实现通过而修改既有测试；若测试本身有误，请说明并等待批准。"
            print(json.dumps({"decision": "force_ask", "reason": reason}, ensure_ascii=False))
            return
    print("{}")


if __name__ == "__main__":
    main()
