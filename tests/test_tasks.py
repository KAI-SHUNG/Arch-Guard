"""Exercise developer workflow through the installed checker and Stop hook."""
from tests.test_install import ProjectCase


class TaskPlan(ProjectCase):
    def setUp(self):
        super().setUp()
        self.cli("init", "--agent", "codex")

    def test_ready_work_follows_dependencies_not_file_order(self):
        plan = """
[FeatureResetFailures]
accept = "登录成功后清零"
depends_on = ["FeatureCountFailures"]
[FeatureCountFailures]
accept = "密码错误时记录失败"
[TaskValidateName]
accept = "拒绝空名称"
"""
        self.write("arch-tasks.toml", plan)
        result = self.check("--tasks")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = result.stdout.splitlines()
        self.assertLess(next(i for i, row in enumerate(rows) if "FeatureCountFailures" in row),
                        next(i for i, row in enumerate(rows) if "FeatureResetFailures" in row))
        self.assertIn("就绪 FeatureCountFailures", result.stdout)
        self.assertIn("就绪 TaskValidateName", result.stdout)
        self.assertIn("等待 FeatureResetFailures", result.stdout)
        self.assertEqual(self.check().returncode, 0)  # Future tasks can stay pending.
        self.cli("upgrade")
        self.assertEqual(self.read("arch-tasks.toml"), plan)

    def test_red_is_valid_during_work_but_blocks_stop_until_green(self):
        plan = """
[FeatureLockAccount]
accept = "第五次失败后锁定"
depends_on = ["FeatureCountFailures"]
[FeatureCountFailures]
accept = "密码错误时记录失败"
red = "test_failed_login 实际为 0，预期 1"
"""
        self.write("arch-tasks.toml", plan)
        self.assertIn("进行中 FeatureCountFailures", self.check("--tasks").stdout)
        self.assertEqual(self.check("--changed", "HEAD").returncode, 0)
        reply = self.hook("codex", "Stop", {})
        self.assertIn("FeatureCountFailures", reply["reason"])
        self.assertIn("green", reply["reason"])
        self.write("arch-tasks.toml", plan + 'green = "test_failed_login 和登录回归通过"\n')
        self.assertIn("就绪 FeatureLockAccount", self.check("--tasks").stdout)
        self.assertEqual(self.hook("codex", "Stop", {}), {})

    def test_missing_evidence_and_starting_before_all_dependencies_are_rejected(self):
        plan = """
[Create]
accept = "可创建"
red = "test_create 失败"
green = "test_create 通过"
[Schedule]
accept = "可设置日期"
[Reschedule]
depends_on = ["Create", "Schedule"]
accept = "可改期"
"""
        for extra, detail in [
            ('red = "test_move 失败"', "Schedule"),
            ('red = "test_move 失败"\ngreen = "test_move 通过"', "Schedule"),
            ('green = "test_move 通过"', "red"),
            ('red = true', "red"),
            ('red = "test_move 失败"\ngreen = " "', "green"),
        ]:
            with self.subTest(extra=extra):
                self.write("arch-tasks.toml", plan + extra)
                result = self.check("--tasks")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(detail, result.stdout)
        self.write("modules/todo/domain/item.py", "import sqlite3")
        result = self.check()
        self.assertIn("green", result.stdout)
        self.assertIn("sqlite3", result.stdout)

    def test_invalid_plans_fail_in_normal_checks(self):
        for plan, detail in [
            ('[TaskCreate]\naccept = "  "', "accept"),
            ('[F01]\naccept = "可创建"', "F01"),
            ('[TaskCreate]\naccept = "可创建"\ndepend_on = []', "depend_on"),
            ('[TaskCreate]\naccept = "可创建"\ndepends_on = "Login"', "depends_on"),
            ('[TaskCreate]\naccept = "可创建"\ndepends_on = ["MissingLogin"]', "MissingLogin"),
            ('[TaskCreate]\naccept = "可创建"\ndepends_on = ["TaskCreate"]', "循环"),
            ('[Create]\naccept="创建"\ndepends_on=["Edit"]\n[Edit]\naccept="编辑"\ndepends_on=["Create"]', "循环"),
            ('[Create]\naccept="创建"\n[Create]\naccept="重复"', "arch-tasks.toml"),
        ]:
            with self.subTest(plan=plan):
                self.write("arch-tasks.toml", plan)
                result = self.check()
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(detail, result.stdout)

    def test_dependency_diagnostics_name_the_rule_and_retain_legacy_codes(self):
        self.write("modules/cart/domain/item.py", "import sqlite3\nfrom ..infra import db")
        self.write("modules/cart/infra/db.py", "")
        result = self.check()
        self.assertIn("Depend.ForbiddenImport", result.stdout)
        self.assertIn("Depend.Layer", result.stdout)
        self.assertIn("error[D3] domain", result.stdout)
        self.assertIn("error[D1] domain", result.stdout)
