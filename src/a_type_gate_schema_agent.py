#!/usr/bin/env python3
"""A형 판단불가 전용 5-Gate 순차 러너.

기존 ``clova_gate_schema_agent.py``의 LLM 클라이언트, main_claim 스키마,
검증/repair 로직을 그대로 재사용하되 Gate 정책과 판정 범위만 교체한다.

Run:
  python src/a_type_gate_schema_agent.py \
      --provider gemini \
      --input gate_input.json \
      --output result.json
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import clova_gate_schema_agent as _legacy
from gate_policy import (
    DECISION_RULES,
    GATES,
    SYSTEM_SCOPE_APPENDIX,
    judgment_type_for_status,
)

MAIN_CLAIM_SCHEMA = _legacy.MAIN_CLAIM_SCHEMA
SYSTEM_GATE = f"{_legacy.SYSTEM_GATE}\n\n{SYSTEM_SCOPE_APPENDIX}"
_original_build_gate_prompt = _legacy.build_gate_prompt


def build_gate_prompt(
    article: Dict[str, Any],
    claim: Dict[str, Any],
    gate: Dict[str, str],
    previous_logs: List[Dict[str, Any]],
) -> str:
    """기존 출력 형식을 유지하면서 A형 전용 판정 규칙으로 교체한다."""
    payload = json.loads(_original_build_gate_prompt(article, claim, gate, previous_logs))
    payload["judgment_scope"] = {
        "gate_scope": "A",
        "A_type": "주장 자체가 수치형 검증에 부적합한 경우",
        "B_type": "KOSIS API/DB만으로 자료를 찾지 못하는 경우. Gate 판정 대상 아님",
    }
    payload["decision_rules"] = DECISION_RULES
    return json.dumps(payload, ensure_ascii=False, indent=2)


# 기존 러너 함수가 참조하는 모듈 전역을 새 정책으로 교체한다.
_legacy.GATES = GATES
_legacy.SYSTEM_GATE = SYSTEM_GATE
_legacy.build_gate_prompt = build_gate_prompt
_original_run_gates_for_claim = _legacy.run_gates_for_claim


def run_gates_for_claim(
    client: Any,
    article: Dict[str, Any],
    claim: Dict[str, Any],
) -> Dict[str, Any]:
    """기존 실행 결과에 A형 판단 분류를 덧붙인다."""
    result = _original_run_gates_for_claim(client, article, claim)
    result["judgment_type"] = judgment_type_for_status(result.get("final_status", "needs_review"))
    return result


# run_pipeline 내부의 전역 참조도 래퍼를 사용하도록 교체한다.
_legacy.run_gates_for_claim = run_gates_for_claim

# 외부 사용자가 기존 모듈과 유사하게 가져다 쓸 수 있도록 주요 API를 재노출한다.
LLMClient = _legacy.LLMClient
LLMConfig = _legacy.LLMConfig
build_main_claim_for_passed = _legacy.build_main_claim_for_passed
run_pipeline = _legacy.run_pipeline
load_json = _legacy.load_json
save_json = _legacy.save_json
parse_args = _legacy.parse_args


def main() -> None:
    _legacy.main()


if __name__ == "__main__":
    main()
