"""Run the public CLI and installed hook commands against disposable projects."""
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
        self.assertEqual(result.returncode == 0, success, result.stderr)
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
        cwd = self.root / (".agents" if host == "antigravity" else "src/nested")
        cwd.mkdir(parents=True, exist_ok=True)
        args = shlex.split(handler["command"])
        self.assertIn(args[0], ("python", "python3"))
        r = subprocess.run([sys.executable, *args[1:]], input=json.dumps(dict(payload, cwd=str(self.root))),
                           capture_output=True, encoding="utf-8", cwd=cwd,
                           env={**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)})
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)


class Installation(ProjectCase):
    def test_clean_install_and_relocated_checker(self):
        self.cli()
        for rel in ("AGENTS.md", ".arch/ARCHITECTURE.md", ".arch/manifest.json",
                    ".arch/config.toml", ".arch/defaults.toml",
                    ".agents/skills/implement-feature/SKILL.md", ".claude/skills/implement-feature/SKILL.md"):
            self.assertTrue((self.root / rel).is_file(), rel)
        self.assertEqual(self.read("CLAUDE.md").strip(), "@AGENTS.md")
        for rel in (".git", "tools", "docs", ".arch/architecture.toml", ".arch/gate.json"):
            self.assertFalse((self.root / rel).exists(), rel)
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.write("modules/auth/domain/user.py", "import sqlite3")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[D3]", result.stdout)

    def test_usecases_layouts_and_distinct_entry_points(self):
        self.cli()
        cases = {
            "modules/auth/usecases/login.py": "usecases",
            "src/shop/modules/auth/usecases/login.py": "usecases",
            "modules/auth/src/usecases/login.rs": "usecases",
            "modules/order/usecases.rs": "usecases",
            "internal/auth/internal/usecases/login.go": "usecases",
            "modules/auth/usecases/login.cpp": "usecases",
            "apps/server/main.py": "apps",
            "web/src/app/router.ts": "web_app",
        }
        for path, layer in cases.items():
            with self.subTest(path=path):
                self.write(path, "")
                result = self.check("--explain", path)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"层={layer} ", result.stdout)

    def test_usecases_dependency_rules_and_io_ban(self):
        self.cli()
        usecase = "modules/auth/usecases/login.py"
        self.write("modules/auth/domain/user.py", "class User: pass")
        self.write("kernel/ids.py", "UserId = int")
        self.write(usecase, "from ..domain.user import User\nfrom kernel.ids import UserId")
        self.write("modules/auth/api/handler.py", "from ..usecases import login")
        self.write("modules/auth/__init__.py", "from .usecases import login")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        self.write("modules/auth/infra/db.py", "")
        self.write("modules/billing/__init__.py", "")
        self.write("modules/auth/domain/user.py", "from ..usecases import login")
        self.write(usecase, "from ..infra import db\nimport modules.billing\nimport sqlite3")
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("[D1] domain → usecases", result.stdout)
        self.assertIn("[D1] usecases → infra", result.stdout)
        self.assertIn("[D2] modules/auth/usecases", result.stdout)
        self.assertIn("[D3] usecases", result.stdout)

    def test_repeat_install_and_upgrade_preserve_user_files(self):
        self.write("AGENTS.md", "项目规则\n")
        self.write("CLAUDE.md", "Claude rules\n")
        self.write(".agents/hooks.json", '{"mine":{"Stop":[]}}')
        custom = {"matcher": "Edit", "hooks": [{"type": "command", "command": "my-check"}]}
        self.write(".claude/settings.json", json.dumps({"theme": "dark", "hooks": {"PreToolUse": [custom]}}))
        self.cli()
        self.write(".arch/config.toml", "# My settings\n[gate]\nmax_retries = 1\n")
        initial = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.cli()
        self.cli("upgrade")
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, initial)
        self.assertTrue(self.read("AGENTS.md").startswith("项目规则"))
        self.assertIn("Claude rules", self.read("CLAUDE.md"))
        self.assertEqual(self.read("CLAUDE.md").count("@AGENTS.md"), 1)
        settings = json.loads(self.read(".claude/settings.json"))
        self.assertEqual(settings["theme"], "dark")
        self.assertIn(custom, settings["hooks"]["PreToolUse"])
        self.assertIn("mine", json.loads(self.read(".agents/hooks.json")))

    def test_bad_settings_abort_before_writing(self):
        self.write(".claude/settings.json", "{bad")
        self.assertIn(".claude/settings.json", self.cli(success=False).stderr)
        self.assertEqual(self.read(".claude/settings.json"), "{bad")
        self.assertFalse((self.root / ".arch").exists())

    def test_do_not_overwrite_unrelated_skill(self):
        skill = ".agents/skills/implement-feature/SKILL.md"
        self.write(skill, "my skill")
        self.assertIn(skill, self.cli(success=False).stderr)
        self.assertEqual(self.read(skill), "my skill")
        self.assertFalse((self.root / "AGENTS.md").exists())

    def test_single_host_then_upgrade(self):
        self.cli("init", "--agent", "codex")
        self.cli("upgrade")
        self.assertTrue((self.root / ".codex/hooks.json").is_file())
        self.assertFalse((self.root / ".agents/hooks.json").exists())
        self.assertFalse((self.root / ".claude").exists())
        self.assertFalse((self.root / "CLAUDE.md").exists())

    def test_shared_hook_group_does_not_duplicate_on_upgrade(self):
        self.cli()
        rel = ".codex/hooks.json"
        settings = json.loads(self.read(rel))
        group = settings["hooks"]["Stop"][0]
        group["hooks"].append({"type": "command", "command": "my-check"})
        self.write(rel, json.dumps(settings))
        self.cli("upgrade")
        self.assertEqual(json.loads(self.read(rel)), settings)

    def test_add_client_keeps_existing_agent_and_custom_gate_runs(self):
        self.cli("init", "--agent", "codex")
        self.cli("init", "--agent", "claude")
        self.write(".arch/config.toml", """[gate]
commands = [["python", "-c", "import sys; print('test failure'); sys.exit(1)"]]
""")
        for host in ("codex", "claude"):
            self.assertIn("test failure", self.hook(host, "Stop", {})["reason"])

    def test_unicode_changed_path(self):
        self.git("init")
        self.cli()
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.write("modules/auth/domain/用户.py", "import sqlite3")
        result = self.check("--changed", "HEAD")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("用户.py", result.stdout)

    def test_three_edit_protocols(self):
        self.cli()
        ag = {"toolCall": {"name": "edit_file", "args": {"Path": "AGENTS.md"}}}
        self.assertEqual(self.hook("antigravity", "PreToolUse", ag)["decision"], "force_ask")
        cc = {"tool_name": "Write", "tool_input": {"file_path": ".arch/config.toml"}}
        result = self.hook("claude", "PreToolUse", cc)["hookSpecificOutput"]
        self.assertEqual(result["permissionDecision"], "ask")
        patch = "*** Begin Patch\n*** Update File: a.py\n*** Move to: .codex/hooks.json\n*** End Patch"
        cx = {"tool_name": "apply_patch", "tool_input": {"command": patch}}
        result = self.hook("codex", "PreToolUse", cx)["hookSpecificOutput"]
        self.assertEqual(result["permissionDecision"], "deny")
        cc["tool_input"]["file_path"] = "modules/auth/domain/user.py"
        self.assertEqual(self.hook("claude", "PreToolUse", cc), {})

    def test_three_feedback_protocols(self):
        self.cli()
        self.write("modules/auth/domain/u.py", "import sqlite3")
        ag = self.hook("antigravity", "PreInvocation", {"invocationNum": 1})
        self.assertIn("D3", ag["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertEqual(self.hook("antigravity", "PreInvocation", {"invocationNum": 2}), {})
        for host, tool in (("codex", "apply_patch"), ("claude", "Edit")):
            reply = self.hook(host, "PostToolUse", {"tool_name": tool})
            self.assertIn("D3", reply["hookSpecificOutput"]["additionalContext"])

    def test_stop_checks_clean_tree_and_limits_retries(self):
        self.git("init")
        self.cli()
        self.write("modules/auth/domain/u.py", "import sqlite3")
        self.write(".arch/config.toml", "# My settings\n[gate]\nmax_retries = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        for host in ("antigravity", "claude", "codex"):
            ag = host == "antigravity"
            payload = {"terminationReason": "NO_TOOL_CALL"} if ag else {"stop_hook_active": False}
            reply = self.hook(host, "Stop", payload)
            self.assertEqual(reply["decision"], "continue" if ag else "block")
            self.assertIn("D3", reply["reason"])
            payload["continuationActive" if ag else "stop_hook_active"] = True
            self.assertNotIn("decision", self.hook(host, "Stop", payload))
        self.assertEqual(self.hook("antigravity", "Stop", {"terminationReason": "USER_CANCELED"}), {})

    def test_stop_catches_tracked_test_edits_and_invalid_gate(self):
        self.git("init")
        self.cli()
        self.write("tests/test_user.py", "assert True")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.assertEqual(self.hook("codex", "Stop", {}), {})
        self.write("tests/test_user.py", "pass")
        self.assertIn("test_user.py", self.hook("codex", "Stop", {})["reason"])
        self.write(".arch/config.toml", "{broken")
        self.assertIn("config.toml", self.hook("claude", "Stop", {})["reason"])
        event = {"tool_name": "Edit", "tool_input": {"file_path": "AGENTS.md"}}
        decision = self.hook("claude", "PreToolUse", event)
        self.assertEqual(decision["hookSpecificOutput"]["permissionDecision"], "ask")
