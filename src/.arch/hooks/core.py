"""Shared hook policy for Antigravity, Codex and Claude Code."""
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
import arch_check
import uml

CHECK = ["python", ".arch/arch_check.py"]
TEST_RE = re.compile(r"(^|/)tests(/|\.rs$)|_test\.rs$")
PROTECTED_RE = re.compile(
    r"^(\.arch/|\.github/|\.gitlab-ci\.yml$|\.agents/hooks\.json$|\.codex/hooks\.json$|"
    r"\.claude/settings\.json$|\.(?:agents|claude)/skills/implement-feature/)|"
    r"(^|/)((AGENTS|CLAUDE|GEMINI)\.md|CODEOWNERS|Makefile|justfile|\.?clippy\.toml|deny\.toml)$",
    re.IGNORECASE,
)


def _git(*args: str) -> bytes | None:
    try:
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _is_protected(rel: str, prot: dict) -> bool:
    extra = arch_check.compile_globs(prot["additional_paths"])
    if PROTECTED_RE.search(rel) or arch_check.matches_any(extra, rel):
        return not prot["allow_protected_changes"]
    return bool(prot["committed_tests"] and TEST_RE.search(rel)
                and _git("cat-file", "-e", "HEAD:./" + rel) is not None)


def protect(paths, cwd) -> str:
    try:
        cfg = arch_check.load_config(ROOT / ".arch")
        prot, uml_req = cfg["protection"], cfg["uml"]["required"]
    except (OSError, ValueError):
        prot = {"allow_protected_changes": False, "committed_tests": True, "additional_paths": []}
        uml_req = False
    for raw in paths:
        try:
            rel = (Path(cwd or ROOT) / raw).resolve().relative_to(ROOT).as_posix()
        except (ValueError, OSError):
            continue
        if _is_protected(rel, prot):
            return f"{rel} 是受保护的配置或已提交测试。请先说明理由并交由维护者确认。"
        try:
            is_biz = bool((arch_check.classify(rel) or (None, None))[1])
            if reason := uml.edit_guard(ROOT, rel, uml_req, is_biz):
                return reason
        except (OSError, ValueError) as exc:
            return f"无法核对设计锁：{exc}"
    return ""


def _run(cmd: list[str], timeout: float) -> str:
    args = [sys.executable, "-X", "utf8", *cmd[1:]] if cmd[0] in ("python", "python3") else cmd
    try:
        r = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"{cmd[0]} 无法执行：{exc}"
    if r.returncode:
        return f"$ {' '.join(cmd)} (exit {r.returncode})\n{(r.stdout + r.stderr)[-2500:]}"
    return ""


def _state_path(host: str, session: str, name: str) -> Path:
    state = ROOT / ".arch/.state"
    state.mkdir(exist_ok=True)
    key = hashlib.sha256(str(session).encode()).hexdigest()[:20]
    return state / f"{host}-{key}-{name}"


def feedback(host: str, session: str) -> str:
    issue = _run([*CHECK, "--changed", "HEAD"], 15)
    path = _state_path(host, session, "feedback")
    if not issue:
        path.unlink(missing_ok=True)
        return ""
    digest = hashlib.sha256(issue.encode()).hexdigest()
    if path.exists() and path.read_text(encoding="utf-8") == digest:
        return ""
    path.write_text(digest, encoding="utf-8")
    return f"请按 .arch/ARCHITECTURE.md 修复以下架构违规：\n{issue}"


def _dirty_paths() -> list[str] | None:
    """Return all modified/untracked relative paths, or None if not a git repo."""
    raw = _git("status", "--porcelain", "-z", "--untracked-files=all")
    if raw is None:
        return None
    out, entries, i = [], raw.split(b"\0"), 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        out.append(os.fsdecode(entry[3:]))
        if b"R" in status or b"C" in status:
            if i < len(entries) and entries[i]:
                out.append(os.fsdecode(entries[i]))
            i += 1
    return out


def _has_rust_sources() -> bool:
    for d, dirs, fs in os.walk(ROOT):
        dirs[:] = [x for x in dirs if x not in arch_check.EXCLUDE_DIRS]
        if any(f.endswith(".rs") for f in fs):
            return True
    return False


def gate(cfg: dict) -> str:
    problems = []
    diff = _git("diff", "--no-renames", "--relative", "--name-only", "-z", "HEAD", "--", ".")
    if diff:
        touched = [os.fsdecode(p) for p in diff.split(b"\0") if p]
        blocked = [p for p in touched if _is_protected(p, cfg["protection"])]
        if blocked:
            problems.append("相对 HEAD 有受保护改动，请核对并交由维护者审核：" + ", ".join(blocked))

    dirty = _dirty_paths()
    if dirty is not None:
        if not dirty and not problems:
            return ""
        code_changed = any(p.endswith(".rs") or p.endswith("Cargo.toml") for p in dirty)
        diagram_changed = uml.DIAGRAM in dirty
        if not code_changed and not diagram_changed:
            return "\n\n".join(problems)
        if diagram_changed and not code_changed:
            file = uml.diagram_path(ROOT)
            locked = uml.baseline(ROOT, file)
            if locked and locked != uml.EDITING and (not file or locked != uml.digest(file)):
                problems.append(f"已锁定的 {uml.DIAGRAM} 被修改或删除，请恢复或确认后执行 --revise-design。")
            elif file:
                if err := _run([*CHECK, "--design"], min(cfg["gate"]["timeout"], 30)):
                    problems.append(err)
            return "\n\n".join(problems)
    elif not _has_rust_sources():
        file = uml.diagram_path(ROOT)
        locked = uml.baseline(ROOT, file)
        if locked and locked != uml.EDITING and (not file or locked != uml.digest(file)):
            problems.append(f"已锁定的 {uml.DIAGRAM} 被修改或删除，请恢复或确认后执行 --revise-design。")
        elif file:
            if err := _run([*CHECK, "--design"], min(cfg["gate"]["timeout"], 30)):
                problems.append(err)
        return "\n\n".join(problems)

    end = time.monotonic() + cfg["gate"]["timeout"]
    for cmd in [CHECK, *cfg["gate"]["commands"]]:
        remaining = end - time.monotonic()
        if remaining <= 0:
            problems.append("门禁超时，部分命令未执行")
            break
        if err := _run(cmd, remaining):
            problems.append(err)
    return "\n\n".join(problems)


def stop(host: str, session: str, continuing: bool) -> str:
    path = _state_path(host, session, "stop")
    count = int(path.read_text(encoding="utf-8")) if continuing and path.exists() else 0
    try:
        cfg = arch_check.load_config(ROOT / ".arch")
        problem, limit = gate(cfg), cfg["gate"]["max_retries"]
    except (OSError, ValueError) as exc:
        problem, limit = f"无法执行项目检查：{exc}", 1
    if not problem or count >= limit:
        path.unlink(missing_ok=True)
        return ""
    path.write_text(str(count + 1), encoding="utf-8")
    return f"[Arch-Guard {count + 1}/{limit}] 检查未通过，请修复后重试或如实报告阻塞：\n{problem}"


def serve(dispatch) -> None:
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    print(json.dumps(dispatch(payload)))
