"""Tests for Mermaid package/component diagram (architecture/components.mmd) and design lock."""
from tests.test_install import ProjectCase

DIAGRAM = """flowchart TD
  subgraph Entry["应用入口"]
    Server["apps/server"]
    Worker["apps/worker"]
  end
  subgraph OrderLayer["订单编排层"]
    Order["modules/order"]
  end
  subgraph FulfillmentLayer["履约配送层"]
    Shipping["modules/shipping"]
  end
  subgraph GoodsLayer["商品与库存层"]
    Catalog["modules/catalog"]
    Inventory["modules/inventory"]
  end
  subgraph IdentityLayer["基础身份层"]
    Auth["modules/auth"]
  end

  Entry -->|装配与调度| OrderLayer
  Worker -.->|异步发货同步| FulfillmentLayer
  OrderLayer -->|创建发货单| FulfillmentLayer
  OrderLayer -- 查价与预占库存 --> GoodsLayer
  OrderLayer -->|校验用户身份| IdentityLayer
  FulfillmentLayer -->|核对出库库存| GoodsLayer
  Catalog -->|查询可售余量| Inventory"""


class ComponentUml(ProjectCase):
    def diagram(self, body):
        self.write("architecture/components.mmd", body + "\n")

    def guard(self, path):
        patch = f"*** Begin Patch\n*** Update File: {path}\n*** End Patch"
        reply = self.hook("codex", "PreToolUse", {"tool_name": "apply_patch", "tool_input": {"command": patch}})
        return reply.get("hookSpecificOutput", {}).get("permissionDecision")

    def write_workspace(self):
        for rel, name in [
            ("apps/server", "server"),
            ("apps/worker", "worker"),
            ("crates/kernel", "kernel"),
            ("modules/order", "order"),
            ("modules/shipping", "shipping"),
            ("modules/catalog", "catalog"),
            ("modules/inventory", "inventory"),
            ("modules/auth", "auth"),
        ]:
            self.write(f"{rel}/Cargo.toml", f'[package]\nname = "{name}"\nversion = "0.1.0"\n')
        self.write("crates/kernel/src/lib.rs", "pub struct SkuId(pub u64);\n")
        self.write("modules/auth/src/lib.rs", "pub struct AuthSvc;\n")
        self.write("modules/inventory/src/lib.rs", "use kernel::SkuId;\npub struct StockSvc(pub SkuId);\n")
        self.write("modules/catalog/src/lib.rs", "mod infra;\npub struct CatalogSvc;\n")
        self.write("modules/catalog/src/infra.rs", "use inventory::StockSvc;\n")
        self.write("modules/shipping/src/lib.rs", "mod infra;\npub struct ShippingSvc;\n")
        self.write("modules/shipping/src/infra.rs", "use inventory::StockSvc;\n")
        self.write("modules/order/src/lib.rs", "mod infra;\npub struct OrderSvc;\n")
        self.write("modules/order/src/infra.rs",
                   "use shipping::ShippingSvc;\nuse catalog::CatalogSvc;\nuse auth::AuthSvc;\n")
        self.write("apps/server/src/main.rs", "use order::OrderSvc;\nfn main() {}\n")
        self.write("apps/worker/src/main.rs", "use shipping::ShippingSvc;\nfn main() {}\n")

    def test_logical_layers_over_flat_modules_and_lock(self):
        self.cli("init", "--agent", "codex", "--uml")
        self.assertEqual(self.check().returncode, 0)
        self.assertEqual(self.guard("modules/order/src/lib.rs"), "deny")
        self.assertIsNone(self.guard("architecture/components.mmd"))

        self.diagram(DIAGRAM)
        self.assertEqual(self.check("--design").returncode, 0)
        self.assertEqual(self.check("--lock-design").returncode, 0)
        self.assertEqual(self.guard("architecture/components.mmd"), "deny")
        self.assertIsNone(self.guard("modules/order/src/lib.rs"))

        self.write_workspace()
        res = self.check()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

        # Reverse layer dependency (履约配送层 -> 订单编排层) is blocked with clear rule name and logical packages.
        self.write("modules/shipping/src/infra.rs", "use order::OrderSvc;\n")
        res = self.check()
        self.assertEqual(res.returncode, 1)
        self.assertIn("error[Diagram.Component]", res.stdout)
        self.assertIn("modules/shipping(履约配送层) → modules/order(订单编排层)", res.stdout)
        self.write("modules/shipping/src/infra.rs", "use inventory::StockSvc;\n")

        # Declared non-business crate (apps/server -> modules/auth) not in diagram is caught.
        self.write("apps/server/src/main.rs", "use auth::AuthSvc;\nfn main() {}\n")
        res = self.check()
        self.assertEqual(res.returncode, 1)
        self.assertIn("apps/server(应用入口) → modules/auth(基础身份层)", res.stdout)
        self.write("apps/server/src/main.rs", "use order::OrderSvc;\nfn main() {}\n")

        # Undeclared business module fails.
        self.write("modules/coupon/src/lib.rs", "pub struct Coupon;\n")
        self.assertIn("业务模块 modules/coupon 未在 architecture/components.mmd 中声明", self.check().stdout)
        (self.root / "modules/coupon/src/lib.rs").unlink()

        # Modifying locked diagram requires --revise-design then --lock-design.
        self.diagram(DIAGRAM + "\n%% sneaky edit")
        self.assertEqual(self.check().returncode, 1)
        self.assertEqual(self.check("--revise-design").returncode, 0)
        self.assertIsNone(self.guard("architecture/components.mmd"))
        self.assertEqual(self.guard("modules/order/src/lib.rs"), "deny")
        self.assertEqual(self.check("--lock-design").returncode, 0)
        self.assertEqual(self.check().returncode, 0)

    def test_same_package_components_require_explicit_edge(self):
        self.cli("init", "--agent", "codex", "--uml")
        self.diagram("""flowchart LR
  subgraph GoodsLayer["商品与库存层"]
    Catalog["modules/catalog"]
    Inventory["modules/inventory"]
  end""")
        self.assertEqual(self.check("--lock-design").returncode, 0)
        for name in ("catalog", "inventory"):
            self.write(f"modules/{name}/Cargo.toml", f'[package]\nname = "{name}"\nversion = "0.1.0"\n')
            self.write(f"modules/{name}/src/lib.rs", f"pub struct {name.title()};\n")
        self.write("modules/catalog/src/infra.rs", "use inventory::Inventory;\n")
        res = self.check()
        self.assertEqual(res.returncode, 1)
        self.assertIn("modules/catalog(商品与库存层) → modules/inventory(商品与库存层)", res.stdout)

        self.assertEqual(self.check("--revise-design").returncode, 0)
        self.diagram("""flowchart LR
  subgraph GoodsLayer["商品与库存层"]
    Catalog["modules/catalog"]
    Inventory["modules/inventory"]
  end
  Catalog -->|查询可售余量| Inventory""")
        self.assertEqual(self.check("--lock-design").returncode, 0)
        self.assertEqual(self.check().returncode, 0)

    def test_reject_invalid_mermaid_and_package_cycles(self):
        self.cli("init", "--agent", "codex", "--uml")
        for bad, detail in [
            ('A["modules/a"]', "首行需要 Mermaid"),
            ('```mermaid\nflowchart TD\nA["modules/a"]\n```', "代码围栏"),
            ('flowchart TD\nA["modules/a"]\nA --> Ghost', "Ghost"),
            ('flowchart TD\nA["modules/a"]\nB["modules/b"]\nA --> B\nB --> A', "环"),
            ('flowchart TD\n  subgraph OL["订单编排层"]\n    Order["modules/order"]\n  end\n'
             '  subgraph GL["商品与库存层"]\n    Catalog["modules/catalog"]\n  end\n'
             '  OL --> GL\n  Catalog --> Order', "包级依赖环"),
            ('flowchart TD\n  subgraph OL["订单编排层"]\n    Order["modules/order"]\n  end\n  Order --> OL', "所属包"),
            ('flowchart TD\nA["modules/a"]\nA --> A', "自依赖"),
            ('flowchart TD\n  subgraph A["层A"]\n    subgraph B["层B"]\n      M["modules/a"]\n    end\n  end', "嵌套"),
            ('flowchart TD\n  subgraph "订单编排层"\n    A["modules/a"]\n  end', "英文标识"),
            ('flowchart TD\nA["modules/a"]\n  subgraph C["空层"]\n  end', "空包"),
            ('flowchart TD\n  subgraph M["空层"]\n  end', "至少需要声明一个"),
            ('flowchart TD\nE["../escape"]', "相对路径"),
        ]:
            with self.subTest(detail=detail):
                self.diagram(bad)
                r = self.check("--design")
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("error[Diagram.Component]", r.stdout)
                self.assertIn(detail, r.stdout)

    def test_committed_diagram_auto_locks_on_checkout(self):
        self.git("init")
        self.cli("init", "--agent", "codex")
        self.diagram('flowchart TD\n  subgraph IdentityLayer["基础身份层"]\n    Auth["modules/auth"]\n  end')
        self.write("modules/auth/Cargo.toml", '[package]\nname = "auth"\nversion = "0.1.0"\n')
        self.write("modules/auth/src/lib.rs", "pub struct Auth;\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.assertEqual(self.guard("architecture/components.mmd"), "deny")
        self.assertEqual(self.check().returncode, 0)

    def test_design_phase_planned_modules_and_readonly_discussion_do_not_block_stop(self):
        self.git("init")
        self.cli("init", "--agent", "antigravity", "--agent", "codex", "--uml")
        self.write(".arch/config.toml", '[uml]\nrequired = true\n[gate]\ncommands = [["python", "-c", "import sys; sys.exit(1)"]]\n')
        # 5 modules planned in diagram, 0 Rust files written yet.
        self.diagram(DIAGRAM)
        self.assertEqual(self.check("--lock-design").returncode, 0)
        # Full check must pass even when planned modules have no source code yet.
        res = self.check()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        # Design-only Stop does NOT run failing cargo/gate commands or block discussion.
        self.assertEqual(self.hook("antigravity", "Stop", {"terminationReason": "NO_TOOL_CALL"}), {})
        self.assertEqual(self.hook("codex", "Stop", {}), {})

        # Commit baseline; read-only discussion (clean tree) must pass Stop cleanly.
        self.git("add", ".")
        self.git("commit", "-qm", "design")
        self.assertEqual(self.hook("antigravity", "Stop", {"terminationReason": "NO_TOOL_CALL"}), {})

        # Writing a pure design doc (.md) does not trigger code gate.
        self.write("docs/review.md", "# 架构评审记录\n")
        self.assertEqual(self.hook("codex", "Stop", {}), {})

        # Revising diagram during discussion validates --design without demanding immediate lock.
        self.assertEqual(self.check("--revise-design").returncode, 0)
        self.diagram(DIAGRAM + "\n%% updated note")
        self.assertEqual(self.hook("codex", "Stop", {}), {})
        self.assertEqual(self.check("--lock-design").returncode, 0)

        # Sneaky edit or deletion of locked diagram without --revise-design IS caught by Stop.
        self.diagram(DIAGRAM + "\n%% sneaky")
        self.assertIn("已锁定", self.hook("codex", "Stop", {})["reason"])
        (self.root / "architecture/components.mmd").unlink()
        self.assertIn("已锁定", self.hook("codex", "Stop", {})["reason"])
        self.diagram(DIAGRAM + "\n%% updated note")
        self.assertEqual(self.check().returncode, 0)

        # Incremental implementation: implementing only 1 of 5 planned modules passes full check!
        self.write("modules/auth/Cargo.toml", '[package]\nname = "auth"\nversion = "0.1.0"\n')
        self.write("modules/auth/src/lib.rs", "pub struct AuthSvc;\n")
        res = self.check()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
