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
sys.path.insert(0, str(ROOT / ".arch"))
from arch_config import compile_globs, load, matches_any
from arch_check import Checker, LANG_BY_EXT
import uml_guard
import uml_review

CHECK = ["python", ".arch/arch_check.py"]
TEST = re.compile(r"(^|/)tests?/|_test\.go$|(^|/)test_[^/]*\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$|(^|/)tests\.rs$")
PROTECTED = re.compile(
    r"^(\.arch/|\.github/|\.gitlab-ci\.yml$|\.agents/hooks\.json$|\.codex/hooks\.json$|"
    r"\.claude/settings\.json$|\.(?:agents|claude)/skills/implement-feature/)|"
    r"(^|/)((AGENTS|CLAUDE|GEMINI)\.md|CODEOWNERS|Makefile|justfile|\.?clippy\.toml|"
    r"\.golangci\.ya?ml|\.importlinter|\.clang-tidy|\.?ruff\.toml|\.dependency-cruiser\.c?js|"
    r"eslint\.config\.\w+|\.eslintrc(\.\w+)?)$", re.IGNORECASE)


def config():
    policy = load(ROOT / ".arch")
    return {**policy["gate"], **policy["protection"]}


def git(*args):
    try:
        result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def protected(rel, cfg):
    if PROTECTED.search(rel) or matches_any(compile_globs(cfg["additional_paths"]), rel):
        return not cfg["allow_protected_changes"]
    return bool(cfg["committed_tests"] and TEST.search(rel)
                and git("cat-file", "-e", "HEAD:./" + rel) is not None)


def protect(paths, cwd):
    try:
        policy = load(ROOT / ".arch")
        cfg = policy["protection"]
        checker = Checker(ROOT, policy)
    except (OSError, ValueError):
        checker = None
        # Keep default path protection. Stop reports the configuration error.
        cfg = {"allow_protected_changes": False, "committed_tests": True, "additional_paths": []}
    for path in paths:
        try:
            rel = (Path(cwd or ROOT) / path).resolve().relative_to(ROOT).as_posix()
        except (ValueError, OSError):
            continue
        if protected(rel, cfg):
            return f"{rel} 是受保护的配置或已提交的测试。请先说明修改理由，交由维护者确认。"
        try:
            if checker and (reason := uml_guard.edit_guard(checker, rel)):
                return reason
        except (OSError, ValueError) as exc:
            return f"无法核对设计锁 {exc}"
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
    end = time.monotonic() + cfg["timeout"]
    for command in [CHECK, *cfg["commands"]]:
        remaining = end - time.monotonic()
        if remaining <= 0:
            problems.append("门禁总时限已到，部分命令未执行")
            break
        problem = run(command, remaining)
        if problem:
            problems.append(problem)
    if not problems and (ROOT / "architecture").is_dir():
        return uml_review.check(Checker(ROOT, load(ROOT / ".arch")), LANG_BY_EXT)
    return "\n\n".join(problems)


def stop(host, session, continuing):
    path = state_path(host, session, "stop")
    count = int(path.read_text(encoding="utf-8")) if continuing and path.exists() else 0
    try:
        cfg = config()
        problem, limit = gate(cfg), cfg["max_retries"]
    except (OSError, ValueError) as exc:
        problem, limit = f"无法执行项目检查：{exc}", 1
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
