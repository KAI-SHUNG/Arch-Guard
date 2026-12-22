#!/usr/bin/env python3
"""Stop：Agent 想结束时运行门禁。不通过 → 驳回结束并把错误交还给 Agent（最多 max_retries 次）。

门禁内容：
  1. 受保护文件是否被改（含通过 shell 改的）
  2. .agents/gate.json 中的命令（默认 arch_check；建议加上 lint 和单元测试）
"""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import REPO, changed_files, is_protected, load_gate_cfg, read_state, state_file  # noqa: E402


def run_gate(cfg: dict) -> list[str]:
    problems = []
    changed = changed_files()
    if changed == []:
        return []
    if changed and not cfg["allow_protected_changes"]:
        touched = [f for f in changed if is_protected(f)]
        if touched:
            problems.append("受保护文件被修改（需人类批准，否则请用 git restore 恢复）：" + ", ".join(touched))
    for cmd in cfg["commands"]:
        real_cmd = [sys.executable, *cmd[1:]] if cmd and cmd[0] in ("python", "python3") else cmd
        try:
            r = subprocess.run(real_cmd, cwd=REPO, capture_output=True, text=True, timeout=540)
        except (OSError, subprocess.TimeoutExpired) as e:
            problems.append(f"$ {' '.join(cmd)}\n无法运行：{e}")
            continue
        if r.returncode != 0:
            problems.append(f"$ {' '.join(cmd)}  (exit {r.returncode})\n{(r.stdout + r.stderr)[-2500:]}")
    return problems


def main() -> None:
    inp = json.load(sys.stdin)
    if inp.get("terminationReason") != "NO_TOOL_CALL":       # 用户取消/出错/超预算时不拦
        print("{}")
        return
    cfg = load_gate_cfg()
    sf = state_file(inp, ".arch_gate.json")
    state = read_state(sf)
    conv = inp.get("conversationId", "default")
    count = state.get(conv, 0) if inp.get("continuationActive") else 0
    problems = run_gate(cfg)
    if not problems or count >= cfg["max_retries"]:
        state.pop(conv, None)
        sf.write_text(json.dumps(state), encoding="utf-8")
        print("{}")
        return
    state[conv] = count + 1
    sf.write_text(json.dumps(state), encoding="utf-8")
    reason = (f"[完成门禁 第 {count + 1}/{cfg['max_retries']} 次] 检查未通过，不能结束。"
              "修复下列问题；禁止修改规则、检查器、既有测试或添加抑制注释。"
              "若确实无法修复，停止并向用户说明原因：\n\n" + "\n\n".join(problems))
    print(json.dumps({"decision": "continue", "reason": reason}, ensure_ascii=False))


if __name__ == "__main__":
    main()
