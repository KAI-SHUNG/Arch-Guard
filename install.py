#!/usr/bin/env python3
"""Initialize or upgrade Arch-Guard (Rust Workspace) in a target project. Python 3.11+."""
import argparse
import json
import sys
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("Arch-Guard 需要 Python 3.11+")
import tomllib

SOURCE = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SOURCE / ".arch"))
import arch_check

AGENTS = ("antigravity", "codex", "claude")
MANIFEST = ".arch/manifest.json"
BEGIN, END = "<!-- arch-guard:start -->", "<!-- arch-guard:end -->"
SKILL = "skills/implement-feature/SKILL.md"
MANAGED_CORE = ("arch_check.py", "uml.py", "spec_brief.py", "ARCHITECTURE.md", "UML.md", ".gitignore", "hooks/core.py")


def encode_json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def agent_instructions(existing: str) -> str:
    section = (SOURCE / "AGENTS.md").read_text(encoding="utf-8").strip()
    block = f"{BEGIN}\n{section}\n{END}"
    if BEGIN not in existing and END not in existing:
        return existing + ("\n\n" if existing else "") + block + "\n"
    if existing.count(BEGIN) != 1 or existing.count(END) != 1 or existing.index(BEGIN) > existing.index(END):
        raise ValueError("AGENTS.md 中的 Arch-Guard 区块标记不完整或重复")
    return existing.partition(BEGIN)[0] + block + existing.partition(END)[2]


def hook_command(agent: str) -> str:
    return (
        'python -I -B -X utf8 -c "from pathlib import Path;import sys;'
        "p=Path.cwd();r=next(d for d in (p,*p.parents) if (d/'.arch/manifest.json').is_file());"
        "sys.path.insert(0,str(r/'.arch/hooks'));"
        f'import {agent} as adapter;adapter.main()"'
    )


def register_hooks(agent: str, settings: dict, old_command: str | None) -> None:
    cmd = hook_command(agent)
    ag = agent == "antigravity"
    matcher = {
        "antigravity": "^(write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content)$",
        "codex": "^apply_patch$",
        "claude": "^(Write|Edit|MultiEdit|NotebookEdit)$",
    }[agent]
    hooks = settings.setdefault("arch-guard" if ag else "hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f"{agent} 的钩子配置应为对象")
    # Remove obsolete SubagentStop/send_message handlers from earlier versions.
    known = {old_command or cmd, cmd}
    for stale in ("SubagentStop", "PostToolUse") if not ag else ("PostToolUse",):
        if stale in hooks and isinstance(hooks[stale], list):
            if stale == "PostToolUse" and not ag:
                continue
            cleaned = []
            for group in hooks[stale]:
                hs = [h for h in group.get("hooks", [group]) if h.get("command") not in known]
                if hs:
                    cleaned.append(dict(group, hooks=hs) if "hooks" in group else hs[0])
            if cleaned:
                hooks[stale] = cleaned
            else:
                hooks.pop(stale, None)

    events = [
        ("PreToolUse", matcher, 10),
        ("PreInvocation" if ag else "PostToolUse", matcher, 20),
        ("Stop", "", 600),
    ]
    for event, pattern, timeout in events:
        groups = hooks.setdefault(event, [])
        if not isinstance(groups, list):
            raise ValueError(f"{agent} 的 {event} 配置应为数组")
        command = {"type": "command", "command": cmd, "timeout": timeout}
        entry = command if (ag and event in ("PreInvocation", "Stop")) else (
            {"matcher": pattern, "hooks": [command]} if pattern else {"hooks": [command]}
        )
        for group in groups:
            handlers = group.get("hooks", [group])
            own = next((h for h in handlers if h.get("command") in known), None)
            if own:
                own.update(command)
                if len(handlers) == 1 and "matcher" in entry:
                    group["matcher"] = pattern
                break
        else:
            groups.append(entry)


class Installer:
    def __init__(self, target: Path):
        self.target = target.resolve()
        self.changes: dict[Path, str] = {}
        self.removals: list[Path] = []
        self.managed: list[str] = []
        self.previous = self.settings(MANIFEST)
        if self.path(MANIFEST).exists() and self.previous.get("format") != 1:
            raise ValueError("无法识别已有的 .arch/manifest.json")

    def path(self, rel: str) -> Path:
        p = self.target / rel
        if p.resolve() != p or (p.exists() and not p.is_file()):
            raise ValueError(f"安装位置不是普通文件或包含链接：{p}")
        return p

    def read(self, rel: str) -> str:
        f = self.path(rel)
        return f.read_bytes().decode("utf-8") if f.exists() else ""

    def settings(self, rel: str) -> dict:
        if not self.path(rel).exists():
            return {}
        try:
            value = json.loads(self.read(rel).removeprefix("\ufeff"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{rel} 不是有效 JSON，保留原文件：{exc}") from exc
        if not isinstance(value, dict):
            raise ValueError(f"{rel} 必须是 JSON 对象")
        return value

    def plan(self, rel: str, content: str) -> None:
        if self.read(rel) != content:
            self.changes[self.path(rel)] = content

    def manage(self, rel: str, source: str | None = None) -> None:
        content = (SOURCE / (source or rel)).read_text(encoding="utf-8")
        if (self.path(rel).exists() and rel not in self.previous.get("managed", [])
                and self.read(rel) != content):
            raise ValueError(f"已有同名文件，未覆盖：{rel}")
        self.managed.append(rel)
        self.plan(rel, content)

    def project_config(self, uml_required: bool) -> None:
        rel = ".arch/config.toml"
        if self.path(rel).exists():
            content = self.read(rel)
            if uml_required:
                raw = tomllib.loads(content.lstrip("\ufeff"))
                if not raw.get("uml", {}).get("required", False):
                    if "uml" in raw:
                        raise ValueError("请在现有 .arch/config.toml 中将 [uml] required 设为 true")
                    content = content.rstrip() + "\n\n[uml]\nrequired = true\n"
        else:
            content = (SOURCE / rel).read_text(encoding="utf-8")
            if uml_required:
                content = content.replace("required = false", "required = true", 1)
        # Validate config before writing anything.
        arch_check.parse_config(content, rel)
        self.plan(rel, content)

    def add_agent(self, agent: str) -> None:
        if agent == "claude":
            existing = self.read("CLAUDE.md")
            if not any(s.strip() in ("@AGENTS.md", "@./AGENTS.md") for s in existing.splitlines()):
                self.plan("CLAUDE.md", existing + ("\n\n" if existing else "") + "@AGENTS.md\n")
        self.manage(f".arch/hooks/{agent}.py")
        cfg_rel = {"antigravity": ".agents/hooks.json", "codex": ".codex/hooks.json",
                   "claude": ".claude/settings.json"}[agent]
        data = self.settings(cfg_rel)
        before = encode_json(data)
        register_hooks(agent, data, self.previous.get("commands", {}).get(agent))
        if encode_json(data) != before:
            self.plan(cfg_rel, encode_json(data))

    def prepare(self, requested: list[str] | None, uml_required: bool = False) -> None:
        enabled = set(self.previous.get("agents", []))
        enabled.update(requested or (() if enabled else AGENTS))
        if not enabled.issubset(AGENTS):
            raise ValueError("manifest 包含未知客户端")
        self.plan("AGENTS.md", agent_instructions(self.read("AGENTS.md")))
        self.project_config(uml_required)
        for name in MANAGED_CORE:
            self.manage(".arch/" + name)
        if enabled & {"codex", "antigravity"}:
            self.manage(".agents/" + SKILL, SKILL)
        if "claude" in enabled:
            self.manage(".claude/" + SKILL, SKILL)
        for agent in sorted(enabled):
            self.add_agent(agent)
        # Clean up obsolete files previously managed by older Arch-Guard versions.
        for old in self.previous.get("managed", []):
            if old not in self.managed and self.path(old).exists():
                self.removals.append(self.path(old))
        self.plan(MANIFEST, encode_json({
            "format": 1, "version": "0.5.0", "agents": sorted(enabled),
            "managed": self.managed,
            "commands": {a: hook_command(a) for a in sorted(enabled)},
        }))

    def apply(self) -> None:
        for file, content in self.changes.items():
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content.encode("utf-8"))
            print(file.relative_to(self.target))
        for file in self.removals:
            file.unlink(missing_ok=True)
            print(f"removed {file.relative_to(self.target)}")
        print(f"Arch-Guard: {len(self.changes)} updated, {len(self.removals)} removed in {self.target}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "upgrade"])
    parser.add_argument("target", nargs="?", type=Path, default=Path.cwd())
    parser.add_argument("--agent", action="append", choices=AGENTS, help="可重复指定多个客户端")
    parser.add_argument("--uml", action="store_true", help="要求编写 modules/ 代码前先创建 architecture/components.mmd")
    args = parser.parse_args()
    try:
        inst = Installer(args.target)
        if args.action == "upgrade" and not inst.previous:
            parser.error("目标尚未安装 Arch-Guard，请先执行 init")
        inst.prepare(args.agent, args.uml)
        inst.apply()
    except (OSError, ValueError, TypeError, tomllib.TOMLDecodeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
