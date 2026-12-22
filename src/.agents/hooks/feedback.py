#!/usr/bin/env python3
"""PreInvocation：每次模型调用前，对改动文件跑一次快速架构检查；有新问题就注入系统消息。

去抖：同样的检查结果只注入一次（按输出哈希记录在 scratch/.arch_feedback.json）。
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import REPO, read_state, state_file  # noqa: E402


def main() -> None:
    inp = json.load(sys.stdin)
    if inp.get("invocationNum", 0) == 0:      # 回合开始时尚无本回合的改动
        print("{}")
        return
    try:
        r = subprocess.run([sys.executable, "tools/arch_check.py", "--changed", "HEAD"],
                           cwd=REPO, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        print("{}")
        return
    sf = state_file(inp, ".arch_feedback.json")
    state = read_state(sf)
    conv = inp.get("conversationId", "default")
    if r.returncode != 1:
        state.pop(conv, None)
        sf.write_text(json.dumps(state), encoding="utf-8")
        print("{}")
        return
    digest = hashlib.sha1(r.stdout.encode()).hexdigest()
    if state.get(conv) == digest:
        print("{}")
        return
    state[conv] = digest
    sf.write_text(json.dumps(state), encoding="utf-8")
    msg = ("[架构守卫] 你刚才的改动违反了 docs/ARCHITECTURE.md。立即修复，再继续其他工作；"
           "禁止修改规则、检查器或添加抑制注释来绕过：\n" + r.stdout[-3500:])
    print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
