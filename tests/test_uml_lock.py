from tests.test_uml import DiagramCase, CLASSES, FLOW


class DesignLock(DiagramCase):
    def guard(self, path):
        patch = f"*** Begin Patch\n*** Update File: {path}\n*** End Patch"
        reply = self.hook("codex", "PreToolUse", {"tool_name": "apply_patch", "tool_input": {"command": patch}})
        return reply.get("hookSpecificOutput", {}).get("permissionDecision")

    def test_require_design_before_coding_then_freeze_and_recheck(self):
        design = "architecture/modules/order/classes.puml"
        business = "crates/order/src/domain.rs"
        self.assertEqual(self.guard(business), "deny")
        self.assertIsNone(self.guard(design))
        self.ok("--lock-design")
        self.assertEqual(self.guard(design), "deny")
        self.assertIsNone(self.guard(business))
        self.source()
        self.ok()
        self.diagram("modules/order/classes", CLASSES + "\n' changed after lock")
        self.fails("--revise-design")
        self.fails("--revise-design", "--lock-design")
        self.ok("--revise-design")
        self.assertIsNone(self.guard(design))
        self.assertEqual(self.guard(business), "deny")
        self.fails("--lock-design")
        self.ok("--lock-design")
        self.ok()
        (self.root / design).unlink()
        self.fails("classes.puml")

    def test_committed_diagrams_are_frozen_on_checkout(self):
        self.git("init")
        self.source()
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        path = "architecture/modules/order/sequences/Place.puml"
        self.assertEqual(self.guard(path), "deny")
        self.diagram("modules/order/sequences/Place", FLOW.replace("rejected", "accepted"))
        self.fails("--revise-design")
        self.ok("--revise-design")
        self.ok("--lock-design")
        self.ok()
