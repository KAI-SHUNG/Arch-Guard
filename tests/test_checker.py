"""Tests for Rust Workspace classification, dependency rules, cycles, and config."""
from tests.test_install import ProjectCase


class RustChecker(ProjectCase):
    def setUp(self):
        super().setUp()
        self.cli("init", "--agent", "codex")

    def make_workspace(self):
        for path, name in [
            ("apps/server", "server"),
            ("apps/worker", "worker"),
            ("crates/protocol", "protocol"),
            ("crates/kernel", "kernel"),
            ("crates/platform", "platform"),
            ("modules/auth", "auth"),
            ("modules/catalog", "catalog"),
            ("modules/order", "order"),
        ]:
            self.write(f"{path}/Cargo.toml", f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n')
        self.write("crates/protocol/src/lib.rs", "pub struct OrderDto;\n")
        self.write("crates/kernel/src/lib.rs", "pub struct UserId(pub u64);\n")
        self.write("crates/platform/src/lib.rs", "use kernel::UserId;\npub struct DbPool;\n")
        self.write("modules/auth/src/lib.rs", "mod domain;\nmod usecases;\nmod infra;\nmod api;\npub struct AuthService;\n")
        self.write("modules/auth/src/domain/mod.rs", "use kernel::UserId;\npub struct User(pub UserId);\n")
        self.write("modules/auth/src/usecases/mod.rs", "use crate::domain::User;\n")
        self.write("modules/auth/src/infra/mod.rs", "use crate::domain::User;\nuse platform::DbPool;\n")
        self.write("modules/auth/src/api/mod.rs", "use crate::usecases;\nuse protocol::OrderDto;\n")
        self.write("modules/catalog/src/lib.rs", "mod domain;\npub struct CatalogService;\n")
        self.write("modules/catalog/src/domain.rs", "pub struct Product;\n")
        self.write("modules/order/src/lib.rs", "mod domain;\nmod infra;\npub struct OrderService;\n")
        self.write("modules/order/src/domain.rs", "use kernel::UserId;\npub struct Order(pub UserId);\n")
        self.write("modules/order/src/infra.rs", "use crate::domain::Order;\nuse catalog::CatalogService;\n")
        self.write("apps/server/src/main.rs", "use auth::AuthService;\nuse platform::DbPool;\nfn main() {}\n")

    def test_workspace_classification_and_clean_check(self):
        self.make_workspace()
        for path, layer, mod in [
            ("apps/server/src/main.rs", "apps", "-"),
            ("apps/worker/src/main.rs", "apps", "-"),
            ("crates/protocol/src/lib.rs", "protocol", "-"),
            ("crates/kernel/src/lib.rs", "kernel", "-"),
            ("crates/platform/src/lib.rs", "platform", "-"),
            ("modules/auth/src/lib.rs", "facade", "modules/auth"),
            ("modules/auth/src/domain/mod.rs", "domain", "modules/auth"),
            ("modules/auth/src/usecases/mod.rs", "usecases", "modules/auth"),
            ("modules/auth/src/infra/mod.rs", "infra", "modules/auth"),
            ("modules/auth/src/api/mod.rs", "api", "modules/auth"),
            ("modules/catalog/src/domain.rs", "domain", "modules/catalog"),
        ]:
            with self.subTest(path=path):
                out = self.check("--explain", path).stdout
                self.assertIn(f"层={layer} 模块={mod}", out)
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_dependency_size_suppression_and_nested_layer_rules(self):
        self.make_workspace()
        # Depend.Layer & Depend.ForbiddenImport
        self.write("modules/auth/src/domain/mod.rs", "use crate::infra;\nuse sqlx::PgPool;\nuse tokio::time;\n")
        self.write("crates/platform/src/lib.rs", "use auth::AuthService;\n")
        # Depend.CrossModule
        self.write("modules/order/src/infra.rs", "use catalog::domain::Product;\n")
        self.write("modules/order/src/domain.rs", "use catalog::CatalogService;\n")
        # Depend.Cycle
        self.write("modules/catalog/src/lib.rs", "mod domain;\nmod infra;\npub struct CatalogService;\n")
        self.write("modules/catalog/src/infra.rs", "use order::OrderService;\n")
        # Size.FileLines, Lint.NoSuppression & Layout.NoNestedLayer
        self.write("modules/auth/src/api/mod.rs", "#[allow(dead_code)]\n" + "fn x() {}\n" * 405)
        self.write("modules/auth/src/domain/infra/bad.rs", "pub struct Bad;\n")

        result = self.check()
        self.assertEqual(result.returncode, 1)
        out = result.stdout
        for token in (
            "error[Depend.Layer] domain → infra",
            "error[Depend.Layer] platform → facade",
            "error[Depend.CrossModule] modules/order/infra 不得访问 modules/catalog/domain",
            "error[Depend.CrossModule] modules/order/domain 不得访问 modules/catalog/facade",
            "error[Depend.ForbiddenImport] domain 层禁止使用 `sqlx::PgPool`",
            "error[Depend.ForbiddenImport] domain 层禁止使用 `tokio::time`",
            "error[Depend.Cycle] 模块循环：modules/catalog ↔ modules/order",
            "error[Size.FileLines]",
            "error[Lint.NoSuppression]",
            "error[Layout.NoNestedLayer]",
        ):
            self.assertIn(token, out)

    def test_cfg_test_and_string_literals_do_not_false_positive(self):
        self.make_workspace()
        self.write("modules/auth/src/domain/mod.rs", '''
pub const URL: &str = "https://example.com";
pub const SAMPLE: &str = "#[allow(dead_code)]";
pub struct User;

#[cfg(test)]
mod tests {
    #[allow(clippy::unwrap_used)]
    use std::fs;
    #[test]
    fn works() { let _ = fs::metadata("."); }
}
''')
        self.write("tests/auth_e2e.rs", "#[allow(dead_code)]\nuse std::fs;\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_config_levels_exclude_and_changed(self):
        self.make_workspace()
        self.git("init")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.write("modules/auth/src/domain/extra.rs", "#[allow(dead_code)]\nuse std::fs;\n")
        r = self.check("--changed", "HEAD")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[Depend.ForbiddenImport]", r.stdout)
        self.assertIn("error[Lint.NoSuppression]", r.stdout)

        self.write("alt.toml", '[rules]\nsuppressions = "warn"\nforbidden_imports = "off"\n')
        r2 = self.check("--config", "alt.toml")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("warn[Lint.NoSuppression]", r2.stdout)
        self.assertNotIn("Depend.ForbiddenImport", r2.stdout)

        self.write("bad.toml", "[limits]\nfile_lines = 0\n")
        self.assertEqual(self.check("--config", "bad.toml").returncode, 2)
