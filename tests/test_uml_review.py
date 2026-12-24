"""Only the reviewer's completion event can satisfy an outstanding request."""
import re
from tests.test_uml import DiagramCase


class Review(DiagramCase):
    def test_stale_or_unreadable_receipt_does_not_let_the_gate_crash_open(self):
        self.ok("--lock-design")
        self.request("codex")
        self.write(".arch/.state/review.json", "{")
        self.assertEqual(self.hook("codex", "Stop", {}).get("decision"), "block")

    def setUp(self):
        super().setUp()
        self.source()

    def request(self, host):
        payload = {"terminationReason": "NO_TOOL_CALL"}
        result = self.hook(host, "Stop", payload)
        self.assertIn("reason", result)
        self.assertIn("子智能体", result["reason"])
        token = re.search(r"ARCH_REVIEW ([0-9a-f]{64})", result["reason"])
        self.assertIsNotNone(token, result["reason"])
        return "ARCH_REVIEW " + token[1]

    def test_subagent_evidence_bound_to_code_plan_and_tests(self):
        self.ok("--lock-design")
        for host in ("codex", "claude"):
            with self.subTest(host=host):
                self.write("tests/place.rs", "// " + host)
                prefix = self.request(host)
                success = prefix + " PASS Place: tests/place.rs covers rejection"
                self.assertIn("reason", self.hook(host, "Stop", {"last_assistant_message": success}))
                for report in (prefix + " PASS", prefix + " UNVERIFIED no tests", prefix + " FAIL no rejection"):
                    self.hook(host, "SubagentStop", {"agent_id": "reader", "last_assistant_message": report})
                    self.fails("ARCH_REVIEW", "--review")
                self.hook(host, "SubagentStop", {"agent_id": "reader", "last_assistant_message": success})
                self.ok("--review")
                self.assertEqual(self.hook(host, "Stop", {}), {})
                self.write("crates/order/src/api.rs", "// " + host)
                self.assertNotEqual(self.request(host), prefix)
                self.hook(host, "SubagentStop", {"agent_id": "reader", "last_assistant_message": success})
                self.fails("ARCH_REVIEW", "--review")
                self.write("arch-tasks.toml", '[Place]\naccept="test ' + host + '"\n')
                self.assertNotEqual(self.request(host), prefix)

    def test_antigravity_requires_child_message_and_does_not_recurse(self):
        self.ok("--lock-design")
        prefix = self.request("antigravity")
        payload = {"toolCall": {"name": "send_message", "args": {"Message": prefix + " PASS Place verified"}},
                   "rootConversationId": "conv1"}
        self.hook("antigravity", "PostToolUse", payload)
        self.fails("ARCH_REVIEW", "--review")
        payload["rootConversationId"] = "parent"
        self.assertEqual(self.hook("antigravity", "Stop", dict(payload, terminationReason="NO_TOOL_CALL")), {})
        self.hook("antigravity", "PostToolUse", payload)
        self.ok("--review")

    def test_review_cannot_replace_lock_and_does_not_bypass_gate(self):
        self.assertIn("--lock-design", self.hook("codex", "Stop", {}).get("reason", ""))
        self.ok("--lock-design")
        self.write(".arch/config.toml", '[project]\nlanguage="rust"\n[gate]\ncommands=[["python","-c","exit(1)"]]')
        result = self.hook("codex", "Stop", {})
        self.assertIn("exit 1", result["reason"])
        self.assertNotIn("ARCH_REVIEW", result["reason"])
