#!/usr/bin/env python3
"""Initialize or upgrade the Arch-Guard files in a project. Python 3.11+."""
import argparse
import json
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parent / "src"
AGENTS = ("antigravity", "codex", "claude")
MANIFEST = ".arch/manifest.json"
BEGIN, END = "<!-- arch-guard:start -->", "<!-- arch-guard:end -->"
SKILL = "skills/implement-feature/SKILL.md"


def encode_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def agent_instructions(existing):
    section = (SOURCE / "AGENTS.md").read_text(encoding="utf-8").strip()
    block = f"{BEGIN}\n{section}\n{END}"
    if BEGIN not in existing and END not in existing:
        return existing + ("\n\n" if existing else "") + block + "\n"
    if existing.count(BEGIN) != 1 or existing.count(END) != 1 or existing.index(BEGIN) > existing.index(END):
        raise ValueError("AGENTS.md 中的 Arch-Guard 区块标记不完整或重复")
    return existing.partition(BEGIN)[0] + block + existing.partition(END)[2]


def hook_command(agent):
    # Hooks can start in the project, .agents/, or a nested working directory.
    # Use Python to locate the entry point without shell-specific path expansion.
    return ('python -I -B -X utf8 -c "from pathlib import Path;import sys;'
            "p=Path.cwd();r=next(d for d in (p,*p.parents) if (d/'.arch/manifest.json').is_file());"
            "sys.path.insert(0,str(r/'.arch/hooks'));"
            f'import {agent} as adapter;adapter.main()"')


def register_hooks(agent, settings, old_command):
    cmd = hook_command(agent)
    ag = agent == "antigravity"
    matcher = {"antigravity": "^(write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content)$",
               "codex": "^apply_patch$", "claude": "^(Write|Edit|MultiEdit|NotebookEdit)$"}[agent]
    hooks = settings.setdefault("arch-guard" if ag else "hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f"{agent} 的钩子配置应为对象")
    events = [("PreToolUse", matcher, 10), ("PreInvocation" if ag else "PostToolUse", matcher, 20),
              ("Stop", "", 600)]
    for event, pattern, timeout in events:
        groups = hooks.setdefault(event, [])
        if not isinstance(groups, list):
            raise ValueError(f"{agent} 的 {event} 配置应为数组")
        command = {"type": "command", "command": cmd, "timeout": timeout}
        if ag and event != "PreToolUse":
            entry = command
        else:
            entry = {"hooks": [command]}
            if pattern:
                entry["matcher"] = pattern
        for group in groups:
            handlers = group.get("hooks", [group])
            own = next((h for h in handlers if h.get("command") in {old_command or cmd, cmd}), None)
            if own:
                own.update(command)
                if len(handlers) == 1 and "matcher" in entry:
                    group["matcher"] = pattern
                break
        else:
            groups.append(entry)


class Installer:
    def __init__(self, target):
        self.target = target.resolve()
        self.changes = {}
        self.managed = []
        self.previous = self.settings(MANIFEST)
        if self.path(MANIFEST).exists() and self.previous.get("format") != 1:
            raise ValueError("无法识别已有的 .arch/manifest.json")

    def path(self, rel):
        path = self.target / rel
        if path.resolve() != path or (path.exists() and not path.is_file()):
            raise ValueError(f"安装位置不是普通文件或路径包含链接：{path}")
        return path

    def read(self, rel):
        file = self.path(rel)
        return file.read_bytes().decode("utf-8") if file.exists() else ""

    def settings(self, rel):
        if not self.path(rel).exists():
            return {}
        try:
            value = json.loads(self.read(rel).removeprefix("\ufeff"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{rel} 不是有效 JSON，保留原文件：{exc}") from exc
        if not isinstance(value, dict):
            raise ValueError(f"{rel} 必须是 JSON 对象")
        return value

    def plan(self, rel, content):
        if self.read(rel) != content:
            self.changes[self.path(rel)] = content

    def manage(self, rel, source=None):
        content = (SOURCE / (source or rel)).read_text(encoding="utf-8")
        if (self.path(rel).exists() and rel not in self.previous.get("managed", [])
                and self.read(rel) != content):
            raise ValueError(f"已有同名文件，未覆盖：{rel}")
        self.managed.append(rel)
        self.plan(rel, content)

    def add_agent(self, agent):
        if agent == "claude":
            existing = self.read("CLAUDE.md")
            if not any(s.strip() in ("@AGENTS.md", "@./AGENTS.md") for s in existing.splitlines()):
                self.plan("CLAUDE.md", existing + ("\n\n" if existing else "") + "@AGENTS.md\n")
        self.manage(f".arch/hooks/{agent}.py")
        config = {"antigravity": ".agents/hooks.json", "codex": ".codex/hooks.json",
                  "claude": ".claude/settings.json"}[agent]
        data = self.settings(config)
        before = encode_json(data)
        register_hooks(agent, data, self.previous.get("commands", {}).get(agent))
        if encode_json(data) != before:
            self.plan(config, encode_json(data))

    def prepare(self, requested):
        enabled = set(self.previous.get("agents", []))
        enabled.update(requested or (() if enabled else AGENTS))
        if not enabled.issubset(AGENTS):
            raise ValueError("manifest 包含未知客户端")
        self.plan("AGENTS.md", agent_instructions(self.read("AGENTS.md")))
        for name in ("architecture.toml", "gate.json"):
            rel = f".arch/{name}"
            if not self.path(rel).exists():
                self.plan(rel, (SOURCE / rel).read_text(encoding="utf-8"))
        for name in ("arch_check.py", "ARCHITECTURE.md", ".gitignore", "hooks/core.py"):
            self.manage(".arch/" + name)
        if enabled & {"codex", "antigravity"}:
            self.manage(".agents/" + SKILL, SKILL)
        if "claude" in enabled:
            self.manage(".claude/" + SKILL, SKILL)
        for agent in sorted(enabled):
            self.add_agent(agent)
        self.plan(MANIFEST, encode_json({
            "format": 1, "version": "0.1.0", "agents": sorted(enabled),
            "managed": self.managed,
            "commands": {a: hook_command(a) for a in sorted(enabled)},
        }))

    def apply(self):
        for file, content in self.changes.items():
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content.encode("utf-8"))
            print(file.relative_to(self.target))
        print(f"Arch-Guard: {len(self.changes)} file(s) updated in {self.target}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "upgrade"])
    parser.add_argument("target", nargs="?", type=Path, default=Path.cwd())
    parser.add_argument("--agent", action="append", choices=AGENTS, help="repeat to select multiple clients")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Arch-Guard 需要 Python 3.11+")
    try:
        install = Installer(args.target)
        if args.action == "upgrade" and not install.previous:
            parser.error("目标还没有安装 Arch-Guard，请先执行 init")
        install.prepare(args.agent)
        install.apply()
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
