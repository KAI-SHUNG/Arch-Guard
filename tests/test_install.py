"""Tests for install.py and the Antigravity / Codex / Claude hook adapters."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

INSTALL = Path(__file__).resolve().parents[1] / "install.py"


class ProjectCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "项目 with spaces"
        self.root.mkdir()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def read(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    def cli(self, action="init", *args, success=True):
        result = subprocess.run([sys.executable, str(INSTALL), action, str(self.root), *args],
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode == 0, success, result.stderr + result.stdout)
        return result

    def check(self, *args):
        return subprocess.run([sys.executable, ".arch/arch_check.py", *args],
                              env={**os.environ, "PYTHONIOENCODING": "gbk"},
                              cwd=self.root, capture_output=True, encoding="utf-8")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=t@example.invalid",
                        "-c", "core.hooksPath=unused-hooks", "-c", "commit.gpgsign=false", *args],
                       cwd=self.root, capture_output=True, check=True)

    def hook(self, host, event, payload):
        config = {"claude": ".claude/settings.json", "codex": ".codex/hooks.json",
                  "antigravity": ".agents/hooks.json"}[host]
        data = json.loads(self.read(config))
        if host == "antigravity":
            group = next(g[event][0] for g in data.values() if event in g)
            payload = dict(payload, hookEventName=event, conversationId="conv1")
        else:
            group = data["hooks"][event][0]
            payload = dict(payload, hook_event_name=event, session_id="sess1")
        if "matcher" in group:
            tool = payload.get("tool_name") or payload["toolCall"]["name"]
            self.assertRegex(tool, group["matcher"])
        handler = group["hooks"][0] if "hooks" in group else group
        cwd = self.root / (".agents" if host == "antigravity" else "modules/auth")
        cwd.mkdir(parents=True, exist_ok=True)
        args = shlex.split(handler["command"])
        self.assertIn(args[0], ("python", "python3"))
        r = subprocess.run([sys.executable, *args[1:]], input=json.dumps(dict(payload, cwd=str(self.root))),
                           capture_output=True, encoding="utf-8", cwd=cwd)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)


class Installation(ProjectCase):
    def test_clean_init_and_zero_bloat_files(self):
        self.cli()
        for rel in ("AGENTS.md", "CLAUDE.md", ".arch/ARCHITECTURE.md", ".arch/UML.md",
                    ".arch/arch_check.py", ".arch/uml.py", ".arch/config.toml", ".arch/manifest.json",
                    ".agents/skills/implement-feature/SKILL.md", ".claude/skills/implement-feature/SKILL.md"):
            self.assertTrue((self.root / rel).is_file(), rel)
        self.assertEqual(self.read("CLAUDE.md").strip(), "@AGENTS.md")
        for obsolete in (".git", "tools", "docs", ".arch/defaults.toml", ".arch/metrics.py",
                         ".arch/task_plan.py", ".arch/uml_types.py", ".arch/uml_review.py"):
            self.assertFalse((self.root / obsolete).exists(), obsolete)
        self.assertEqual(self.check().returncode, 0)

    def test_upgrade_preserves_user_files_and_cleans_obsolete_managed(self):
        self.write("AGENTS.md", "项目自有规则\n")
        self.write("CLAUDE.md", "Claude custom\n")
        self.cli()
        self.write(".arch/config.toml", "# custom\n[limits]\nfile_lines = 500\n")
        # Simulate an older version that managed obsolete files and SubagentStop hooks.
        self.write(".arch/metrics.py", "# old")
        manifest = json.loads(self.read(".arch/manifest.json"))
        manifest["managed"].append(".arch/metrics.py")
        self.write(".arch/manifest.json", json.dumps(manifest))
        codex_cfg = json.loads(self.read(".codex/hooks.json"))
        codex_cfg["hooks"]["SubagentStop"] = [{"hooks": [{"type": "command", "command": manifest["commands"]["codex"]}]}]
        self.write(".codex/hooks.json", json.dumps(codex_cfg))

        self.cli("upgrade")
        self.assertFalse((self.root / ".arch/metrics.py").exists())
        self.assertNotIn("SubagentStop", json.loads(self.read(".codex/hooks.json"))["hooks"])
        self.assertIn("file_lines = 500", self.read(".arch/config.toml"))
        self.assertTrue(self.read("AGENTS.md").startswith("项目自有规则"))
        self.assertEqual(self.read("CLAUDE.md").count("@AGENTS.md"), 1)

    def test_bad_config_or_json_aborts_before_writes(self):
        self.write(".claude/settings.json", "{broken")
        self.cli(success=False)
        self.assertFalse((self.root / ".arch").exists())
        (self.root / ".claude/settings.json").unlink()
        self.write(".arch/config.toml", "[unknown]\nx = 1\n")
        self.cli(success=False)
        self.assertFalse((self.root / "AGENTS.md").exists())

    def test_single_agent_and_upgrade_keeps_selection(self):
        self.cli("init", "--agent", "codex")
        self.cli("upgrade")
        self.assertTrue((self.root / ".codex/hooks.json").is_file())
        self.assertFalse((self.root / ".agents/hooks.json").exists())
        self.assertFalse((self.root / ".claude").exists())
        self.assertFalse((self.root / "CLAUDE.md").exists())

    def test_three_edit_feedback_and_stop_protocols(self):
        self.git("init")
        self.cli()
        self.write("tests/e2e_test.rs", "#[test] fn ok() {}")
        self.write(".arch/config.toml", "[gate]\nmax_retries = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "init")

        # PreToolUse protection on all three hosts
        ag = {"toolCall": {"name": "edit_file", "args": {"Path": "AGENTS.md"}}}
        self.assertEqual(self.hook("antigravity", "PreToolUse", ag)["decision"], "force_ask")
        cc = {"tool_name": "Edit", "tool_input": {"file_path": "tests/e2e_test.rs"}}
        self.assertEqual(self.hook("claude", "PreToolUse", cc)["hookSpecificOutput"]["permissionDecision"], "ask")
        patch = "*** Begin Patch\n*** Update File: .arch/config.toml\n*** End Patch"
        cx = {"tool_name": "apply_patch", "tool_input": {"command": patch}}
        self.assertEqual(self.hook("codex", "PreToolUse", cx)["hookSpecificOutput"]["permissionDecision"], "deny")
        cc["tool_input"]["file_path"] = "modules/auth/src/domain/user.rs"
        self.assertEqual(self.hook("claude", "PreToolUse", cc), {})

        # Feedback on violation + debounce
        self.write("modules/auth/src/domain/user.rs", "use std::fs;\n")
        ag_fb = self.hook("antigravity", "PreInvocation", {"invocationNum": 1})
        self.assertIn("Depend.ForbiddenImport", ag_fb["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertEqual(self.hook("antigravity", "PreInvocation", {"invocationNum": 2}), {})
        for host, tool in (("codex", "apply_patch"), ("claude", "Edit")):
            self.assertIn("Depend.ForbiddenImport", self.hook(host, "PostToolUse", {"tool_name": tool})["hookSpecificOutput"]["additionalContext"])

        # Stop gate + retry cap
        for host in ("antigravity", "claude", "codex"):
            ag_host = host == "antigravity"
            payload = {"terminationReason": "NO_TOOL_CALL"} if ag_host else {"stop_hook_active": False}
            reply = self.hook(host, "Stop", payload)
            self.assertEqual(reply["decision"], "continue" if ag_host else "block")
            self.assertIn("Depend.ForbiddenImport", reply["reason"])
            payload["continuationActive" if ag_host else "stop_hook_active"] = True
            self.assertNotIn("decision", self.hook(host, "Stop", payload))
