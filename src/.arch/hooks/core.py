"""Shared policy for the three host protocols. All paths are project-relative."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECK = ["python", ".arch/arch_check.py"]
TEST = re.compile(r"(^|/)tests?/|_test\.go$|(^|/)test_[^/]*\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$|(^|/)tests\.rs$")
PROTECTED = re.compile(
    r"^(\.arch/|\.github/|\.gitlab-ci\.yml$|\.agents/hooks\.json$|\.codex/hooks\.json$|"
    r"\.claude/settings\.json$|\.(?:agents|claude)/skills/implement-feature/)|"
    r"(^|/)((AGENTS|CLAUDE|GEMINI)\.md|CODEOWNERS|Makefile|justfile|\.?clippy\.toml|"
    r"\.golangci\.ya?ml|\.importlinter|\.clang-tidy|\.?ruff\.toml|\.dependency-cruiser\.c?js|"
    r"eslint\.config\.\w+|\.eslintrc(\.\w+)?)$", re.IGNORECASE)


def config():
    path = ROOT / ".arch/gate.json"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("gate.json 必须是对象")
    cfg = dict(commands=[CHECK], max_retries=3, allow_protected_changes=False, protect_committed_tests=True)
    cfg.update(data)
    commands = cfg["commands"]
    if not isinstance(commands, list) or not commands or not all(
        isinstance(cmd, list) and cmd and all(isinstance(a, str) and a for a in cmd) for cmd in commands
    ):
        raise ValueError("gate.json 的 commands 需要非空的命令参数数组")
    if type(cfg["max_retries"]) is not int or cfg["max_retries"] < 1:
        raise ValueError("gate.json 的 max_retries 应为正整数")
    if any(type(cfg[k]) is not bool for k in ("allow_protected_changes", "protect_committed_tests")):
        raise ValueError("gate.json 的保护开关必须是布尔值")
    return cfg


def git(*args):
    try:
        result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def protected(rel, cfg):
    if PROTECTED.search(rel):
        return not cfg["allow_protected_changes"]
    return bool(cfg["protect_committed_tests"] and TEST.search(rel)
                and git("cat-file", "-e", "HEAD:./" + rel) is not None)


def protect(paths, cwd):
    try:
        cfg = config()
    except (OSError, ValueError):
        # Keep default path protection. Stop reports the configuration error.
        cfg = {"allow_protected_changes": False, "protect_committed_tests": True}
    for path in paths:
        try:
            rel = (Path(cwd or ROOT) / path).resolve().relative_to(ROOT).as_posix()
        except (ValueError, OSError):
            continue
        if protected(rel, cfg):
            return f"{rel} 是受保护的配置或已提交的测试。请先说明修改理由，交由维护者确认。"
    return ""


def run(cmd, timeout):
    args = [sys.executable, "-X", "utf8", *cmd[1:]] if cmd[0] in ("python", "python3") else cmd
    try:
        result = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=timeout,
                                encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"{cmd[0]} 无法执行：{exc}"
    if result.returncode:
        return f"$ {' '.join(cmd)} (exit {result.returncode})\n{(result.stdout + result.stderr)[-2500:]}"
    return ""


def state_path(host, session, name):
    state = ROOT / ".arch/.state"
    state.mkdir(exist_ok=True)
    key = hashlib.sha256(str(session).encode()).hexdigest()[:20]
    return state / f"{host}-{key}-{name}"


def feedback(host, session):
    issue = run([*CHECK, "--changed", "HEAD"], 15)
    path = state_path(host, session, "feedback")
    if not issue:
        path.unlink(missing_ok=True)
        return ""
    digest = hashlib.sha256(issue.encode()).hexdigest()
    if path.exists() and path.read_text(encoding="utf-8") == digest:
        return ""
    path.write_text(digest, encoding="utf-8")
    return f"请按 .arch/ARCHITECTURE.md 核查以下检查结果。\n{issue}"


def gate(cfg):
    # An empty diff still requires a full gate. Include both sides of renames.
    diff = git("diff", "--no-renames", "--relative", "--name-only", "-z", "HEAD", "--", ".")
    problems = []
    if diff:
        touched = [os.fsdecode(p) for p in diff.split(b"\0") if p]
        blocked = [p for p in touched if protected(p, cfg)]
        if blocked:
            problems.append("相对 HEAD 有受保护的改动，请核对来源并交由维护者审核：" + ", ".join(blocked))
    end = time.monotonic() + 540
    for command in cfg["commands"]:
        remaining = end - time.monotonic()
        if remaining <= 0:
            problems.append("门禁总时限已到，部分命令未执行")
            break
        problem = run(command, remaining)
        if problem:
            problems.append(problem)
    return "\n\n".join(problems)


def stop(host, session, continuing):
    path = state_path(host, session, "stop")
    count = int(path.read_text(encoding="utf-8")) if continuing and path.exists() else 0
    try:
        cfg = config()
    except (OSError, ValueError) as exc:
        problem, limit = f".arch/gate.json 加载失败：{exc}", 1
    else:
        problem, limit = gate(cfg), cfg["max_retries"]
    if not problem or count >= limit:
        path.unlink(missing_ok=True)
        return ""
    path.write_text(str(count + 1), encoding="utf-8")
    return (f"[Arch-Guard {count + 1}/{limit}] 检查未通过。请修复本任务的问题或如实报告阻塞。"
            f"保留他人原有改动。\n{problem}")


def serve(dispatch):
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    reply = dispatch(payload)
    print(json.dumps(reply))
