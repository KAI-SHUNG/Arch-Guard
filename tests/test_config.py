"""Project overrides, language profiles, upgrade and enforcement contracts."""
import re
import subprocess
import sys
import tomllib

from tests.test_install import INSTALL, ProjectCase


class Configuration(ProjectCase):
    def test_language_layouts_and_reinstall(self):
        self.cli("init", "--language=rust")
        self.assertEqual(tomllib.loads(self.read(".arch/config.toml"))["project"]["language"], "rust")
        self.write("crates/auth-domain/Cargo.toml", '[package]\nname = "auth-domain"')
        self.write("crates/auth-infra/Cargo.toml", '[package]\nname = "auth-infra"')
        self.write("crates/auth-domain/src/lib.rs", "use auth_infra::Store;")
        self.write("crates/auth-infra/src/lib.rs", "pub struct Store;")
        self.assertIn("[D1] domain → infra", self.check().stdout)
        self.cli("init", "--language=go", success=False)
        self.cli("upgrade")
        self.assertIn("[D1] domain → infra", self.check().stdout)
        for lang, path, layer in [
            ("rust", "crates/accounts/src/usecases/pay.rs", "usecases"),
            ("python", "src/shop/cart/domain/user.py", "domain"),
            ("go", "internal/auth/internal/domain/user.go", "domain"),
            ("cpp", "src/auth/domain/user.hpp", "domain"),
            ("typescript", "src/features/account/model.ts", "web_feature"),
            ("javascript", "src/shared/api.js", "web_shared"),
        ]:
            with self.subTest(lang=lang):
                self.write(".arch/config.toml", f'[project]\nlanguage = "{lang}"')
                self.write(path, "")
                self.assertIn("层=" + layer, self.check("--explain", path).stdout)

    def test_overrides_inherit_defaults_and_advanced_tables(self):
        self.cli()
        self.write(".arch/config.toml", """[project]
modules = "backend/features"
apps = "bin"
web = "frontend"
[limits]
file_lines = 1
[rules]
size = "warn"
naming = "off"
[scan]
exclude = ["cache/", "examples/**"]
[allow]
domain = ["kernel", "infra"]
""")
        self.write("backend/features/auth/domain/manager.py", "from ..infra import db\nx = 1")
        self.write("backend/features/auth/infra/db.py", "")
        for name in ("cache/modules/a/domain/u.py", "examples/modules/b/domain/u.py",
                     "target/modules/c/domain/u.py"):
            self.write(name, "import sqlite3")
        self.write("frontend/src/features/cart/index.ts", "import '@/features/auth/api'")
        result = self.check()
        self.assertIn("warn[S1]", result.stdout)
        self.assertIn("[D2]", result.stdout)
        self.assertNotIn("[D1]", result.stdout)
        self.assertNotIn("[N1]", result.stdout)
        self.assertNotIn("[D3]", result.stdout)
        self.write("backend/features/auth/domain/u.py", "import sqlite3")
        self.assertIn("[D3] domain", self.check().stdout)

    def test_rule_levels_names_and_custom_config(self):
        self.cli()
        self.write("modules/a/domain/CacheBucket.py", "class CacheBucket: pass\nimport sqlite3")
        self.write("custom.toml", """[rules]
forbidden_imports = "off"
naming = "warn"
[naming]
banned = ["Bucket"]
""")
        result = self.check("--config", "custom.toml")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("warn[N1]", result.stdout)
        self.assertNotIn("D3", result.stdout)
        self.write(".arch/config.toml", "")
        self.assertIn("error[D3]", self.check().stdout)

    def test_upgrade_refreshes_managed_defaults_only(self):
        self.cli()
        original = self.read(".arch/defaults.toml")
        self.write(".arch/defaults.toml", "# outdated")
        self.write(".arch/config.toml", "# personal\n[rules]\nsize='warn'\n")
        before = (self.root / ".arch/config.toml").read_bytes()
        self.cli("upgrade")
        self.assertEqual(self.read(".arch/defaults.toml"), original)
        self.assertEqual((self.root / ".arch/config.toml").read_bytes(), before)

    def test_legacy_upgrade_migrates_settings_and_keeps_originals(self):
        self.write(".arch/manifest.json", '{"format":1,"agents":["codex"]}')
        legacy = '[size]\nmax_file_lines=1\n[suppressions]\nlevel="warn"\n'
        self.write(".arch/architecture.toml", legacy)
        self.write(".arch/gate.json", '{"max_retries":1,"protect_committed_tests":false}')
        self.cli("upgrade")
        self.assertEqual(self.read(".arch/architecture.toml"), legacy)
        config = tomllib.loads(self.read(".arch/config.toml"))
        self.assertFalse(config["protection"]["committed_tests"])
        self.assertEqual(config["gate"]["max_retries"], 1)
        self.write("modules/auth/domain/u.py", "pass\npass # noqa")
        result = self.check()
        self.assertIn("warn[Q1]", result.stdout)
        self.assertIn("error[S1]", result.stdout)

    def test_invalid_override_blocks_checker_and_stop(self):
        self.cli()
        for snippet, key in (('[rules]\nsize="errorr"', "size"),
                             ('[gate]\ncommands=["cargo test"]', "commands"),
                             ('[limits]\nfile_line=1', "file_line"),
                             ('[project]\nlanguage="oops"', "language"),
                             ('[protection]\ncommitted_tests=0', "committed_tests")):
            with self.subTest(key=key):
                self.write(".arch/config.toml", snippet)
                result = self.check()
                self.assertEqual(result.returncode, 2)
                self.assertIn(key, result.stderr)
                self.assertIn(key, self.hook("codex", "Stop", {})["reason"])

    def test_additional_protection_and_unmodified_gate(self):
        self.cli()
        self.write(".arch/config.toml", '[protection]\nadditional_paths=["Cargo.toml", "policies/**"]')
        for path in ("Cargo.toml", "policies/a/b.toml"):
            reply = self.hook("claude", "PreToolUse", {"tool_name":"Edit", "tool_input":{"file_path":path}})
            self.assertEqual(reply["hookSpecificOutput"]["permissionDecision"], "ask")
        self.write("modules/foo/domain/model.py", "import sqlite3")
        self.assertIn("[D3]", self.hook("codex", "Stop", {})["reason"])

    def test_opt_in_function_limits_across_languages(self):
        self.cli()
        cases = {
            "py": "class Cart:\n def add(self,a,b):\n  if a:\n   if b:\n    return True\n def save(self): pass",
            "rs": "impl Cart {\n pub fn add(&self, a: i32,b: i32) {\n if a>0 { if b>0 { return; } }\n }\n pub fn save(&self) {}\n}",
            "cpp": "class Cart { public:\n void add(int a, int b) {\n if(a) { if(b) { return; } }\n }\n void save() {} };",
            "go": "package cart\nfunc (c Cart) Add(a, b int) {\n if a>0 { if b>0 { return } }\n}\nfunc (c Cart) Save() {}",
            "ts": "class Cart {\n add(a:number,b:number) {\n if(a) { if(b) { return; } }\n }\n save() {} }",
        }
        for ext, source in cases.items():
            self.write("modules/cart/domain/cart." + ext, source)
        self.assertEqual(self.check().returncode, 0)
        self.write(".arch/config.toml", """[limits]
function_lines = 2
parameters = 1
nesting = 1
public_methods = 1
[rules]
size = "warn"
""")
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stderr)
        for ext in cases:
            for metric in ("function_lines", "parameters", "nesting", "public_methods"):
                with self.subTest(ext=ext, metric=metric):
                    self.assertRegex(r.stdout, rf"cart\.{ext}:\d+: warn\[S1\].*{metric}")

    def test_naming_word_boundaries_and_method_exclusions(self):
        self.cli("init", "--language=rust")
        self.write(".arch/config.toml", "[limits]\nparameters=1\npublic_methods=1\nnesting=1")
        self.write("modules/m/domain/database.py", "class Database:\n def _init(self): pass\n def save(self,a): pass")
        self.write("modules/m/domain/store.rs",
                   'impl Store { pub fn load(&self, row: Option<(i32, i32)>) { let s = "{{"; } fn save(&self) {} }')
        self.write("modules/m/domain/user.cpp", "class User { void hidden() {} public: void save() {} };")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_language_before_target(self):
        result = subprocess.run([sys.executable, str(INSTALL), "init", "--language=python", str(self.root)],
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.write("src/store/auth/domain/user.py", "import sqlite3")
        self.assertIn("[D3]", self.check().stdout)

    def test_layer_by_name_and_gate_commands_preserve_unrelated_checks(self):
        self.cli()
        self.write(".arch/config.toml", """[[layers]]
name = "domain"
paths = ["packages/{module}/entities/**"]
[gate]
commands = [["python", "-c", "print('ok')"]]
""")
        self.write("packages/auth/entities/user.py", "import sqlite3")
        self.write("modules/shop/usecases/pay.py", "import requests")
        reason = self.hook("codex", "Stop", {})["reason"]
        self.assertIn("[D3] domain", reason)
        self.assertIn("[D3] usecases", reason)

    def test_invalid_existing_config_aborts_before_writes(self):
        self.write(".arch/config.toml", "[suppressions]\npattern = '['")
        failure = self.cli(success=False)
        self.assertNotIn("Traceback", failure.stderr)
        self.assertIn("config.toml", failure.stderr)
        self.assertFalse((self.root / "AGENTS.md").exists())

    def test_commented_defaults_match_each_language(self):
        defaults = tomllib.loads((INSTALL.parent / "src/.arch/defaults.toml").read_text(encoding="utf-8"))
        for language, profile in defaults["profiles"].items():
            with self.subTest(language=language):
                target = self.root / language
                target.mkdir()
                subprocess.run([sys.executable, str(INSTALL), "init", str(target), "--language", language],
                               capture_output=True, check=True)
                template = (target / ".arch/config.toml").read_text(encoding="utf-8")
                if language == "generic":
                    self.assertEqual(template, (INSTALL.parent / "src/.arch/config.toml").read_text(encoding="utf-8"))
                self.assertEqual(tomllib.loads(template), {"project": {"language": language}})
                # Uncomment every section and option, leaving prose alone.
                shown = tomllib.loads(re.sub(r"(?m)^# (?= *\[|\]|[a-z_]+ = )", "", template))
                expected = {key: defaults[key] for key in ("rules", "limits", "gate", "protection")}
                expected["project"] = {**defaults["project"], **profile, "language": language}
                expected["naming"] = {"banned": defaults["naming"]["banned"]}
                expected["scan"] = {"exclude": defaults["scan"]["exclude"]}
                self.assertEqual(shown, expected)

    def test_disabled_limits_and_independent_opt_in(self):
        self.cli()
        defaults = tomllib.loads(self.read(".arch/defaults.toml"))
        self.assertEqual(defaults["limits"], dict(file_lines=400, function_lines=-1, parameters=-1,
                                                 nesting=-1, public_methods=-1))
        self.write("modules/foo/domain/cart.py", "class Cart:\n def add(self, a, b):\n  if a: return b")
        for disabled in (-1, 0):  # Older projects used 0.
            self.write(".arch/config.toml", f"[limits]\nparameters={disabled}\n")
            self.assertEqual(self.check().returncode, 0)
        self.write(".arch/config.toml", "[limits]\nparameters=1\n")
        result = self.check()
        self.assertIn("parameters = 2 > 1", result.stdout)
        self.assertEqual(result.stdout.count("[S1]"), 1)
        self.write(".arch/config.toml", "[limits]\nparameters=-2\n")
        self.assertEqual(self.check().returncode, 2)

    def test_rust_gate_checks_architecture_without_cargo(self):
        self.cli("init", "--language=rust")
        self.assertEqual(self.hook("codex", "Stop", {}), {})
        self.write("crates/auth/src/domain/user.rs", "use std::fs;")
        self.assertIn("[D3]", self.hook("codex", "Stop", {})["reason"])
