"""钩子公共部分：仓库根、受保护路径、git 工具、状态文件。"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]          # <repo>/.agents/hooks/_common.py
GATE_CFG = REPO / ".agents" / "gate.json"

# Agent 不得自行修改的文件：规则、检查器、lint 配置、CI。改动需人类批准。
PROTECTED = [re.compile(p) for p in [
    r"(^|/)architecture\.toml$",
    r"(^|/)(AGENTS|GEMINI)\.md$",
    r"^docs/ARCHITECTURE\.md$",
    r"^\.agents/",
    r"^tools/arch_check\.py$",
    r"(^|/)(clippy\.toml|\.clippy\.toml|\.golangci\.ya?ml|\.importlinter|\.clang-tidy|ruff\.toml|\.ruff\.toml)$",
    r"(^|/)(\.dependency-cruiser\.c?js|eslint\.config\.\w+|\.eslintrc(\.\w+)?)$",
    r"^\.github/", r"^\.gitlab-ci\.yml$", r"(^|/)CODEOWNERS$", r"(^|/)(Makefile|justfile)$",
]]
TEST_FILE = re.compile(r"(^|/)tests?/|_test\.go$|(^|/)test_[^/]*\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$|(^|/)tests\.rs$")


def load_gate_cfg() -> dict:
    defaults = {"commands": [["python", "tools/arch_check.py"]], "max_retries": 3,
                "allow_protected_changes": False, "protect_committed_tests": True}
    try:
        return {**defaults, **json.loads(GATE_CFG.read_text(encoding="utf-8"))}
    except (OSError, json.JSONDecodeError):
        return defaults


def to_rel(path: str) -> str | None:
    """把工具参数里的路径转成仓库相对路径（/ 分隔）；仓库外返回 None。"""
    p = Path(path)
    if not p.is_absolute():
        p = REPO / p
    try:
        rel = p.resolve().relative_to(REPO.resolve())
    except (ValueError, OSError):
        return None
    return rel.as_posix()


def is_protected(rel: str) -> bool:
    return any(r.search(rel) for r in PROTECTED)


def git(*args: str) -> str | None:
    try:
        r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def is_committed(rel: str) -> bool:
    return git("ls-files", "--error-unmatch", rel) is not None


def changed_files() -> list[str] | None:
    """返回相对 HEAD 的改动/新增文件列表；若非 git 仓库返回 None。"""
    out = git("status", "--porcelain", "--untracked-files=all")
    if out is None:
        return None
    return [line[3:].split(" -> ")[-1].strip('"') for line in out.splitlines() if len(line) > 3]


def state_file(inp: dict, name: str) -> Path:
    base = Path(inp.get("artifactDirectoryPath") or REPO / ".agents" / "hooks" / ".state") / "scratch"
    base.mkdir(parents=True, exist_ok=True)
    return base / name


def read_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
