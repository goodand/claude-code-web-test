from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gate_policy import GATES, DECISION_RULES, judgment_type_for_status


def test_gate_sequence_is_five_a_type_gates() -> None:
    assert [gate["gate_id"] for gate in GATES] == ["G010", "G020", "G030", "G040", "G050"]


def test_kosis_availability_is_not_a_gate_failure() -> None:
    rules = " ".join(DECISION_RULES)
    assert "실제 데이터를 찾을 수 있는지는 Gate 판정 대상이 아니다" in rules
    assert "찾기 어려울 수 있다는 이유만으로 fail 처리하지 않는다" in rules


def test_domestic_scope_is_not_required_by_query_gate() -> None:
    query_gate = next(gate for gate in GATES if gate["gate_id"] == "G040")
    assert "국내·해외 여부 자체는 통과 조건이 아니다" in query_gate["pass_condition"]


def test_judgment_type_is_a_only_for_non_passed_gate_results() -> None:
    assert judgment_type_for_status("passed") is None
    assert judgment_type_for_status("failed") == "A"
    assert judgment_type_for_status("needs_review") == "A"
