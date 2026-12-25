"""Tests for architecture/spec-map.toml slicing, --review-brief, and Stop review injection."""
from tests.test_install import ProjectCase

BLUEPRINT = """# 系统目录与表设计

## 数据库表命名空间

| 模块 | 表前缀 |
| --- | --- |
| `modules/order` | `order_*` |
| `modules/catalog` | `catalog_*` |

---

## 模块逐文件清单

### 模块：`modules/order`

```toml
# 这是代码块里的注释，绝不能被误识别为一级标题
name = "order"
```

- `domain/order.rs`：订单状态机与不变量
- `infra/pg_order_repo.rs`：只读写 `order_*` 表

### 模块：`modules/catalog`

- `domain/product.rs`：商品定价规则
"""

USE_CASES = """# 用例规约

## 订单编排（`modules/order`）

| ID | 名称 | 拒绝分支 |
| --- | --- | --- |
| `UC-10` | 创建订单 | 库存不足时拒绝，不落库 |
| `UC-11` | 取消订单 | 已发货订单禁止取消 |

## 商品目录（`modules/catalog`）

- `UC-20`：维护商品价格
"""

SPEC_MAP = """[global]
sections = [
  "docs/blueprint.md#数据库表命名空间",
]

[modules."modules/order"]
sections = [
  "docs/blueprint.md#模块：modules/order",
  "docs/use-cases.md#订单编排",
]

[modules.catalog]
sections = [
  "docs/blueprint.md#模块：modules/catalog",
  "docs/use-cases.md:10-12",
]
"""


class ReviewBrief(ProjectCase):
    def setUp(self):
        super().setUp()
        self.cli("init")
        self.write("docs/blueprint.md", BLUEPRINT)
        self.write("docs/use-cases.md", USE_CASES)
        self.write("architecture/spec-map.toml", SPEC_MAP)
        self.write("modules/order/Cargo.toml", '[package]\nname = "order"\nversion = "0.1.0"\n')
        self.write("modules/catalog/Cargo.toml", '[package]\nname = "catalog"\nversion = "0.1.0"\n')

    def test_design_validates_spec_map_and_dynamic_line_resolution(self):
        res = self.check("--design")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("spec-map.toml 5 条切片锚点解析通过", res.stdout)

        # Pre-coding slice extraction by --crate resolves exact file:Lstart-Lend and ignores fenced '#'.
        brief = self.check("--review-brief", "--crate", "modules/order")
        self.assertEqual(brief.returncode, 0, brief.stdout + brief.stderr)
        self.assertIn("docs/blueprint.md:L3-L8", brief.stdout)
        self.assertIn("docs/blueprint.md:L14-L22", brief.stdout)
        self.assertIn("docs/use-cases.md:L3-L8", brief.stdout)
        self.assertIn("只读写 `order_*` 表", brief.stdout)
        self.assertNotIn("商品定价规则", brief.stdout)

        # Explicit line range selector works too.
        cat = self.check("--review-brief", "--crate", "modules/catalog")
        self.assertEqual(cat.returncode, 0, cat.stdout + cat.stderr)
        self.assertIn("docs/use-cases.md:L10-L12", cat.stdout)
        self.assertIn("UC-20", cat.stdout)

        # Broken selectors fail --design immediately.
        for bad, detail in [
            ('[modules.order]\nsections = ["docs/missing.md#标题"]', "找不到文档"),
            ('[modules.order]\nsections = ["docs/blueprint.md#不存在的标题"]', "未找到标题"),
            ('[modules.order]\nsections = ["../escape.md#标题"]', "相对路径"),
            ('[unknown]\nsections = []', "未知顶层节"),
        ]:
            with self.subTest(detail=detail):
                self.write("architecture/spec-map.toml", bad)
                r = self.check("--design")
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(detail, r.stdout)

    def test_pretool_protects_spec_map_but_allows_task_focus_file(self):
        ag_map = {"toolCall": {"name": "edit_file", "args": {"Path": "architecture/spec-map.toml"}}}
        self.assertEqual(self.hook("antigravity", "PreToolUse", ag_map)["decision"], "force_ask")
        ag_task = {"toolCall": {"name": "write_file", "args": {"Path": ".arch/.state/task.md"}}}
        self.assertEqual(self.hook("antigravity", "PreToolUse", ag_task), {})

    def test_stop_injects_once_per_code_snapshot_with_task_or_user_input(self):
        self.git("init")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")

        # Pure spec-map edit with broken selector is caught on Stop; valid edit passes without review.
        self.write("architecture/spec-map.toml", '[modules.order]\nsections = ["docs/blueprint.md#NoSuch"]')
        self.assertIn("NoSuch", self.hook("codex", "Stop", {})["reason"])
        self.write("architecture/spec-map.toml", SPEC_MAP)
        self.assertEqual(self.hook("codex", "Stop", {}), {})

        # Static architecture violation fires BEFORE subagent review prompt.
        self.write("modules/order/src/domain.rs", "use sqlx::PgPool;\npub struct Order;\n")
        stop_err = self.hook("antigravity", "Stop", {"terminationReason": "NO_TOOL_CALL", "lastUserInput": "实现 UC-10"})
        self.assertIn("Depend.ForbiddenImport", stop_err["reason"])
        self.assertNotIn("review-brief.md", stop_err["reason"])

        # Fix static violation -> Stop injects subagent review brief ONCE with exact line anchors & user input.
        self.write("modules/order/src/domain.rs", "pub struct Order;\n")
        review1 = self.hook("antigravity", "Stop", {
            "terminationReason": "NO_TOOL_CALL",
            "lastUserInput": "本轮仅实现 UC-10 创建订单，暂不做 UC-11",
        })
        self.assertEqual(review1["decision"], "continue")
        self.assertIn(".arch/.state/review-brief.md", review1["reason"])
        self.assertIn("docs/blueprint.md:L14-L22", review1["reason"])
        brief_file = self.read(".arch/.state/review-brief.md")
        self.assertIn("UC-10", brief_file)
        self.assertIn("本轮仅实现 UC-10 创建订单，暂不做 UC-11", brief_file)
        self.assertIn("本轮显式提及的需求编号：UC-10, UC-11", brief_file)

        # Second Stop on identical code snapshot passes cleanly (no infinite loop).
        self.assertEqual(self.hook("antigravity", "Stop", {
            "terminationReason": "NO_TOOL_CALL", "continuationActive": True,
        }), {})

        # Explicit .arch/.state/task.md overrides fallback prompt and code change triggers fresh review.
        self.write(".arch/.state/task.md", "- 目标：修复 UC-10 库存不足拒绝路径\n- 暂不做：UC-11\n")
        self.write("modules/order/src/domain.rs", "pub struct Order { pub qty: u32 }\n")
        review2 = self.hook("antigravity", "Stop", {"terminationReason": "NO_TOOL_CALL"})
        self.assertEqual(review2["decision"], "continue")
        self.assertIn("修复 UC-10 库存不足拒绝路径", self.read(".arch/.state/review-brief.md"))

        # Disabling [review] (committed by maintainer) skips subagent prompt cleanly.
        self.write(".arch/config.toml", "[review]\nenabled = false\n")
        self.git("add", ".arch/config.toml")
        self.git("commit", "-qm", "disable review")
        self.write("modules/order/src/domain.rs", "pub struct Order { pub qty: u64 }\n")
        self.assertEqual(self.hook("codex", "Stop", {}), {})
