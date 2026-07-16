from __future__ import annotations

import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from gate_policy import GATES, judgment_type_for_status  # noqa: E402


class GatePolicyTest(unittest.TestCase):
    def test_gate_ids_are_five_and_stable(self) -> None:
        self.assertEqual(
            [gate["gate_id"] for gate in GATES],
            ["G010", "G020", "G030", "G040", "G050"],
        )

    def test_gate_policy_does_not_require_kosis_lookup_success(self) -> None:
        combined = " ".join(
            gate["pass_condition"] + " " + gate["fail_condition"] for gate in GATES
        )
        self.assertNotIn("KOSIS에서 찾", combined)
        self.assertNotIn("데이터셋명을 최소 1개", combined)

    def test_only_failed_or_review_status_is_type_a(self) -> None:
        self.assertEqual(judgment_type_for_status("failed"), "A")
        self.assertEqual(judgment_type_for_status("needs_review"), "A")
        self.assertIsNone(judgment_type_for_status("passed"))
        self.assertIsNone(judgment_type_for_status(None))


if __name__ == "__main__":
    unittest.main()
